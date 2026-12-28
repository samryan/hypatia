import io, json, tempfile, unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock
import _path  # noqa: F401
import archive, prod


class TestArchive(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.d = Path(t.name); self.folder = self.d / "Book Covers (x)"; self.folder.mkdir()
        self.img = self.d / "A-B.jpg"; self.img.write_bytes(b"one")

    def test_names(self):
        for title, want in [("Poor Charlie's Almanack", "Poor Charlies Almanack"),
                            ("Poor Charlie\u2019s Almanack", "Poor Charlies Almanack"),
                            ("H.M.S. Surprise", "HMS Surprise"),
                            ("On the Calculation of Volume (Book I)", "On the Calculation of Volume Book I"),
                            ("The Politics of Self-Determination", "The Politics of Self-Determination"),
                            ("Ducks: Two Years", "Ducks Two Years"), ("A \u2013 B/../C", "A B C"), ("???", "cover")]:
            self.assertEqual(archive.archive_name(title), want)

    def test_env_file(self):
        env = self.d / ".env"
        self.assertIsNone(archive.covers_dir(env))
        env.write_text('# note\nOTHER=1\nCOVERS_DIR="/a b (c)/d"\n')
        self.assertEqual(archive.covers_dir(env), Path("/a b (c)/d"))
        env.write_text("COVERS_DIR=\n")
        self.assertIsNone(archive.covers_dir(env))

    def test_save_never_overwrites(self):
        a = archive.save_cover(self.img, "A B", self.folder)
        self.assertEqual((a.name, a.read_bytes()), ("A B.jpg", b"one"))
        self.assertEqual(archive.save_cover(self.img, "A B", self.folder), a)  # same file: no second copy
        self.img.write_bytes(b"two")
        self.assertEqual(archive.save_cover(self.img, "A B", self.folder).name, "A B 2.jpg")
        self.assertEqual(a.read_bytes(), b"one")

    def test_missing_folder_is_not_created(self):
        with self.assertRaises(FileNotFoundError):
            archive.save_cover(self.img, "A B", self.d / "nope")
        self.assertFalse((self.d / "nope").exists())

    def create(self, folder, *extra):
        book = self.d / "book.json"; book.write_text(json.dumps({"title": "A B"}))
        out = io.StringIO()
        with mock.patch.object(prod, "create_draft", return_value={"post_id": 1}), \
             mock.patch.object(archive, "covers_dir", return_value=folder), redirect_stdout(out):
            code = prod.main(["create", "--book", str(book), "--image", str(self.img)] + list(extra))
        return code, json.loads(out.getvalue())

    def test_create_saves_copy(self):
        code, r = self.create(self.folder)
        self.assertEqual((code, r["local_copy"]), (0, str(self.folder / "A B.jpg")))

    def test_create_survives_failed_copy(self):
        code, r = self.create(self.d / "nope")
        self.assertEqual((code, r["post_id"], r["local_copy"]), (0, 1, None))
        self.assertIn("not found", r["local_copy_error"])

    def test_not_configured_or_dry_run(self):
        self.assertEqual(self.create(None), (0, {"post_id": 1, "local_copy": None}))
        self.assertNotIn("local_copy", self.create(self.folder, "--dry-run")[1])
        self.assertEqual(list(self.folder.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
