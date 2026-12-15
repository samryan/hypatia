#!/usr/bin/env python3
"""Look up a book on Open Library + Google Books, and build book.json for the skill.

  bookmeta.py lookup --title T [--author A] [--isbn I] [--edition-hint H] > lookup.json
  bookmeta.py build --lookup lookup.json --work-key K --rating N --date YYYY-MM-DD \
      --tags "fiction,novel" --vocab vocab.json [--isbn I] [--edition-hint H] \
      [--bookshop-url URL] --out book.json
"""
import argparse
import json
import re
import sys
import urllib.parse
import urllib.request
from typing import Callable, List, Optional

from common import read_json, slugify, write_json

UA = "add-book/1.0"


def http_get_json(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode("utf-8"))


def isbn10_to_13(isbn10: str) -> str:
    core = "978" + isbn10[:9]
    total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(core))
    return core + str((10 - total % 10) % 10)


def _year(text) -> Optional[str]:
    m = re.search(r"(1[5-9]\d\d|20\d\d)", str(text or ""))
    return m.group(1) if m else None


_NOT_PRINT = re.compile(r"audio|cassette|\bcd\b|mp3|braille|preloaded|audible|books on tape|"
                        r"recorded books|blackstone|soundings|brilliance|tantor|naxos", re.I)
_US_PLACES = re.compile(r"new york|boston|philadelphia|chicago|san francisco|los angeles|washington|"
                        r"\b(ny|ma|ca|il|pa|me)\b|united states|usa", re.I)
_OTHER_PLACES = re.compile(r"london|united kingdom|england|edinburgh|glasgow|toronto|canada|sydney|"
                           r"australia|dublin|new delhi", re.I)
# Publishers whose imprint alone settles it (Open Library often omits country and place).
_US_PUBLISHERS = re.compile(r"norton|knopf|vintage|random house|doubleday|farrar|scribner|simon|"
                            r"little,? brown|houghton|mariner|viking|tor\b|tordotcom|ballantine|bantam|"
                            r"del rey|grove|anchor|riverhead|new directions|nyrb|new york review|"
                            r"penguin press|harper ?collins publishers$|harper perennial modern|orbit", re.I)
_OTHER_PUBLISHERS = re.compile(r"limited|\bltd\b|\buk\b|canada|australia|fontana|^collins$|j'ai lu", re.I)


def is_print(publisher, fmt) -> bool:
    return not _NOT_PRINT.search("%s %s" % (publisher or "", fmt or ""))


def country(ed: dict, publish_country=None, places=None) -> Optional[str]:
    """'us', 'other' or None (unknown), from MARC country code, place, publisher, then ISBN."""
    isbn13 = ed.get("isbn13") or ""
    if isbn13 and not isbn13.startswith(("9780", "9781")):
        return "other"  # ISBN groups 0 and 1 are the English-language ones
    if publish_country:
        return "us" if re.fullmatch(r"[a-z]{2}u", publish_country.strip()) else "other"
    place = " ".join(places or [])
    if _US_PLACES.search(place):
        return "us"
    if _OTHER_PLACES.search(place):
        return "other"
    pub = ed.get("publisher") or ""
    if _OTHER_PUBLISHERS.search(pub):
        return "other"
    if _US_PUBLISHERS.search(pub):
        return "us"
    if (ed.get("isbn13") or "").startswith("978000"):  # HarperCollins UK and its imprints
        return "other"
    return None


def _ol_edition(e: dict) -> Optional[dict]:
    isbn13 = (e.get("isbn_13") or [None])[0]
    isbn10 = (e.get("isbn_10") or [None])[0]
    if not isbn13 and isbn10:
        isbn13 = isbn10_to_13(isbn10)
    publisher = (e.get("publishers") or [None])[0]
    if not isbn13 or not is_print(publisher, e.get("physical_format")):
        return None
    ed = {"isbn13": isbn13, "isbn10": isbn10, "publisher": publisher,
          "year": _year(e.get("publish_date")), "format": e.get("physical_format"),
          "ol_cover_ids": e.get("covers") or [], "match": False}
    ed["country"] = country(ed, e.get("publish_country"), e.get("publish_places"))
    return ed


