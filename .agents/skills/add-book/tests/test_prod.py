import shlex, tempfile, unittest
from pathlib import Path
import _path  # noqa: F401
import prod

BOOK = {"title": "Automatic Noodle", "slug": "automatic-noodle", "author": "Annalee Newitz", "rating": 3,
        "date_read": "20251230", "year_read": "2025", "isbn13": "9781250357465", "editions": [],
        "edition_hint": None, "bookshop_url": "https://bookshop.org/p/books/x/1?ean=9781250357465&next=t",
        "notes": [], "tags": [{"name": "Annalee Newitz", "existing": False, "checked": True},
                              {"name": "list-2025", "existing": True, "checked": True},
                              {"name": "robots", "existing": False, "checked": False}]}


class Fake:
    def __init__(self, fail_on=None):
        self.calls, self.fail_on = [], fail_on

    def __call__(self, args, **kw):
        self.calls.append(args)
        cmd = " ".join(args)
        class R: pass
        r = R(); r.returncode = 0; r.stdout = ""; r.stderr = ""
        if self.fail_on and self.fail_on in cmd:
            r.returncode = 1; r.stderr = "boom"
        elif "post create" in cmd:
            r.stdout = "123\n"
        elif "media import" in cmd:
            r.stdout = "456\n"
        elif "config get" in cmd:
            r.stdout = "tok123\n"
        elif "--field=url" in cmd:
            r.stdout = "https://www.samryan.net/book/automatic-noodle/\n"
        elif "post list" in cmd:
            r.stdout = '[{"ID":5379,"post_title":"Automatic Noodle","post_status":"publish"}]'
        elif "term list" in cmd:
            r.stdout = '["fiction","science fiction"]'
        return r

    def remote_cmds(self):
        """wp argument lists of ssh calls, parsed back with shlex."""
        out = []
        for a in self.calls:
            if a[:2] == ["ssh", "nfsn"]:
                out.append(shlex.split(a[2]))
        return out


def image(d):
    p = Path(d) / "Automatic-Noodle.jpg"; p.write_bytes(b"jpg"); return p


