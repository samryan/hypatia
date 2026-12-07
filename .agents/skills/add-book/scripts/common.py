"""Shared helpers for the add-book skill: slugs, filenames, work dirs, JSON files."""
import json
import os
import re
import tempfile
import unicodedata
from pathlib import Path
from typing import Any


# Letters NFKD can't decompose, transliterated the way WordPress's remove_accents() does.
_TRANSLIT = str.maketrans({"ß": "ss", "æ": "ae", "Æ": "Ae", "ø": "o", "Ø": "O", "œ": "oe", "Œ": "Oe",
                           "ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "þ": "th", "Þ": "Th", "ð": "d",
                           "Ð": "D", "ı": "i"})


def _ascii(text: str) -> str:
    text = text.translate(_TRANSLIT)
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")


def _words(title: str):
    text = _ascii(title).replace("'", "").replace("’", "")
    return re.findall(r"[A-Za-z0-9]+", text)


def slugify(title: str) -> str:
    """Approximate WordPress sanitize_title for book titles."""
    return "-".join(_words(title)).lower()


def cover_filename(title: str, fallback: str = "cover") -> str:
    """'The Price of Spring' -> 'The-Price-of-Spring.jpg' (matches existing uploads)."""
    return ("-".join(_words(title)) or fallback) + ".jpg"


def _round(x: float) -> int:
    return int(x + 0.5)  # same as JavaScript Math.round for x >= 0 (Python's round() is banker's)


def crop_box(w: int, h: int, crop: dict):
    """Pixel box for fractional crop insets. page.html mirrors this formula exactly."""
    return (_round(w * crop.get("left", 0)), _round(h * crop.get("top", 0)),
            _round(w * (1 - crop.get("right", 0))), _round(h * (1 - crop.get("bottom", 0))))


def workdir(slug: str) -> Path:
    slug = slug or "book"
    base = Path(os.environ.get("TMPDIR", tempfile.gettempdir())) / "add-book" / slug
    base.mkdir(parents=True, exist_ok=True)
    return base


def read_json(path) -> Any:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_json(path, obj) -> None:
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Print the work dir for a title (created if needed).")
    ap.add_argument("cmd", choices=["workdir"])
    ap.add_argument("--title", required=True)
    a = ap.parse_args(argv)
    print(workdir(slugify(a.title)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
