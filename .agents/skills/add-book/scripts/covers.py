#!/usr/bin/env python3
"""Gather cover candidates for book.json: fetch, trim borders, drop small ones, dedupe, rank.

  covers.py gather --book book.json --out WORKDIR [--url URL ...] [--more]

Writes WORKDIR/candidates.json and WORKDIR/c<N>.jpg (best first).
"""
import argparse
import io
import json
import re
import sys
import unicodedata
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from PIL import Image, ImageChops

from common import read_json, write_json

UA = "add-book/1.0"
MAX_EDITIONS = 10
MAX_SIDE_TRIM = 0.12  # never trim more than this fraction from any one side


LARGER = 1.25         # show a second copy of a design when it is at least this much wider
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


def _rank(meta: dict) -> tuple:
    """Sort key: Sam's edition, then US printings, then unknown, then foreign."""
    ed = meta.get("edition") or {}
    return (not ed.get("match", False), {"us": 0, "other": 2}.get(ed.get("country"), 1))


def _pick(copies: list) -> list:
    """The copies of one design worth showing: the best edition (blurbs differ between US and UK),
    plus a much larger one if there is one, since the best edition's image can be a flawed scan."""
    best = min(copies, key=lambda k: (_rank(k[1]), -k[0].size[0]))
    larger = [k for k in copies if k[0].size[0] >= LARGER * best[0].size[0]
              and (k[1].get("edition") or {}).get("country") != "other"]
    return [best] + ([max(larger, key=lambda k: k[0].size[0])] if larger else [])


def process(raw: List[Tuple[bytes, dict]], out_dir: Path, min_width: int = 600) -> List[dict]:
    designs = []  # one list per cover design, of (img, meta, hash)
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
        design = next((d for d in designs if _hamming(d[0][2], h) <= 6), None)
        if design is None:
            designs.append([(img, meta, h)])
        else:
            design.append((img, meta, h))
    kept = [k for d in designs for k in _pick(d)]
    kept.sort(key=lambda k: (_rank(k[1]), -k[0].size[0]))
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


def _norm(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text or "").casefold() if c.isalnum())


def _main_title(title: str) -> str:
    return _norm(re.split(r"[:(]", title or "", maxsplit=1)[0])


def _title_words(title: str) -> List[str]:
    return re.findall(r"[^\W_]+", (title or "").casefold())


def apple_urls(book: dict, fetch: Callable[[str], Optional[bytes]] = _fetch) -> List[Tuple[str, dict]]:
    """Covers from the US Apple Books store (public search API). It has large images of new
    books, whose 979 ISBNs the Amazon image URLs can't look up."""
    title = re.split(r"[:(]", book.get("title") or "", maxsplit=1)[0].strip()
    author = re.split(r"\s+(?:and|&)\s+|[,;]", book.get("author") or "")[0].strip()
    surname = _norm(author.split()[-1]) if author else ""
    if not _norm(title) or not surname:
        return []
    data = fetch("https://itunes.apple.com/search?" + urllib.parse.urlencode(
        {"term": "%s %s" % (title, author), "entity": "ebook", "country": "US", "limit": 10}))
    try:
        results = json.loads(data or b"{}").get("results", [])
    except (ValueError, AttributeError):
        return []
    # A series shares its main title, so put the volume with this exact title first ("Book I" isn't "Book II").
    want = _title_words(book["title"])
    results.sort(key=lambda r: _title_words(r.get("trackName"))[:len(want)] != want)
    urls = []
    for r in results:
        art = r.get("artworkUrl100") or ""
        if (_main_title(r.get("trackName")) != _norm(title) or surname not in _norm(r.get("artistName"))
                or not re.match(r"https://[a-z0-9-]+\.mzstatic\.com/", art)):
            continue
        m = re.search(r"/(97[89]\d{10})\b[^/]*/[^/]+$", art)  # the file is usually named after the ISBN
        isbn = m.group(1) if m else None
        ed = next((e for e in book.get("editions", []) if isbn and e.get("isbn13") == isbn), None)
        ed = ed or {"isbn13": isbn, "publisher": None, "year": None, "format": "Ebook",
                    "country": "us", "match": False}
        urls.append((re.sub(r"/[^/]+$", "/1600x2400bb.jpg", art), {"source": "apple", "edition": ed}))
    return urls[:3]


def gather(book: dict, out_dir: Path, extra_urls: List[str], more: bool) -> Tuple[List[dict], int]:
    pairs = [(u, {"source": "web", "edition": None}) for u in extra_urls]
    if not more:
        pairs = source_urls(book) + apple_urls(book) + pairs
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
