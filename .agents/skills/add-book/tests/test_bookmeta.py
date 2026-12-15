import json, unittest
from pathlib import Path
import _path  # noqa: F401
from bookmeta import lookup, build_book, isbn10_to_13

FIX = Path(__file__).parent / "fixtures"


def fixture_fetch(url):
    if "openlibrary.org/search.json" in url:
        return json.loads((FIX / "openlibrary_search.json").read_text())
    if "/editions.json" in url:
        return json.loads((FIX / "openlibrary_editions.json").read_text())
    if "googleapis.com/books" in url:
        return json.loads((FIX / "googlebooks.json").read_text())
    raise AssertionError("unexpected url " + url)


def failing_google(url):
    if "googleapis.com" in url:
        raise IOError("HTTP Error 429")
    return fixture_fetch(url)


WORK = {"key": "/works/X", "title": "Automatic Noodle", "author": "Annalee Newitz",
        "first_year": 2025, "subjects": [], "editions": [
            {"isbn13": "9781250357465", "isbn10": "1250357462", "publisher": "Tordotcom",
             "year": "2025", "format": "hardcover", "match": False}]}


class TestLookup(unittest.TestCase):
    def test_lookup_parses_work_and_editions(self):
        r = lookup("Automatic Noodle", None, None, fetch=fixture_fetch)
        w = r["works"][0]
        self.assertEqual(w["author"], "Annalee Newitz")
        self.assertEqual(w["title"], "Automatic Noodle")
        self.assertTrue(any(e["isbn13"] == "9781250357465" for e in w["editions"]))

    def test_isbn10_only_edition_gets_isbn13(self):
        r = lookup("Automatic Noodle", None, None, fetch=fixture_fetch)
        isbns = [e["isbn13"] for e in r["works"][0]["editions"]]
        self.assertIn(isbn10_to_13("2290438855"), isbns)

    def test_google_adds_categories_and_missing_editions(self):
        w = lookup("Automatic Noodle", None, None, fetch=fixture_fetch)["works"][0]
        self.assertIn("Fiction / Science Fiction / General", w["subjects"])
        self.assertIn("9798000000001", [e["isbn13"] for e in w["editions"]])

    def test_google_failure_is_not_fatal(self):
        w = lookup("Automatic Noodle", None, None, fetch=failing_google)["works"][0]
        self.assertEqual(w["author"], "Annalee Newitz")

    def test_editions_error_skips_that_work_only(self):
        def flaky(url):
            if "/editions.json" in url:
                raise IOError("HTTP Error 404")
            return fixture_fetch(url)
        w = lookup("Automatic Noodle", None, None, fetch=flaky)["works"][0]
        self.assertEqual(w["author"], "Annalee Newitz")
        self.assertIn("9781250357465", [e["isbn13"] for e in w["editions"]])  # Google still adds editions

    def test_isbn_match_ranks_first(self):
        w = lookup("Automatic Noodle", None, "9781250450982", fetch=fixture_fetch)["works"][0]
        self.assertEqual(w["editions"][0]["isbn13"], "9781250450982")
        self.assertTrue(w["editions"][0]["match"])
        self.assertFalse(w["editions"][1]["match"])

    def test_edition_hint_ranks_first(self):
        w = lookup("Automatic Noodle", None, None, edition_hint="2026 Tordotcom paperback",
                   fetch=fixture_fetch)["works"][0]
        self.assertEqual(w["editions"][0]["isbn13"], "9781250450982")
        self.assertTrue(w["editions"][0]["match"])


def editions_fetch(entries):
    def f(url):
        if "/editions.json" in url:
            return {"entries": entries}
        if "googleapis.com" in url:
            return {"items": []}
        return json.loads((FIX / "openlibrary_search.json").read_text())
    return f


ED = [
    {"isbn_13": ["9780007892761"], "publishers": ["Harper Perennial"], "publish_country": "enk",
     "publish_places": ["London"], "publish_date": "2011"},
    {"isbn_13": ["9781436176071"], "publishers": ["Recorded Books"], "physical_format": "preloaded digital audio player"},
    {"isbn_13": ["9781569560709"], "publishers": ["Thomas Braille Bookstore, William A."], "publish_date": "1992"},
    {"isbn_13": ["9780007160853"], "publishers": ["HarperCollins Audio"], "physical_format": "Audio CD"},
    {"isbn_13": ["9780786126699"], "publishers": ["Blackstone Audiobooks"], "physical_format": "Audio Cassette"},
    {"isbn_13": ["9780007166084"], "publishers": ["HarperCollins Publishers Limited"], "publish_date": "2003"},
    {"isbn_13": ["9780393541588"], "publishers": ["Norton & Company, Incorporated, W. W."], "publish_date": "2021"},
    {"isbn_10": ["0393325172"], "publishers": ["W.W. Norton"], "publish_country": "nyu",
     "publish_places": ["New York"], "publish_date": "1990"},
    {"isbn_13": ["9780786188376"], "publishers": ["Blackstone Audiobooks"], "physical_format": "Audio CD",
     "publish_places": ["Ashland, OR"]},
]


