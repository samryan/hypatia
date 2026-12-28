#!/usr/bin/env python3
"""Every call add-book makes to production (samryan.net on NearlyFreeSpeech, via `ssh nfsn`).

  prod.py dupes --title T                       books posts with this title (any status)
  prod.py tags                                  JSON list of existing tag names
  prod.py create --choice choice.json [--image F] [--dry-run]
  prod.py create --book book.json [--image F] [--dry-run]

Only `create` writes. It builds a draft, and publishes it as the last step only with --publish
(or "publish": true in choice.json). Exit 3 = partly created (details printed).
"""
import argparse
import json
import re
import shlex
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Callable, List, Optional

import archive
from common import read_json

HOST = "nfsn"
WP = ["wp", "--path=/home/public"]
STAGE = "/home/private"
EDIT_URL = "https://www.samryan.net/wp-admin/post.php?post=%d&action=edit"
# WP Fastest Cache's files belong to the web server's user, so `wp fastest-cache clear` over SSH
# can't delete them (it still says "Success"). Its clear-cache URL runs as the web server and works.
# The token is defined only in production's wp-config.php and is read over SSH when needed.
CLEAR_URL = "https://www.samryan.net/?action=wpfastestcache&type=clearcache&token=%s"


def _http_get(url: str) -> str:
    with urllib.request.urlopen(url, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def clear_cache(runner: Callable = subprocess.run, fetch: Callable = _http_get) -> bool:
    """Clear the page cache so a newly published book shows on the home and books pages."""
    try:
        lines = remote(["config", "get", "WPFC_CLEAR_CACHE_URL_TOKEN"], runner).split()
        if not lines:
            return False
        return fetch(CLEAR_URL % lines[-1]).strip().endswith("Done")
    except Exception:  # never let the token leak into an error message
        return False

ACF = [  # (meta key, ACF field key)
    ("book_author", "field_50a1ea217a3fa"),
    ("amazon_affiliate_link", "field_50a1ea557a3fb"),
    ("rating", "field_50a1eb1fae200"),
    ("year_read", "field_50a1ec18ae201"),
    ("date_read", "field_50a1ec4bae202"),
    ("book_source", "field_516037d7baefd"),
    ("ebook_highlights", "field_51603807baefe"),
    ("book_quotes", "field_539d2b544e672"),
]


class RemoteError(Exception):
    def __init__(self, cmd, stderr):
        super().__init__("%s failed: %s" % (cmd, (stderr or "").strip()))
        self.cmd, self.stderr = cmd, stderr


class PartialCreate(Exception):
    def __init__(self, created, cause):
        super().__init__("draft partly created %s: %s" % (created, cause))
        self.created, self.cause = created, cause


def _ssh(shell_cmd: str, runner) -> str:
    r = runner(["ssh", HOST, shell_cmd], capture_output=True, text=True)
    if r.returncode != 0:
        raise RemoteError(shell_cmd, r.stderr)
    return r.stdout


def remote(args: List[str], runner: Callable = subprocess.run) -> str:
    return _ssh(" ".join(shlex.quote(a) for a in WP + list(args)), runner)


def find_duplicates(title: str, runner: Callable = subprocess.run) -> List[dict]:
    out = remote(["post", "list", "--post_type=books", "--post_status=any", "--title=" + title,
                  "--fields=ID,post_title,post_status", "--format=json"], runner)
    rows = json.loads(out or "[]")
    return [r for r in rows if r.get("post_title", "").strip().lower() == title.strip().lower()]


def tag_vocab(runner: Callable = subprocess.run) -> List[str]:
    return json.loads(remote(["term", "list", "post_tag", "--field=name", "--format=json"], runner) or "[]")


def _last_int(out: str) -> Optional[int]:
    """WP-CLI --porcelain prints the ID, but PHP notices or plugins may print around it."""
    nums = re.findall(r"^\s*(\d+)\s*$", out or "", re.M)
    return int(nums[-1]) if nums else None


def _tags(book: dict) -> List[str]:
    """Ticked tags, with any list-YYYY tag replaced by the year of date_read."""
    year_tag = "list-" + book["date_read"][:4]
    names = [t["name"] for t in book.get("tags", []) if t.get("checked")]
    had_list = any(re.fullmatch(r"list-\d{4}", n) for n in names)
    names = [n for n in names if not re.fullmatch(r"list-\d{4}", n)]
    return names + [year_tag] if had_list else names


def _meta_values(book: dict) -> List[tuple]:
    vals = {"book_author": book.get("author") or "",
            "amazon_affiliate_link": book.get("bookshop_url") or "",
            "rating": "" if book.get("rating") is None else str(book["rating"]),
            "year_read": book["date_read"][:4],
            "date_read": book["date_read"],
            "book_source": "", "ebook_highlights": "", "book_quotes": ""}
    pairs = []
    for key, field in ACF:
        pairs += [(key, vals[key]), ("_" + key, field)]
    return pairs + [("_has_book_quotes", "0")]


def create_draft(book: dict, image: Optional[Path], runner: Callable = subprocess.run,
                 dry_run: bool = False, publish: bool = False, fetch: Callable = _http_get):
    tags = _tags(book)
    create = ["post", "create", "--post_type=books", "--post_status=draft",
              "--post_title=" + book["title"], "--post_name=" + book["slug"], "--porcelain"]
    staged = "%s/%s" % (STAGE, image.name) if image else None
    if dry_run:
        cmds = [" ".join(WP + create)]
        cmds += [" ".join(WP + ["post", "meta", "update", "<id>", k, v]) for k, v in _meta_values(book)]
        cmds.append(" ".join(WP + (["post", "term", "set", "<id>", "post_tag"] + tags if tags
                                   else ["post", "term", "remove", "<id>", "post_tag", "--all"])))
        if image:
            cmds += ["scp %s %s:%s" % (image, HOST, staged),
                     " ".join(WP + ["media", "import", staged, "--post_id=<id>", "--featured_image", "--porcelain"]),
                     "rm -f " + staged]
        if publish:
            cmds.append(" ".join(WP + ["post", "update", "<id>", "--post_status=publish"]))
            cmds.append("GET " + CLEAR_URL % "<token>")
        return cmds

    out = remote(create, runner)  # a RemoteError here means nothing was created
    post_id = _last_int(out)
    created = {"post_id": post_id, "attachment_id": None}
    if post_id is None:
        raise PartialCreate(created, "WP-CLI succeeded but printed no post ID: %r. "
                            "Check wp-admin for a new draft before retrying." % out[:200])
    try:
        for key, value in _meta_values(book):
            remote(["post", "meta", "update", str(post_id), key, value], runner)
        # Replace tags: the theme's save_post hook already added list-<current year>.
        if tags:
            remote(["post", "term", "set", str(post_id), "post_tag"] + tags, runner)
        else:
            remote(["post", "term", "remove", str(post_id), "post_tag", "--all"], runner)
        if image:
            try:
                r = runner(["scp", "-q", str(image), "%s:%s" % (HOST, staged)], capture_output=True, text=True)
                if r.returncode != 0:
                    raise RemoteError("scp", r.stderr)
                created["attachment_id"] = _last_int(remote(
                    ["media", "import", staged, "--post_id=%d" % post_id, "--featured_image", "--porcelain"],
                    runner))
            finally:
                try:
                    _ssh("rm -f " + shlex.quote(staged), runner)
                except RemoteError:
                    pass
        # Publish only once everything else is in place, so a failure leaves a complete draft.
        if publish:
            remote(["post", "update", str(post_id), "--post_status=publish"], runner)
            url = remote(["post", "list", "--post_type=books", "--post__in=%d" % post_id,
                          "--field=url"], runner).strip().splitlines()
            created["url"] = url[-1] if url else None
    except BaseException as e:  # includes Ctrl-C: the draft exists, so always report it
        raise PartialCreate(created, repr(e))
    result = dict(created, status="publish" if publish else "draft", edit_url=EDIT_URL % post_id)
    if publish:
        result["cache_cleared"] = clear_cache(runner, fetch)
    return result


def keep_local_copy(image: Path, title: str) -> dict:
    """Copy the cover to Sam's covers folder. The post already exists, so this never raises."""
    try:
        folder = archive.covers_dir()
        if folder is None:
            return {"local_copy": None}
        return {"local_copy": str(archive.save_cover(image, title, folder))}
    except Exception as e:
        return {"local_copy": None, "local_copy_error": str(e)}


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("dupes")
    d.add_argument("--title", required=True)
    sub.add_parser("tags")
    sub.add_parser("clear-cache")
    c = sub.add_parser("create")
    src = c.add_mutually_exclusive_group(required=True)
    src.add_argument("--book")
    src.add_argument("--choice")
    c.add_argument("--image")
    c.add_argument("--dry-run", action="store_true")
    c.add_argument("--publish", action="store_true", help="publish once built (default: draft)")
    a = ap.parse_args(argv)
    if a.cmd == "dupes":
        print(json.dumps(find_duplicates(a.title), indent=2))
        return 0
    if a.cmd == "clear-cache":
        ok = clear_cache()
        print("page cache cleared" if ok else "page cache NOT cleared")
        return 0 if ok else 1
    if a.cmd == "tags":
        print(json.dumps(tag_vocab(), ensure_ascii=False))
        return 0
    choice = read_json(a.choice) if a.choice else {}
    book = read_json(a.book) if a.book else choice["book"]
    publish = a.publish or choice.get("publish") is True
    image = Path(a.image) if a.image else None
    try:
        result = create_draft(book, image, dry_run=a.dry_run, publish=publish)
    except PartialCreate as e:
        print(json.dumps({"partial": True, "created": e.created, "error": str(e.cause)}, indent=2))
        return 3
    if image and not a.dry_run:
        result.update(keep_local_copy(image, book["title"]))
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
