import contextlib, io, json, tempfile, threading, time, unittest, urllib.error, urllib.request
from pathlib import Path
from PIL import Image
import _path  # noqa: F401
import picker

BOOK = {"title": "Red Harvest", "slug": "red-harvest", "author": "Dashiell Hammett", "rating": 4,
        "date_read": "20251130", "year_read": "2025", "isbn13": "9780679722618", "editions": [],
        "edition_hint": None, "bookshop_url": "", "notes": [],
        "tags": [{"name": "Dashiell Hammett", "existing": True, "checked": True}]}


def make_work(d, n=2):
    w = Path(d)
    cands = []
    for i in range(1, n + 1):
        Image.new("RGB", (700, 1000), (i * 40, 0, 0)).save(w / ("c%d.jpg" % i))
        cands.append({"id": i, "file": "c%d.jpg" % i, "source": "amazon", "width": 700, "height": 1000,
                      "edition": None, "match": False})
    (w / "book.json").write_text(json.dumps(BOOK))
    (w / "candidates.json").write_text(json.dumps(cands))
    return w


class FakeRunner:
    def __init__(self, status=None):
        self.calls = []
        self.status = status or {"Web": {"h:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8090"}}}},
                                 "Self": {}}

    def __call__(self, args, **kw):
        self.calls.append(args)
        class R: pass
        r = R(); r.returncode = 0; r.stderr = ""
        if args[:3] == ["tailscale", "serve", "status"]:
            r.stdout = json.dumps(self.status)
        elif args[:2] == ["tailscale", "status"]:
            r.stdout = json.dumps({"Self": {"DNSName": "mac.tail1.ts.net."}})
        else:
            r.stdout = ""
        return r

    def kinds(self):
        out = []
        for a in self.calls:
            if "--set-path=/book-covers" in a:
                out.append("off" if a[-1] == "off" else "on")
        return out


