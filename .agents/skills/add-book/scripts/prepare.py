#!/usr/bin/env python3
"""Make the final cover: apply Sam's extra trim, resize to 600px wide, save as Title-With-Hyphens.jpg.

  prepare.py --work DIR     reads choice.json + candidates.json, prints the image path
                            (prints nothing when Sam chose a draft with no cover)
"""
import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

from common import cover_filename, crop_box, read_json

WIDTH = 600
MOZJPEG = "/opt/homebrew/opt/mozjpeg/bin/jpegtran"  # optional: `brew install mozjpeg`


def lossless_optimize(path: Path, tool: str = MOZJPEG) -> int:
    """Re-pack the JPEG with mozjpeg's jpegtran (lossless). Keeps the result only if it is
    smaller and decodes to exactly the same pixels. Returns bytes saved (0 if skipped)."""
    if not os.access(tool, os.X_OK):
        return 0
    fd, tmp = tempfile.mkstemp(suffix=".jpg", dir=str(path.parent))
    os.close(fd)
    try:
        r = subprocess.run([tool, "-copy", "none", "-optimize", "-progressive", "-outfile", tmp, str(path)],
                           capture_output=True)
        before, after = path.stat().st_size, os.path.getsize(tmp)
        if r.returncode != 0 or after == 0 or after >= before:
            return 0
        with Image.open(path) as a, Image.open(tmp) as b:
            if a.size != b.size or a.convert("RGB").tobytes() != b.convert("RGB").tobytes():
                return 0
        os.replace(tmp, path)
        return before - after
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def prepare(src: Path, crop: dict, title: str, out_dir: Path, fallback: str = "cover") -> Path:
    img = Image.open(src).convert("RGB")
    img = img.crop(crop_box(img.size[0], img.size[1], crop))
    cw, ch = img.size
    if cw < WIDTH:
        raise ValueError("cover is only %dpx wide after trimming; it would need upscaling" % cw)
    if cw != WIDTH:
        img = img.resize((WIDTH, round(ch * WIDTH / cw)), Image.LANCZOS)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / cover_filename(title, fallback)
    img.save(out, "JPEG", quality=90, progressive=True, optimize=True)
    saved = lossless_optimize(out)
    if saved:
        sys.stderr.write("mozjpeg saved %d bytes (lossless)\n" % saved)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    a = ap.parse_args(argv)
    work = Path(a.work)
    choice = read_json(work / "choice.json")
    if choice.get("candidate") is None:
        return 0
    cand = next(c for c in read_json(work / "candidates.json") if c["id"] == choice["candidate"])
    book = choice["book"]
    out = prepare(work / cand["file"], choice.get("crop") or {}, book["title"], work / "final",
                  fallback=book.get("slug") or "cover")
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
