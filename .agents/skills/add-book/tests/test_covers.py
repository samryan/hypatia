import io, json, tempfile, unittest
from pathlib import Path
from PIL import Image, ImageDraw
import _path  # noqa: F401
from covers import apple_urls, trim_borders, process, source_urls, isbn13_to_10


def jpg(img):
    b = io.BytesIO(); img.save(b, "JPEG", quality=95); return b.getvalue()


def bordered(w, h, border, inner=(200, 30, 30), outer=(255, 255, 255)):
    img = Image.new("RGB", (w, h), outer)
    ImageDraw.Draw(img).rectangle([border, border, w - border - 1, h - border - 1], fill=inner)
    return img


def art(w, h, seed):
    """Distinct-looking cover: stripes whose layout depends on seed."""
    img = Image.new("RGB", (w, h), (20, 40, 160))
    d = ImageDraw.Draw(img)
    for i in range(seed % 5 + 2):
        y = (i * 2 + seed) * h // 17 % h
        d.rectangle([0, y, w // (i + 1), y + h // 12], fill=(240, 200, 0))
    return img


GIF_1x1 = b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"


class TestTrim(unittest.TestCase):
    def test_trims_uniform_white_border(self):
        self.assertEqual(trim_borders(bordered(700, 1000, 40)).size, (620, 920))

    def test_keeps_white_artwork(self):
        img = Image.new("RGB", (700, 1000), (255, 255, 255))
        ImageDraw.Draw(img).rectangle([250, 400, 450, 600], fill=(0, 0, 0))
        self.assertEqual(trim_borders(img).size, (700, 1000))

    def test_keeps_coloured_band(self):
        img = Image.new("RGB", (700, 1000), (20, 40, 160))
        ImageDraw.Draw(img).rectangle([0, 0, 699, 900], fill=(240, 200, 0))
        ImageDraw.Draw(img).rectangle([0, 0, 0, 0], fill=(20, 40, 160))
        ImageDraw.Draw(img).rectangle([699, 0, 699, 0], fill=(20, 40, 160))
        self.assertEqual(trim_borders(img).size, (700, 1000))

    def test_trims_dark_border(self):
        self.assertEqual(trim_borders(bordered(700, 1000, 30, outer=(10, 10, 10))).size, (640, 940))

    def test_keeps_white_cover_with_left_aligned_title(self):
        img = Image.new("RGB", (740, 1090), (255, 255, 255))
        d = ImageDraw.Draw(img)
        for i in range(4):
            d.text((60, 110 + i * 30), "SOME TITLE TEXT", fill=(0, 0, 0))
        d.rectangle([60, 980, 300, 1010], fill=(0, 0, 0))
        self.assertEqual(trim_borders(img).size, (740, 1090))

    def test_trims_white_border_around_cream_cover(self):
        img = bordered(740, 1090, 20, inner=(245, 240, 228))
        self.assertEqual(trim_borders(img).size, (700, 1050))

    def test_no_border_unchanged(self):
        self.assertEqual(trim_borders(art(800, 1200, 1)).size, (800, 1200))


class TestProcess(unittest.TestCase):
    def test_drops_small_and_placeholder(self):
        with tempfile.TemporaryDirectory() as d:
            raw = [(GIF_1x1, {"source": "amazon"}), (jpg(art(400, 600, 2)), {"source": "openlibrary"}),
                   (jpg(art(800, 1200, 3)), {"source": "amazon"}), (b"not an image", {"source": "web"})]
            out = process(raw, Path(d))
            self.assertEqual(len(out), 1)
            self.assertEqual((out[0]["width"], out[0]["height"]), (800, 1200))
            self.assertTrue((Path(d) / out[0]["file"]).exists())

    def test_dedupes_keeps_larger(self):
        with tempfile.TemporaryDirectory() as d:
            big = art(900, 1350, 4)
            raw = [(jpg(big.resize((650, 975))), {"source": "a"}), (jpg(big), {"source": "b"})]
            out = process(raw, Path(d))
            self.assertEqual(len(out), 1)
            self.assertEqual(out[0]["width"], 900)

    def test_match_ranks_first(self):
        with tempfile.TemporaryDirectory() as d:
            raw = [(jpg(art(1200, 1800, 5)), {"source": "a", "edition": {"match": False}}),
                   (jpg(art(650, 1000, 8)), {"source": "b", "edition": {"match": True}})]
            out = process(raw, Path(d))
            self.assertEqual([c["id"] for c in out], [1, 2])
            self.assertTrue(out[0]["match"])
            self.assertEqual(out[0]["width"], 650)
            self.assertEqual(out[0]["file"], "c1.jpg")


class TestRankCountry(unittest.TestCase):
    def test_us_before_wider_uk(self):
        with tempfile.TemporaryDirectory() as d:
            raw = [(jpg(art(1500, 2300, 1)), {"source": "a", "edition": {"match": False, "country": "other"}}),
                   (jpg(art(800, 1200, 3)), {"source": "b", "edition": {"match": False, "country": "us"}}),
                   (jpg(art(900, 1300, 6)), {"source": "c", "edition": {"match": False, "country": None}})]
            out = process(raw, Path(d))
            self.assertEqual([c["edition"]["country"] for c in out], ["us", None, "other"])


    def test_same_design_prefers_us_over_wider_uk(self):
        with tempfile.TemporaryDirectory() as d:
            img = art(1600, 2400, 4)
            raw = [(jpg(img), {"source": "amazon", "edition": {"match": False, "country": "other"}}),
                   (jpg(img.resize((800, 1200))), {"source": "apple", "edition": {"match": False, "country": "us"}})]
            out = process(raw, Path(d))
            self.assertEqual([(c["source"], c["width"]) for c in out], [("apple", 800)])

    def same_design(self, *metas):
        """process() on one design at the given (width, source, edition) sizes."""
        img = art(1600, 2400, 4)
        with tempfile.TemporaryDirectory() as d:
            out = process([(jpg(img.resize((w, w * 3 // 2))), {"source": s, "edition": e}) for w, s, e in metas], Path(d))
            return [(c["id"], c["source"], c["width"]) for c in out]

    def test_same_design_also_shows_much_larger_copy(self):
        mine = (1000, "amazon", {"match": True, "country": "us"})
        ebook = (1558, "apple", {"match": False, "country": "us"})
        want = [(1, "amazon", 1000), (2, "apple", 1558)]
        self.assertEqual(self.same_design(mine, ebook), want)
        self.assertEqual(self.same_design(ebook, mine), want)
        self.assertEqual(self.same_design(mine, (1558, "web", None)), [(1, "amazon", 1000), (2, "web", 1558)])

    def test_same_design_shows_at_most_two(self):
        self.assertEqual(self.same_design((700, "a", {"match": True}), (1000, "b", None), (1500, "c", None),
                                          (1400, "d", None)), [(1, "a", 700), (2, "c", 1500)])

    def test_same_design_hides_slightly_larger_or_foreign_copy(self):
        mine = (1000, "amazon", {"match": True, "country": "us"})
        self.assertEqual(self.same_design(mine, (1100, "apple", None)), [(1, "amazon", 1000)])
        self.assertEqual(self.same_design(mine, (1600, "apple", {"match": False, "country": "other"})),
                         [(1, "amazon", 1000)])


ART = "https://is1-ssl.mzstatic.com/image/thumb/Pub/v4/aa/%s.jpg/100x100bb.jpg"


class TestApple(unittest.TestCase):
    BOOK = {"title": "The Taper Man", "author": "Nick Harkaway", "editions": []}

    def find(self, results, book=None):
        self.urls = []
        return apple_urls(book or self.BOOK,
                          lambda u: self.urls.append(u) or json.dumps({"results": results}).encode())

    def test_finds_large_us_cover(self):
        out = self.find([{"trackName": "The Taper Man", "artistName": "Nick Harkaway",
                          "artworkUrl100": ART % "9798217061884"}])
        self.assertIn("country=US", self.urls[0])
        self.assertIn("entity=ebook", self.urls[0])
        self.assertEqual(out[0][0], ART.replace("100x100bb", "1600x2400bb") % "9798217061884")
        self.assertEqual(out[0][1]["source"], "apple")
        ed = out[0][1]["edition"]
        self.assertEqual((ed["isbn13"], ed["country"], ed["format"]), ("9798217061884", "us", "Ebook"))

    def test_ignores_other_books_and_authors(self):
        out = self.find([{"trackName": "Summary of The Taper Man", "artistName": "Nick Harkaway", "artworkUrl100": ART % "a"},
                         {"trackName": "The Taper Man", "artistName": "Someone Else", "artworkUrl100": ART % "b"},
                         {"trackName": "The Taper Man", "artistName": "Nick Harkaway"},
                         {"trackName": "The Taper Man", "artistName": "Nick Harkaway",
                          "artworkUrl100": "https://evil.example/100x100bb.jpg"}])
        self.assertEqual(out, [])

    def test_subtitle_and_volume_still_match(self):
        book = {"title": "Beetle Moses: A Comics Menagerie", "author": "Harris Fishman", "editions": []}
        self.assertEqual(len(self.find([{"trackName": "Beetle Moses", "artistName": "Harris Fishman",
                                         "artworkUrl100": ART % "x"}], book)), 1)
        book = {"title": "H.M.S. Surprise", "author": "Patrick O'Brian", "editions": []}
        self.assertEqual(len(self.find([{"trackName": "H.M.S. Surprise (Vol. Book 3)", "artistName": "Patrick O\u2019Brian",
                                         "artworkUrl100": ART % "x"}], book)), 1)

    def test_right_volume_of_a_series_comes_first(self):
        vols = [{"trackName": "On Volume (Book %s)%s" % (v, x), "artistName": "Solvej Balle", "artworkUrl100": ART % v}
                for v, x in [("IV", ""), ("V", ""), ("III", ""), ("II", ""), ("I", ": Shortlisted for a Prize")]]
        for v in ("I", "II"):
            book = {"title": "On Volume (Book %s)" % v, "author": "Solvej Balle", "editions": []}
            out = self.find(vols, book)
            self.assertEqual(len(out), 3)
            self.assertIn("/%s.jpg/" % v, out[0][0])

    def test_matching_edition_keeps_its_details(self):
        ed = {"isbn13": "9798217061884", "publisher": "Viking", "match": True, "country": "us"}
        out = self.find([{"trackName": "The Taper Man", "artistName": "Nick Harkaway",
                          "artworkUrl100": ART % "9798217061884.d"}], dict(self.BOOK, editions=[ed]))
        self.assertEqual(out[0][1]["edition"], ed)

    def test_apple_down_is_not_fatal(self):
        self.assertEqual(apple_urls(self.BOOK, lambda u: None), [])
        self.assertEqual(apple_urls(self.BOOK, lambda u: b"<html>busy"), [])


class TestSources(unittest.TestCase):
    def test_isbn13_to_10(self):
        self.assertEqual(isbn13_to_10("9781250357465"), "1250357462")
        self.assertIsNone(isbn13_to_10("9798000000001"))

    def test_source_urls(self):
        book = {"editions": [{"isbn13": "9781250357465", "isbn10": None, "ol_cover_ids": [14855941],
                              "gb_id": "gb123", "match": True}]}
        urls = [u for u, _ in source_urls(book)]
        self.assertIn("https://images-na.ssl-images-amazon.com/images/P/1250357462.01._SCRM_.jpg", urls)
        self.assertIn("https://covers.openlibrary.org/b/id/14855941-L.jpg", urls)
        self.assertTrue(any("gb123" in u for u in urls))
        self.assertTrue(all(m["edition"]["isbn13"] == "9781250357465" for _, m in source_urls(book)))


if __name__ == "__main__":
    unittest.main()
