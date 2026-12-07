#!/usr/bin/env python3
"""Gather cover candidates for book.json: fetch, trim borders, drop small ones, dedupe, rank.

  covers.py gather --book book.json --out WORKDIR [--url URL ...] [--more]

Writes WORKDIR/candidates.json and WORKDIR/c<N>.jpg (best first).
"""
import argparse
import io
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Optional, Tuple

from PIL import Image, ImageChops

from common import read_json, write_json

UA = "add-book/1.0"
MAX_EDITIONS = 10
MAX_SIDE_TRIM = 0.12  # never trim more than this fraction from any one side


EDGE_FILL = 0.6       # a trimmed side must end at a line that is mostly non-background


def trim_borders(img: Image.Image, tolerance: int = 18) -> Image.Image:
    """Remove uniform near-white/near-black padding. Trims a side only where the content
    starts with a real straight edge, so margins of a white or black cover are kept."""
    w, h = img.size
    corners = [img.getpixel(p) for p in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))]
    bg = tuple(sorted(c[i] for c in corners)[len(corners) // 2] for i in range(3))
    # Padding around cover images is near-white, light grey or near-black; a coloured edge is artwork.
    if not (min(bg) >= 225 or max(bg) <= 30):
        return img
    r, g, b = ImageChops.difference(img, Image.new("RGB", img.size, bg)).split()
    mask = ImageChops.lighter(ImageChops.lighter(r, g), b).point(lambda p: 255 if p > tolerance else 0)
    bbox = mask.getbbox()
    if not bbox:
        return img
    left, top, right, bottom = bbox

    def filled(box) -> bool:
        region = mask.crop(box)
        hist = region.histogram()
        return hist[255] >= EDGE_FILL * region.size[0] * region.size[1]

    if not (left <= w * MAX_SIDE_TRIM and filled((left, top, left + 1, bottom))):
        left = 0
    if not ((w - right) <= w * MAX_SIDE_TRIM and filled((right - 1, top, right, bottom))):
        right = w
    if not (top <= h * MAX_SIDE_TRIM and filled((left, top, right, top + 1))):
        top = 0
    if not ((h - bottom) <= h * MAX_SIDE_TRIM and filled((left, bottom - 1, right, bottom))):
        bottom = h
    if (left, top, right, bottom) == (0, 0, w, h):
        return img
    return img.crop((left, top, right, bottom))


def ahash(img: Image.Image) -> int:
    small = img.convert("L").resize((8, 8), Image.LANCZOS)
    px = list(small.getdata())
    avg = sum(px) / 64.0
    return sum(1 << i for i, p in enumerate(px) if p > avg)


def _hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def process(raw: List[Tuple[bytes, dict]], out_dir: Path, min_width: int = 600) -> List[dict]:
    kept = []  # (img, meta, hash)
    for data, meta in raw:
        try:
            img = Image.open(io.BytesIO(data))
            img.load()
            img = img.convert("RGB")
        except Exception:
            continue
        img = trim_borders(img)
        if img.size[0] < min_width:
            continue
        h = ahash(img)
        dup = next((k for k in kept if _hamming(k[2], h) <= 6), None)
        if dup is not None:
            if img.size[0] > dup[0].size[0]:
                kept[kept.index(dup)] = (img, meta, h)
            continue
        kept.append((img, meta, h))
    rank = {"us": 0, None: 1, "other": 2}

    def order(k):
        ed = k[1].get("edition") or {}
        return (not ed.get("match", False), rank.get(ed.get("country"), 1), -k[0].size[0])
    kept.sort(key=order)
    for old in out_dir.glob("c*.jpg"):
        old.unlink()
    out = []
    for i, (img, meta, _) in enumerate(kept, 1):
        name = "c%d.jpg" % i
        img.save(out_dir / name, "JPEG", quality=92)
        ed = meta.get("edition")
        out.append({"id": i, "file": name, "source": meta.get("source", "web"),
                    "width": img.size[0], "height": img.size[1], "edition": ed,
                    "match": bool((ed or {}).get("match"))})
    return out


def isbn13_to_10(isbn13: str) -> Optional[str]:
    if not isbn13 or not isbn13.startswith("978") or len(isbn13) != 13:
        return None
    core = isbn13[3:12]
    total = sum(int(d) * (10 - i) for i, d in enumerate(core))
    check = (11 - total % 11) % 11
    return core + ("X" if check == 10 else str(check))


def source_urls(book: dict) -> List[Tuple[str, dict]]:
    urls = []
    for ed in book.get("editions", [])[:MAX_EDITIONS]:
        meta = {"edition": ed}
        isbn10 = ed.get("isbn10") or isbn13_to_10(ed.get("isbn13") or "")
        if isbn10:
            urls.append(("https://images-na.ssl-images-amazon.com/images/P/%s.01._SCRM_.jpg" % isbn10,
                         dict(meta, source="amazon")))
        if ed.get("gb_id"):
            urls.append(("https://books.google.com/books/content?id=%s&printsec=frontcover&img=1&zoom=0"
                         % ed["gb_id"], dict(meta, source="google")))
        for cid in (ed.get("ol_cover_ids") or [])[:2]:
            if cid and cid > 0:
                urls.append(("https://covers.openlibrary.org/b/id/%d-L.jpg" % cid,
                             dict(meta, source="openlibrary")))
    return urls


def _fetch(url: str) -> Optional[bytes]:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.read()
    except Exception:
        return None


def gather(book: dict, out_dir: Path, extra_urls: List[str], more: bool) -> Tuple[List[dict], int]:
    pairs = [(u, {"source": "web", "edition": None}) for u in extra_urls]
    if not more:
        pairs = source_urls(book) + pairs
    with ThreadPoolExecutor(max_workers=8) as ex:
        datas = list(ex.map(_fetch, [u for u, _ in pairs]))
    raw = [(d, m) for d, (_, m) in zip(datas, pairs) if d]
    if more and (out_dir / "candidates.json").exists():
        for c in read_json(out_dir / "candidates.json"):
            raw.append(((out_dir / c["file"]).read_bytes(), {"source": c["source"], "edition": c["edition"]}))
    cands = process(raw, out_dir)
    return cands, len(raw) - len(cands)


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("gather")
    g.add_argument("--book", required=True)
    g.add_argument("--out", required=True)
    g.add_argument("--url", action="append", default=[])
    g.add_argument("--more", action="store_true")
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    cands, dropped = gather(read_json(a.book), out, a.url, a.more)
    write_json(out / "candidates.json", cands)
    print("%d candidates (%d dropped as too small, broken or duplicate)" % (len(cands), dropped))
    return 0


if __name__ == "__main__":
    sys.exit(main())
