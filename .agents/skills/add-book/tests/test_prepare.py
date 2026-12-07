import json, subprocess, sys, tempfile, unittest
from pathlib import Path
from PIL import Image
import _path  # noqa: F401
from prepare import prepare, lossless_optimize, MOZJPEG

Z = {"top": 0, "right": 0, "bottom": 0, "left": 0}
SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def src(d, w, h, name="c1.jpg"):
    p = Path(d) / name; Image.new("RGB", (w, h), (90, 10, 10)).save(p); return p


class TestPrepare(unittest.TestCase):
    def test_resize_to_600(self):
        with tempfile.TemporaryDirectory() as d:
            out = prepare(src(d, 1200, 1800), Z, "Red Harvest", Path(d))
            self.assertEqual(out.name, "Red-Harvest.jpg")
            self.assertEqual(Image.open(out).size, (600, 900))
            self.assertEqual(Image.open(out).format, "JPEG")

    def test_crop_then_resize(self):
        with tempfile.TemporaryDirectory() as d:
            out = prepare(src(d, 1000, 1500), dict(Z, bottom=0.1), "Red Harvest", Path(d))
            self.assertEqual(Image.open(out).size, (600, 810))

    def test_refuses_upscale(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                prepare(src(d, 700, 1000), dict(Z, left=0.1, right=0.1), "X", Path(d))

    def test_exactly_600_kept(self):
        with tempfile.TemporaryDirectory() as d:
            out = prepare(src(d, 600, 950), Z, "X Y", Path(d))
            self.assertEqual(Image.open(out).size, (600, 950))

    def test_lossless_optimize_keeps_pixels(self):
        if not Path(MOZJPEG).exists():
            self.skipTest("mozjpeg not installed")
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.jpg"
            Image.effect_noise((600, 900), 60).convert("RGB").save(p, "JPEG", quality=90)
            before = Image.open(p).convert("RGB").tobytes(); size = p.stat().st_size
            saved = lossless_optimize(p)
            self.assertGreaterEqual(saved, 0)
            self.assertEqual(p.stat().st_size, size - saved)
            self.assertEqual(Image.open(p).convert("RGB").tobytes(), before)

    def test_lossless_optimize_without_tool_is_noop(self):
        with tempfile.TemporaryDirectory() as d:
            p = src(d, 600, 900); data = p.read_bytes()
            self.assertEqual(lossless_optimize(p, tool="/nonexistent/jpegtran"), 0)
            self.assertEqual(p.read_bytes(), data)

    def test_lossless_optimize_rejects_changed_pixels(self):
        with tempfile.TemporaryDirectory() as d:
            p = src(d, 600, 900); data = p.read_bytes()
            fake = Path(d) / "fakejpegtran"
            fake.write_text("#!/bin/sh\nout=\"\"\nwhile [ $# -gt 1 ]; do [ \"$1\" = -outfile ] && out=$2; shift; done\n"
                            "/usr/bin/python3 -c \"from PIL import Image; Image.new('RGB',(600,900),(0,0,0)).save('$out','JPEG',quality=10)\"\n")
            fake.chmod(0o755)
            self.assertEqual(lossless_optimize(p, tool=str(fake)), 0)
            self.assertEqual(p.read_bytes(), data)

    def test_no_candidate_cli(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "choice.json").write_text(json.dumps(
                {"action": "create", "candidate": None, "crop": Z, "book": {"title": "Red Harvest"}}))
            (Path(d) / "candidates.json").write_text("[]")
            r = subprocess.run([sys.executable, str(SCRIPTS / "prepare.py"), "--work", d],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.strip(), "")
            self.assertFalse(list(Path(d).glob("*.jpg")))

    def test_cli_uses_edited_title(self):
        with tempfile.TemporaryDirectory() as d:
            src(d, 1200, 1800, "c2.jpg")
            (Path(d) / "choice.json").write_text(json.dumps(
                {"action": "create", "candidate": 2, "crop": Z, "book": {"title": "Red Harvest: A Novel"}}))
            (Path(d) / "candidates.json").write_text(json.dumps([{"id": 2, "file": "c2.jpg"}]))
            r = subprocess.run([sys.executable, str(SCRIPTS / "prepare.py"), "--work", d],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(Path(r.stdout.strip()).name, "Red-Harvest-A-Novel.jpg")


if __name__ == "__main__":
    unittest.main()
