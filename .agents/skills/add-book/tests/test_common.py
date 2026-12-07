import tempfile, unittest
from pathlib import Path
import _path  # noqa: F401
from common import slugify, cover_filename, read_json, write_json, workdir


class TestCommon(unittest.TestCase):
    def test_slugify(self):
        self.assertEqual(slugify("Automatic Noodle"), "automatic-noodle")
        self.assertEqual(slugify("Stop Stealing Sheep & Find Out How Type Works"),
                         "stop-stealing-sheep-find-out-how-type-works")
        self.assertEqual(slugify("Mundo Mendo: Book One"), "mundo-mendo-book-one")
        self.assertEqual(slugify("Where the Axe is Buried"), "where-the-axe-is-buried")
        self.assertEqual(slugify("Cien años de soledad"), "cien-anos-de-soledad")
        self.assertEqual(slugify("Don't Look Up!"), "dont-look-up")

    def test_slugify_transliterates_like_wordpress(self):
        self.assertEqual(slugify("Søren"), "soren")
        self.assertEqual(slugify("Ægypt"), "aegypt")
        self.assertEqual(slugify("Straße"), "strasse")
        self.assertEqual(slugify("Œuvres"), "oeuvres")
        self.assertEqual(slugify("Łódź"), "lodz")

    def test_cover_filename_non_latin_falls_back(self):
        self.assertEqual(cover_filename("ノルウェイの森", fallback="9784062748681"), "9784062748681.jpg")
        self.assertEqual(cover_filename("Søren"), "Soren.jpg")

    def test_workdir_cli_handles_apostrophes(self):
        import subprocess, sys
        r = subprocess.run([sys.executable, str(Path(__file__).resolve().parent.parent / "scripts" / "common.py"),
                            "workdir", "--title", "Ender's Game $(id) `x` \"q\""], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(Path(r.stdout.strip()).name, "enders-game-id-x-q")

    def test_cover_filename(self):
        self.assertEqual(cover_filename("The Price of Spring"), "The-Price-of-Spring.jpg")
        self.assertEqual(cover_filename("Mundo Mendo: Book One"), "Mundo-Mendo-Book-One.jpg")
        self.assertEqual(cover_filename("Don't Look Up!"), "Dont-Look-Up.jpg")

    def test_write_json_roundtrip_unicode(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.json"
            write_json(p, {"t": "Ψ"})
            self.assertEqual(read_json(p), {"t": "Ψ"})
            self.assertIn("Ψ", p.read_text(encoding="utf-8"))

    def test_workdir_created(self):
        p = workdir("test-slug-xyz")
        self.assertTrue(p.is_dir())
        self.assertEqual(p.name, "test-slug-xyz")


if __name__ == "__main__":
    unittest.main()