def _google(title: str, author: Optional[str], fetch) -> List[dict]:
    q = "intitle:" + title + (" inauthor:" + author if author else "")
    try:
        data = fetch("https://www.googleapis.com/books/v1/volumes?maxResults=20&q=" + urllib.parse.quote(q))
    except Exception:
        return []
    return data.get("items") or []


def _score(ed: dict, isbn: Optional[str], hint: Optional[str]) -> int:
    if isbn and isbn.replace("-", "") in (ed.get("isbn13"), ed.get("isbn10")):
        return 100
    if not hint:
        return 0
    hay = " ".join(str(ed.get(k) or "") for k in ("publisher", "year", "format")).lower()
    return sum(1 for tok in re.findall(r"\w+", hint.lower()) if tok in hay)


def _rank(editions: List[dict], isbn: Optional[str], hint: Optional[str]) -> List[dict]:
    ntok = len(re.findall(r"\w+", hint or ""))
    need = 100 if not hint else min(2, ntok)
    for ed in editions:
        s = _score(ed, isbn, hint)
        ed["match"] = s >= 100 or (bool(hint) and s >= need)
        ed["_s"] = s
    rank = {"us": 0, None: 1, "other": 2}
    editions.sort(key=lambda e: (-e["_s"], rank[e.get("country")], -int(e.get("year") or 0)))
    for ed in editions:
        del ed["_s"]
    return editions


def lookup(title: str, author: Optional[str], isbn: Optional[str],
           edition_hint: Optional[str] = None, fetch: Callable = http_get_json) -> dict:
    params = {"title": title, "fields": "key,title,author_name,first_publish_year,subject,isbn",
              "limit": "10"}
    if author:
        params["author"] = author
    docs = fetch("https://openlibrary.org/search.json?" + urllib.parse.urlencode(params)).get("docs", [])
    gitems = _google(title, author, fetch)
    works = []
    for d in docs:
        try:
            entries = fetch("https://openlibrary.org" + d["key"] + "/editions.json?limit=100").get("entries", [])
        except Exception:
            entries = []  # one bad work (Open Library 404s some) mustn't sink the lookup
        eds = []
        for e in (_ol_edition(x) for x in entries):
            if not e:
                continue
            same = next((x for x in eds if x["isbn13"] == e["isbn13"]), None)
            if same is None:
                eds.append(e)
                continue
            for cid in e["ol_cover_ids"]:  # same ISBN listed twice: keep one, with every cover
                if cid not in same["ol_cover_ids"]:
                    same["ol_cover_ids"].append(cid)
            for k in ("publisher", "year", "format", "isbn10", "country"):
                same[k] = same.get(k) or e.get(k)
        w = {"key": d["key"], "title": d.get("title"), "author": (d.get("author_name") or [None])[0],
             "first_year": d.get("first_publish_year"), "subjects": list(d.get("subject") or [])[:15],
             "editions": eds}
        works.append(w)
    # Google Books: add categories and editions OL lacks, to the work with the same title/author.
    for item in gitems:
        info = item.get("volumeInfo", {})
        g_author = (info.get("authors") or [None])[0]
        target = next((w for w in works if (w["title"] or "").lower() == (info.get("title") or "").lower()
                       and (w["author"] or "").lower() == (g_author or "").lower()), None)
        if target is None:
            continue
        for c in info.get("categories") or []:
            if c not in target["subjects"]:
                target["subjects"].append(c)
        ids = {x["type"]: x["identifier"] for x in info.get("industryIdentifiers", [])}
        isbn13 = ids.get("ISBN_13") or (isbn10_to_13(ids["ISBN_10"]) if "ISBN_10" in ids else None)
        existing = next((e for e in target["editions"] if e["isbn13"] == isbn13), None)
        if existing is not None:
            existing.setdefault("gb_id", item.get("id"))
        elif isbn13 and is_print(info.get("publisher"), None):
            ed = {"isbn13": isbn13, "isbn10": ids.get("ISBN_10"), "publisher": info.get("publisher"),
                  "year": _year(info.get("publishedDate")), "format": None,
                  "ol_cover_ids": [], "gb_id": item.get("id"), "match": False}
            ed["country"] = country(ed)
            target["editions"].append(ed)
    for w in works:
        if isbn:  # always try the ISBN Sam gave, even if no catalogue lists it
            want = isbn.replace("-", "")
            want = isbn10_to_13(want) if len(want) == 10 else want
            if not any(e["isbn13"] == want for e in w["editions"]):
                w["editions"].append({"isbn13": want, "isbn10": None, "publisher": None, "year": None,
                                      "format": None, "ol_cover_ids": [], "country": None, "match": False})
        _rank(w["editions"], want if isbn else None, edition_hint)
    return {"works": works}