class ServerCase(unittest.TestCase):
    def start(self, d, **kw):
        ready = threading.Event(); info = {}
        def on_ready(port): info["port"] = port; ready.set()
        res = {}
        t = threading.Thread(target=lambda: res.setdefault("r", picker.run(
            make_work(d), tailscale=False, timeout_s=10, on_ready=on_ready, **kw)), daemon=True)
        t.start(); self.assertTrue(ready.wait(5))
        return "http://127.0.0.1:%d" % info["port"], t, res

    def post(self, base, payload):
        req = urllib.request.Request(base + "/submit", data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        return urllib.request.urlopen(req, timeout=5)

    def valid(self, **over):
        p = {"action": "create", "candidate": 1, "crop": {"top": 0, "right": 0, "bottom": 0.02, "left": 0},
             "book": dict(BOOK)}
        p.update(over); return p


class TestPickerServer(ServerCase):
    def test_serves_data_and_images(self):
        with tempfile.TemporaryDirectory() as d:
            base, t, _ = self.start(d)
            data = json.load(urllib.request.urlopen(base + "/data.json"))
            self.assertEqual(data["book"]["title"], "Red Harvest")
            self.assertEqual(len(data["candidates"]), 2)
            self.assertEqual(urllib.request.urlopen(base + "/img/c1.jpg").status, 200)
            self.assertIn(b"Create draft", urllib.request.urlopen(base + "/").read())
            # also reachable under the tailscale mount prefix
            self.assertEqual(urllib.request.urlopen(base + "/book-covers/img/c2.jpg").status, 200)
            for bad in ("/img/../book.json", "/img/book.json", "/img/c9.jpg"):
                with self.assertRaises(urllib.error.HTTPError) as e:
                    urllib.request.urlopen(base + bad)
                self.assertEqual(e.exception.code, 404)
            self.post(base, self.valid()); t.join(5)

    def test_submit_writes_choice(self):
        with tempfile.TemporaryDirectory() as d:
            base, t, res = self.start(d)
            payload = self.valid()
            self.assertEqual(json.load(self.post(base, payload)), {"ok": True})
            t.join(5); self.assertFalse(t.is_alive())
            self.assertEqual(json.loads((Path(d) / "choice.json").read_text()), payload)
            self.assertEqual(res["r"], payload)

    def test_rejects_bad_submit(self):
        with tempfile.TemporaryDirectory() as d:
            base, t, _ = self.start(d)
            bad = [self.valid(candidate=99), self.valid(action="publish"),
                   self.valid(crop={"top": 0.5, "right": 0, "bottom": 0, "left": 0}),
                   self.valid(book=dict(BOOK, rating=7)), self.valid(book=dict(BOOK, date_read="2025-11-30")),
                   self.valid(book=dict(BOOK, slug="Bad Slug")), self.valid(book=dict(BOOK, title=" ")),
                   self.valid(book=dict(BOOK, bookshop_url="javascript:alert(1)"))]
            for p in bad:
                with self.assertRaises(urllib.error.HTTPError) as e:
                    self.post(base, p)
                self.assertEqual(e.exception.code, 400, p)
            self.assertFalse((Path(d) / "choice.json").exists())
            self.assertTrue(t.is_alive())
            self.post(base, self.valid()); t.join(5)

    def test_publish_flag_saved(self):
        with tempfile.TemporaryDirectory() as d:
            base, t, _ = self.start(d)
            with self.assertRaises(urllib.error.HTTPError) as e:
                self.post(base, self.valid(publish="yes"))
            self.assertEqual(e.exception.code, 400)
            self.post(base, self.valid(publish=True)); t.join(5)
            self.assertIs(json.loads((Path(d) / "choice.json").read_text())["publish"], True)

    def test_chat_submit_publishes_unless_draft(self):
        for draft, book, want in [(False, BOOK, True), (True, BOOK, False),
                                  (False, dict(BOOK, publish=False), False)]:
            with tempfile.TemporaryDirectory() as d:
                base, t, _ = self.start(d)
                (Path(d) / "book.json").write_text(json.dumps(book))
                (Path(d) / "picker.json").write_text(json.dumps({"local_url": base + "/"}))
                with contextlib.redirect_stdout(io.StringIO()):
                    picker.main(["submit", "--work", d, "--candidate", "1"] + (["--draft"] if draft else []))
                t.join(5)
                self.assertIs(json.loads((Path(d) / "choice.json").read_text())["publish"], want)

    def test_page_publishes_by_default(self):
        page = (picker.HERE / "page.html").read_text()
        self.assertIn('id="publish" checked', page)
        self.assertIn("data.book.publish !== false", page)  # an unticked box survives "None of these"

    def test_more_action(self):
        with tempfile.TemporaryDirectory() as d:
            base, t, _ = self.start(d)
            self.post(base, self.valid(action="more", candidate=None)); t.join(5)
            self.assertEqual(json.loads((Path(d) / "choice.json").read_text())["action"], "more")

    def test_no_candidates_allows_null_create(self):
        with tempfile.TemporaryDirectory() as d:
            w = make_work(d, n=0)
            ready = threading.Event(); info = {}
            t = threading.Thread(target=lambda: picker.run(w, tailscale=False, timeout_s=10,
                on_ready=lambda p: (info.setdefault("p", p), ready.set())), daemon=True)
            t.start(); ready.wait(5)
            self.post("http://127.0.0.1:%d" % info["p"], self.valid(candidate=None)); t.join(5)
            self.assertIsNone(json.loads((Path(d) / "choice.json").read_text())["candidate"])

    def test_create_without_cover_allowed_with_candidates(self):
        with tempfile.TemporaryDirectory() as d:
            base, t, _ = self.start(d)
            self.post(base, self.valid(candidate=None)); t.join(5)
            self.assertIsNone(json.loads((Path(d) / "choice.json").read_text())["candidate"])

    def test_more_saves_edited_book(self):
        with tempfile.TemporaryDirectory() as d:
            base, t, _ = self.start(d)
            self.post(base, self.valid(action="more", candidate=None, book=dict(BOOK, rating=2))); t.join(5)
            self.assertEqual(json.loads((Path(d) / "book.json").read_text())["rating"], 2)

    def test_rejects_crop_below_600(self):
        with tempfile.TemporaryDirectory() as d:
            base, t, _ = self.start(d)
            with self.assertRaises(urllib.error.HTTPError) as e:
                self.post(base, self.valid(crop={"top": 0, "right": 0.08, "bottom": 0, "left": 0.08}))
            self.assertEqual(e.exception.code, 400)
            self.post(base, self.valid()); t.join(5)

    def test_stops_when_heartbeat_goes_stale(self):
        with tempfile.TemporaryDirectory() as d:
            w = make_work(d)
            (w / "heartbeat").write_text("")
            import os
            os.utime(w / "heartbeat", (time.time() - 999, time.time() - 999))
            t0 = time.time()
            r = picker.run(w, tailscale=False, timeout_s=30, max_idle_s=60, poll_s=0.1)
            self.assertIsNone(r)
            self.assertLess(time.time() - t0, 5)

    def test_timeout_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            r = picker.run(make_work(d), tailscale=False, timeout_s=0.3)
            self.assertIsNone(r)
            self.assertFalse((Path(d) / "choice.json").exists())


class TestTailscale(unittest.TestCase):
    def test_tailscale_off_on_interrupt(self):
        fake = FakeRunner()
        orig = picker._wait
        def boom(ev, timeout):
            raise KeyboardInterrupt
        picker._wait = boom
        try:
            with tempfile.TemporaryDirectory() as d:
                with self.assertRaises(KeyboardInterrupt):
                    picker.run(make_work(d), tailscale=True, timeout_s=5, runner=fake)
        finally:
            picker._wait = orig
        self.assertEqual(fake.kinds(), ["on", "off"])
        self.assertTrue(all("/" != a[-1] for a in fake.calls))

    def test_clears_stale_route_first(self):
        status = {"Web": {"h:443": {"Handlers": {"/": {"Proxy": "x"}, "/book-covers": {"Proxy": "y"}}}}}
        fake = FakeRunner(status)
        with tempfile.TemporaryDirectory() as d:
            picker.run(make_work(d), tailscale=True, timeout_s=0.2, runner=fake)
        self.assertEqual(fake.kinds(), ["off", "on", "off"])

    def test_refuses_when_funnel_on(self):
        status = {"AllowFunnel": {"h:443": True}, "Web": {"h:443": {"Handlers": {"/": {"Proxy": "x"}}}}}
        fake = FakeRunner(status)
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(RuntimeError):
                picker.run(make_work(d), tailscale=True, timeout_s=0.2, runner=fake)
        self.assertEqual(fake.kinds(), [])

    def test_public_url_from_status(self):
        self.assertEqual(picker.public_url(FakeRunner()), "https://mac.tail1.ts.net/book-covers/")


if __name__ == "__main__":
    unittest.main()
