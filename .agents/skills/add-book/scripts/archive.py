#!/usr/bin/env python3
"""Keep a local copy of a book cover in Sam's own covers folder.

  archive.py --image F --title T     copies F there as "Title With Spaces.jpg", prints the path

The folder is COVERS_DIR in the skill's .env, which is not in git (see .env.example).
`prod.py create` calls save_cover() itself; the command line is for saving one by hand.
"""
import argparse
import re
import shutil
import sys
from pathlib import Path
from typing import Optional

from common import _ascii

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


def covers_dir(env_file: Optional[Path] = None) -> Optional[Path]:
    """COVERS_DIR from the .env file, or None when it isn't set up."""
    env_file = env_file or ENV_FILE
    if not env_file.is_file():
        return None
    for line in env_file.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip() == "COVERS_DIR":
            value = value.strip()
            if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            return Path(value).expanduser() if value else None
    return None


def archive_name(title: str, fallback: str = "cover") -> str:
    """"Poor Charlie's Almanack" -> 'Poor Charlies Almanack' (the folder's existing style)."""
    text = _ascii(re.sub(r"[\u2010-\u2015]", "-", title))
    text = re.sub(r"['.]", "", text)
    text = re.sub(r"[^A-Za-z0-9&-]+", " ", text)
    return " ".join(w for w in text.split() if w.strip("-")) or fallback


def save_cover(image: Path, title: str, folder: Path) -> Path:
    """Copy image into folder. Never overwrites: a different file of that name gets ' 2', ' 3'…"""
    if not folder.is_dir():  # don't create it: a missing Dropbox folder means something is wrong
        raise FileNotFoundError("covers folder not found: %s" % folder)
    data = image.read_bytes()
    name, n = archive_name(title), 1
    while True:
        dest = folder / ((name if n == 1 else "%s %d" % (name, n)) + image.suffix.lower())
        try:
            with open(dest, "xb") as f:
                f.write(data)
        except FileExistsError:
            if dest.read_bytes() == data:
                return dest
            n += 1
            continue
        shutil.copystat(image, dest)
        return dest


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--title", required=True)
    a = ap.parse_args(argv)
    folder = covers_dir()
    if folder is None:
        sys.exit("COVERS_DIR is not set: copy .env.example to .env and fill it in")
    print(save_cover(Path(a.image), a.title, folder))
    return 0


if __name__ == "__main__":
    sys.exit(main())
