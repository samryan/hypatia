import io, tempfile, unittest
from pathlib import Path
from PIL import Image, ImageDraw
import _path  # noqa: F401
from covers import trim_borders, process, source_urls, isbn13_to_10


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