def author_names(credit: str) -> List[str]:
    """Split "A and B" or "A, B & C" into people. A lone comma ("King, Jr.") isn't a list."""
    parts = re.split(r"\s+(?:and|&)\s+|;\s*", credit or "")
    if len(parts) > 1:
        parts = [p for part in parts for p in re.split(r",\s*(?!(?:Jr|Sr|I{2,3}|IV)\b)", part)]
    return [p.strip() for p in parts if p.strip()]


def build_book(work: dict, rating: Optional[int], date_read: str, tags: list, vocab: list,
               isbn13: Optional[str], edition_hint: Optional[str],
               bookshop_url: Optional[str]) -> dict:
    ymd = date_read.replace("-", "")
    year = ymd[:4]
    by_lower = {v.lower(): v for v in vocab}
    names, seen = [], set()
    authors = author_names(work["author"])
    for t in authors + ["list-" + year] + list(tags):
        if not t or t.lower() in seen:
            continue
        seen.add(t.lower())
        names.append(t)
    tag_objs = []
    for t in names:
        existing = t.lower() in by_lower
        # Author and year-list tags are the site's own convention: ticked even when new.
        checked = existing or t in authors or t == "list-" + year
        tag_objs.append({"name": by_lower.get(t.lower(), t), "existing": existing, "checked": checked})
    editions = work.get("editions", [])
    notes = []
    if not bookshop_url:
        notes.append("No Bookshop link found: paste one below")
    isbn = isbn13 or (editions[0]["isbn13"] if editions else None)
    slug = slugify(work["title"]) or "book-" + (isbn or ymd)
    return {"title": work["title"], "slug": slug, "author": work["author"],
            "rating": rating, "date_read": ymd, "year_read": year,
            "isbn13": isbn,
            "editions": editions, "edition_hint": edition_hint,
            "bookshop_url": bookshop_url or "", "tags": tag_objs, "notes": notes}


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    lk = sub.add_parser("lookup")
    lk.add_argument("--title", required=True)
    lk.add_argument("--author")
    lk.add_argument("--isbn")
    lk.add_argument("--edition-hint")
    b = sub.add_parser("build")
    b.add_argument("--lookup", required=True)
    b.add_argument("--work-key", required=True)
    b.add_argument("--rating", type=int)
    b.add_argument("--date", required=True, help="YYYY-MM-DD")
    b.add_argument("--tags", default="")
    b.add_argument("--vocab", required=True)
    b.add_argument("--isbn")
    b.add_argument("--edition-hint")
    b.add_argument("--bookshop-url")
    b.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "lookup":
        json.dump(lookup(a.title, a.author, a.isbn, a.edition_hint), sys.stdout, ensure_ascii=False, indent=2)
        return 0
    works = read_json(a.lookup)["works"]
    work = next((w for w in works if w["key"] == a.work_key), None)
    if work is None:
        sys.exit("work key not found in lookup: " + a.work_key)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", a.date):
        sys.exit("--date must be YYYY-MM-DD")
    tags = [t.strip() for t in a.tags.split(",") if t.strip()]
    book = build_book(work, a.rating, a.date, tags, read_json(a.vocab), a.isbn, a.edition_hint,
                      a.bookshop_url)
    write_json(a.out, book)
    print(a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