class TestProd(unittest.TestCase):
    def test_create_command_sequence(self):
        f = Fake()
        with tempfile.TemporaryDirectory() as d:
            r = prod.create_draft(BOOK, image(d), runner=f)
        self.assertEqual(r["post_id"], 123)
        self.assertEqual(r["attachment_id"], 456)
        self.assertEqual(r["edit_url"], "https://www.samryan.net/wp-admin/post.php?post=123&action=edit")
        cmds = f.remote_cmds()
        first = cmds[0]
        self.assertEqual(first[:4], ["wp", "--path=/home/public", "post", "create"])
        self.assertIn("--post_status=draft", first)
        self.assertIn("--post_type=books", first)
        self.assertIn("--post_title=Automatic Noodle", first)
        self.assertIn("--post_name=automatic-noodle", first)
        metas = {(c[6], c[7]) for c in cmds if c[2:4] == ["post", "meta"]}
        for pair in [("date_read", "20251230"), ("_date_read", "field_50a1ec4bae202"),
                     ("year_read", "2025"), ("rating", "3"), ("book_author", "Annalee Newitz"),
                     ("_book_author", "field_50a1ea217a3fa"), ("_has_book_quotes", "0"),
                     ("book_source", ""), ("_ebook_highlights", "field_51603807baefe"),
                     ("amazon_affiliate_link", BOOK["bookshop_url"])]:
            self.assertIn(pair, metas)
        terms = [c for c in cmds if c[2:5] == ["post", "term", "set"]][0]
        self.assertEqual(terms[5:7], ["123", "post_tag"])
        self.assertIn("Annalee Newitz", terms); self.assertIn("list-2025", terms); self.assertNotIn("robots", terms)
        self.assertLess(cmds.index(first), cmds.index(terms))
        scp = [a for a in f.calls if a[0] == "scp"][0]
        self.assertEqual(scp[-1], "nfsn:/home/private/Automatic-Noodle.jpg")
        imp = [c for c in cmds if c[2:4] == ["media", "import"]][0]
        self.assertIn("/home/private/Automatic-Noodle.jpg", imp)
        self.assertIn("--post_id=123", imp); self.assertIn("--featured_image", imp)
        self.assertEqual(f.remote_cmds()[-1][:3], ["rm", "-f", "/home/private/Automatic-Noodle.jpg"])

    def test_no_image(self):
        f = Fake()
        r = prod.create_draft(BOOK, None, runner=f)
        self.assertIsNone(r["attachment_id"])
        self.assertFalse(any(a[0] == "scp" for a in f.calls))

    def test_quoting_hostile_title(self):
        f = Fake()
        evil = "Don't & \"Stop\"; rm -rf ~ $(id)"
        prod.create_draft(dict(BOOK, title=evil), None, runner=f)
        first = f.remote_cmds()[0]
        self.assertIn("--post_title=" + evil, first)
        self.assertEqual(f.calls[0][:2], ["ssh", "nfsn"])
        self.assertEqual(len(f.calls[0]), 3)

    def test_partial_create_reported(self):
        f = Fake(fail_on="media import")
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(prod.PartialCreate) as e:
                prod.create_draft(BOOK, image(d), runner=f)
        self.assertEqual(e.exception.created["post_id"], 123)
        self.assertIsNone(e.exception.created["attachment_id"])
        self.assertEqual(f.remote_cmds()[-1][:2], ["rm", "-f"])
        self.assertEqual(sum(1 for c in f.remote_cmds() if "create" in c), 1)

    def test_create_failure_is_plain_error(self):
        with self.assertRaises(prod.RemoteError):
            prod.create_draft(BOOK, None, runner=Fake(fail_on="post create"))

    def test_dry_run_runs_nothing(self):
        f = Fake()
        cmds = prod.create_draft(BOOK, None, runner=f, dry_run=True)
        self.assertEqual(f.calls, [])
        self.assertTrue(any("post create" in c for c in cmds))

    def test_never_publishes(self):
        f = Fake()
        with tempfile.TemporaryDirectory() as d:
            prod.create_draft(BOOK, image(d), runner=f)
        for a in f.calls:
            self.assertNotIn("publish", " ".join(a))

    def test_publish_is_last_step(self):
        f = Fake()
        with tempfile.TemporaryDirectory() as d:
            r = prod.create_draft(BOOK, image(d), runner=f, publish=True, fetch=lambda u: "Done")
        cmds = [c[2:] for c in f.remote_cmds() if c[:1] == ["wp"]]
        self.assertIn("--post_status=draft", cmds[0])  # built as a draft first
        i = cmds.index(["post", "update", "123", "--post_status=publish"])
        self.assertTrue(any(c[:2] == ["media", "import"] for c in cmds[:i]))
        self.assertEqual(r["status"], "publish")
        self.assertEqual(r["url"], "https://www.samryan.net/book/automatic-noodle/")

    def test_publish_clears_page_cache(self):
        urls = []
        r = prod.create_draft(BOOK, None, runner=Fake(), publish=True,
                              fetch=lambda u: urls.append(u) or "Done")
        self.assertEqual(urls, ["https://www.samryan.net/?action=wpfastestcache&type=clearcache&token=tok123"])
        self.assertIs(r["cache_cleared"], True)

    def test_cache_clear_failure_still_published(self):
        def boom(u):
            raise OSError("down")
        r = prod.create_draft(BOOK, None, runner=Fake(), publish=True, fetch=boom)
        self.assertEqual(r["status"], "publish")
        self.assertIs(r["cache_cleared"], False)
        r = prod.create_draft(BOOK, None, runner=Fake(), publish=True, fetch=lambda u: "Wrong token")
        self.assertIs(r["cache_cleared"], False)

    def test_cache_clear_without_token_is_false(self):
        self.assertIs(prod.clear_cache(runner=Fake(fail_on="config get"), fetch=lambda u: "Done"), False)

    def test_draft_does_not_clear_cache(self):
        urls = []
        r = prod.create_draft(BOOK, None, runner=Fake(), fetch=lambda u: urls.append(u) or "Done")
        self.assertEqual(urls, [])
        self.assertNotIn("cache_cleared", r)

    def test_draft_result_has_status(self):
        self.assertEqual(prod.create_draft(BOOK, None, runner=Fake())["status"], "draft")

    def test_publish_failure_leaves_draft_partial(self):
        f = Fake(fail_on="--post_status=publish")
        with self.assertRaises(prod.PartialCreate) as e:
            prod.create_draft(BOOK, None, runner=f, publish=True)
        self.assertEqual(e.exception.created["post_id"], 123)

    def test_dry_run_shows_publish(self):
        cmds = prod.create_draft(BOOK, None, runner=Fake(), dry_run=True, publish=True)
        self.assertIn("post_status=publish", cmds[-2])
        self.assertIn("wpfastestcache", cmds[-1])

    def test_cli_publish_from_choice_or_flag(self):
        seen = []
        orig = prod.create_draft
        prod.create_draft = lambda book, image, dry_run=False, publish=False: (
            seen.append(publish) or {"post_id": 1, "status": "x"})
        try:
            with tempfile.TemporaryDirectory() as d:
                c = Path(d) / "choice.json"
                c.write_text('{"book": {}, "publish": true}')
                prod.main(["create", "--choice", str(c)])
                c.write_text('{"book": {}}')
                prod.main(["create", "--choice", str(c)])
                prod.main(["create", "--choice", str(c), "--publish"])
        finally:
            prod.create_draft = orig
        self.assertEqual(seen, [True, False, True])

    def test_no_checked_tags_removes_hook_tag(self):
        f = Fake()
        b = dict(BOOK, tags=[dict(t, checked=False) for t in BOOK["tags"]])
        prod.create_draft(b, None, runner=f)
        self.assertTrue(any(c[2:5] == ["post", "term", "remove"] and "--all" in c for c in f.remote_cmds()))

    def test_list_tag_follows_date_read(self):
        f = Fake()
        b = dict(BOOK, date_read="20261228", year_read="2026",
                 tags=[{"name": "list-2027", "existing": False, "checked": True},
                       {"name": "fiction", "existing": True, "checked": True}])
        prod.create_draft(b, None, runner=f)
        terms = [c for c in f.remote_cmds() if c[2:5] == ["post", "term", "set"]][0]
        self.assertIn("list-2026", terms); self.assertNotIn("list-2027", terms)
        metas = {(c[6], c[7]) for c in f.remote_cmds() if c[2:4] == ["post", "meta"]}
        self.assertIn(("year_read", "2026"), metas)

    def test_create_output_with_notice_still_parsed(self):
        class Noisy(Fake):
            def __call__(self, args, **kw):
                r = Fake.__call__(self, args, **kw)
                if "post create" in " ".join(args):
                    r.stdout = "PHP Notice: something\n123\n"
                return r
        self.assertEqual(prod.create_draft(BOOK, None, runner=Noisy())["post_id"], 123)

    def test_unparseable_create_output_is_partial(self):
        class Garbled(Fake):
            def __call__(self, args, **kw):
                r = Fake.__call__(self, args, **kw)
                if "post create" in " ".join(args):
                    r.stdout = "Success? no id here"
                return r
        with self.assertRaises(prod.PartialCreate) as e:
            prod.create_draft(BOOK, None, runner=Garbled())
        self.assertIsNone(e.exception.created["post_id"])

    def test_interrupt_after_create_is_partial(self):
        class Interrupt(Fake):
            def __call__(self, args, **kw):
                if "meta update" in " ".join(args):
                    raise KeyboardInterrupt
                return Fake.__call__(self, args, **kw)
        with self.assertRaises(prod.PartialCreate) as e:
            prod.create_draft(BOOK, None, runner=Interrupt())
        self.assertEqual(e.exception.created["post_id"], 123)

    def test_reads(self):
        f = Fake()
        self.assertEqual(prod.find_duplicates("automatic noodle", runner=f)[0]["ID"], 5379)
        self.assertEqual(prod.tag_vocab(runner=f), ["fiction", "science fiction"])


if __name__ == "__main__":
    unittest.main()