class TestEditions(unittest.TestCase):
    def isbns(self, **kw):
        w = lookup("Automatic Noodle", None, kw.pop("isbn", None), fetch=editions_fetch(ED), **kw)["works"][0]
        return [e["isbn13"] for e in w["editions"]], w

    def test_skips_audio_and_braille(self):
        isbns, _ = self.isbns()
        for bad in ("9781436176071", "9781569560709", "9780007160853", "9780786126699", "9780786188376"):
            self.assertNotIn(bad, isbns)

    def test_us_printings_first(self):
        isbns, w = self.isbns()
        countries = [e["country"] for e in w["editions"]]
        self.assertEqual(countries[:2], ["us", "us"])
        self.assertEqual(set(isbns[:2]), {"9780393541588", isbn10_to_13("0393325172")})
        self.assertTrue(all(c == "other" for c in countries[2:]))

    def test_newer_us_printing_before_older(self):
        isbns, _ = self.isbns()
        self.assertEqual(isbns[0], "9780393541588")

    def test_given_isbn_always_tried(self):
        isbns, w = self.isbns(isbn="9780393307054")
        self.assertEqual(isbns[0], "9780393307054")
        self.assertTrue(w["editions"][0]["match"])

    def test_duplicate_isbns_merged(self):
        dup = ED + [{"isbn_13": ["9780393541588"], "publishers": ["W. W. Norton"], "covers": [42]}]
        w = lookup("Automatic Noodle", None, None, fetch=editions_fetch(dup))["works"][0]
        isbns = [e["isbn13"] for e in w["editions"]]
        self.assertEqual(isbns.count("9780393541588"), 1)
        self.assertIn(42, w["editions"][0]["ol_cover_ids"])

    def test_non_english_isbn_is_not_us(self):
        w = lookup("Automatic Noodle", None, None, fetch=editions_fetch(
            [{"isbn_10": ["837150280X"], "publishers": ["Zysk i S-ka"], "physical_format": "Paperback"}]))["works"][0]
        self.assertEqual(w["editions"][0]["country"], "other")

    def test_match_beats_country(self):
        isbns, _ = self.isbns(isbn="9780007892761")
        self.assertEqual(isbns[0], "9780007892761")


class TestBuildBook(unittest.TestCase):
    def test_build_book_previous_year(self):
        b = build_book(WORK, 4, "2025-12-30", ["science fiction", "robots"],
                       vocab=["Science Fiction", "list-2025", "fiction"], isbn13=None,
                       edition_hint=None, bookshop_url=None)
        self.assertEqual(b["date_read"], "20251230")
        self.assertEqual(b["year_read"], "2025")
        self.assertEqual(b["slug"], "automatic-noodle")
        self.assertEqual(b["isbn13"], "9781250357465")
        names = {t["name"]: t for t in b["tags"]}
        self.assertTrue(names["list-2025"]["checked"])
        self.assertTrue(names["Science Fiction"]["existing"])
        self.assertNotIn("science fiction", names)
        self.assertFalse(names["robots"]["checked"])
        self.assertFalse(names["Annalee Newitz"]["existing"])
        self.assertTrue(names["Annalee Newitz"]["checked"])  # the author is ticked even when new
        self.assertIn("No Bookshop link found: paste one below", b["notes"])

    def test_each_author_gets_a_ticked_tag(self):
        for credit, want in [("Kareem Abdul-Jabbar and Anna Waterhouse", ["Kareem Abdul-Jabbar", "Anna Waterhouse"]),
                             ("A. One, B. Two & C. Three", ["A. One", "B. Two", "C. Three"]),
                             ("Martin Luther King, Jr.", ["Martin Luther King, Jr."]),
                             ("Alexandra Anderson", ["Alexandra Anderson"])]:
            b = build_book(dict(WORK, author=credit), 3, "2026-01-02", [], vocab=["list-2026"], isbn13=None,
                           edition_hint=None, bookshop_url=None)
            self.assertEqual(b["author"], credit)
            self.assertEqual([(t["name"], t["checked"]) for t in b["tags"]],
                             [(n, True) for n in want] + [("list-2026", True)])

    def test_new_year_list_tag_starts_ticked(self):
        b = build_book(WORK, 3, "2027-01-02", [], vocab=["list-2026"], isbn13=None,
                       edition_hint=None, bookshop_url=None)
        t = [t for t in b["tags"] if t["name"] == "list-2027"][0]
        self.assertTrue(t["checked"])

    def test_non_latin_title_slug_falls_back(self):
        w = dict(WORK, title="ノルウェイの森")
        b = build_book(w, 3, "2026-01-02", [], vocab=[], isbn13=None, edition_hint=None, bookshop_url=None)
        self.assertEqual(b["slug"], "book-9781250357465")

    def test_build_book_dedupes_tags(self):
        b = build_book(WORK, 3, "2026-01-23", ["Annalee Newitz", "list-2026"],
                       vocab=["Annalee Newitz", "list-2026"], isbn13=None, edition_hint=None,
                       bookshop_url="https://bookshop.org/p/books/x/1?ean=9781250357465&next=t")
        self.assertEqual([t["name"] for t in b["tags"]], ["Annalee Newitz", "list-2026"])
        self.assertEqual(b["notes"], [])


if __name__ == "__main__":
    unittest.main()
