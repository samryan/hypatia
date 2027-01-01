---
name: add-book
description: Add a book Sam has read to samryan.net as a draft or published post. Looks up the book, lets Sam pick a high-res cover and review every detail on a page served over Tailscale (works on the iPhone), then creates the post on production. Use when Sam asks to add, log or post a book they've read.
---

# Add a book to samryan.net

Turn something like "Automatic Noodle, 3 stars, finished Jan 23" into a `books` post on
production: published, or a draft if Sam unticks **Publish** on the review page. Sam picks the
cover and checks every detail on that page before anything is written.

## Rules

- **Sam decides.** Nothing is written to production until Sam presses **Create draft** or
  **Publish** on the review page (or picks a number in chat), and then only through
  `prod.py create`. **Publish** starts ticked; the post is a draft if Sam unticks it or says
  "draft" in chat. `create` follows the choice's `"publish"` value.
- Never run `sync.sh`, and never edit production any other way.
- New tags are created only if they're still ticked when Sam submits the review page. The
  author's tag starts ticked even when it's new; other new tags start unticked.
- Never upscale a cover. If there's no cover at least 600px wide, the draft gets no cover,
  and you tell Sam so.
- Bookshop blocks automated requests: don't scrape it, and don't disguise requests to get past it.
- Use plain-text questions to Sam. Ask at most once for anything missing.

## Setup

```sh
SKILL=<the directory containing this SKILL.md>
PY=/usr/bin/python3          # macOS system Python 3.9; has Pillow
S=$SKILL/scripts
```

Production is reached with `ssh nfsn` (key auth). The review page needs the Tailscale CLI.
Optional: with mozjpeg installed (`brew install mozjpeg`), `prepare.py` also re-packs the
cover losslessly. It's skipped quietly if mozjpeg is missing.

Optional: to keep a local copy of every cover, copy `.env.example` to `.env` and set
`COVERS_DIR`. `.env` is git-ignored: never commit it or put the folder's path in a tracked file.

## Workflow

1. **Parse the request.** Get the title, rating (1–5) and date finished (`YYYY-MM-DD`; a
   date without a year means its most recent occurrence that isn't in the future, so
   "Dec 28" said on Jan 3 is last year). Optionally get the author, ISBN, an
   edition hint ("2024 Tor paperback") and extra tags. If the rating or date is missing,
   ask once for both.

2. **Duplicate check.** `$PY $S/prod.py dupes --title "<title>"`. If it lists anything,
   show Sam the post(s) and stop unless they say to continue.

3. **Work dir and lookup.**
   ```sh
   W=$($PY $S/common.py workdir --title "<title>")
   $PY $S/bookmeta.py lookup --title "<title>" [--author "<author>"] [--isbn <isbn>] [--edition-hint "<hint>"] > $W/lookup.json
   ```
   Read `$W/lookup.json`. If more than one entry is a *different book* (not an omnibus or a
   translation of the same one), ask Sam which, listing title, author and year. Otherwise
   take the work with the exact title that has the most editions.

4. **Tags.** `$PY $S/prod.py tags > $W/vocab.json`. From the work's subjects, choose 2–5
   genre/setting tags in Sam's existing vocabulary: e.g. `fiction`, `novel`, `non-fiction`,
   `history`, `biography`, `memoir`, `essays`, `science fiction`, `fantasy`, `mystery`,
   `historical fiction`, `graphic novel`, `poetry`, `stories`, `design`, `philosophy`,
   `politics`, `music`, `business`, `journalism`, plus a setting when it matters ("San
   Francisco"). Prefer vocabulary spellings (`science fiction`, never `sci-fi`). Novels get
   both `fiction` and `novel`. The author tag (one per author) and `list-<year read>` are
   added for you.

5. **Bookshop link.** If you have a web search tool, search for
   `bookshop.org <title> <author>` and take a `https://bookshop.org/p/books/…` result for
   this edition. Normalize it to `…?ean=<ISBN13>&next=t`. If you can't, leave it out:
   Sam can paste it on the review page.

6. **Build book.json.**
   ```sh
   $PY $S/bookmeta.py build --lookup $W/lookup.json --work-key <key> --rating <n> --date <YYYY-MM-DD> \
       --tags "fiction,novel,…" --vocab $W/vocab.json [--isbn <isbn>] [--edition-hint "<hint>"] \
       [--bookshop-url <url>] --out $W/book.json
   ```

7. **Covers.** `$PY $S/covers.py gather --book $W/book.json --out $W`. It tries Amazon,
   Google Books, Open Library and the US Apple Books store. The same design can appear twice, as
   Sam's edition and as a much larger copy. Look at the images before giving Sam the links, and
   say which are flawed (grid lines, broken lettering) or belong to another volume of a series.

8. **Review page.** `$PY $S/picker.py start --work $W`. Give Sam both printed links
   (Mac and phone). Then wait: `$PY $S/picker.py wait --work $W`. Exit 2 means Sam hasn't
   finished yet: run it again (each call waits about 100 seconds, and keeps the page alive;
   if nothing calls `wait` for 3 minutes the page shuts itself down). Exit 3 means the page
   stopped without a choice: ask Sam whether to start it again.
   - Sam can also choose **Create without cover** there: the choice then has `"candidate": null`.
   - If Sam replies in chat with a number instead, run `$PY $S/picker.py submit --work $W --candidate <n>`.
     It will be published; add `--draft` if they ask for a draft.
   - If the choice has `"action": "more"`, look for more covers of this edition with your web
     tools (publisher's page, author's site, retailer images). Then run
     `$PY $S/covers.py gather --book $W/book.json --out $W --more --url <img-url> [--url …]`
     and go back to the start of this step. If nothing at least 600px wide turns up, start the
     page anyway: it offers a draft with no cover.

9. **Final image.** `IMG=$($PY $S/prepare.py --work $W)`. The output is empty when the draft has no cover.

10. **Create the post.**
    With a cover: `$PY $S/prod.py create --choice $W/choice.json --image "$IMG"`.
    Without one (empty `$IMG`): `$PY $S/prod.py create --choice $W/choice.json`.
    (Don't use `${IMG:+--image "$IMG"}`: zsh passes it as a single argument.)
    It reads `"publish"` from the choice: the post is built as a draft and published as the last
    step, then the page cache is cleared so it shows on the home and books pages. It prints
    `post_id`, `attachment_id`, `status`, `edit_url`, and when published `url` and
    `cache_cleared`. With a cover it also prints `local_copy`, the copy saved in `COVERS_DIR`
    (null if that isn't set). If there's a `local_copy_error`, the post is fine: fix the cause and run
    `$PY $S/archive.py --image "$IMG" --title "<title>"`. If `cache_cleared` is false, run `$PY $S/prod.py clear-cache` once; if that
    fails too, tell Sam to use "Delete Cache" in wp-admin. Exit 3 means a partial create: report
    exactly what was created (post ID, attachment ID) and the error, and stop. **Any** failure
    once `create` has started: don't retry until Sam has checked wp-admin for a new draft, or
    you'll make a duplicate.

11. **Report** to Sam in a few lines: title, author, rating, date read, tags (mark which are
    new), Bookshop link (or "none"), cover (or "**no cover: no high-res one found, you'll
    need to add one**"), whether the local copy was saved, whether it's a draft or published, and the edit link (plus the
    public link when published).

## If something goes wrong

- Interrupted while the page is up: run `$PY $S/picker.py stop --work $W`, then confirm that
  `tailscale serve status` shows no `/book-covers`. The `/` route belongs to something else:
  leave it alone.
- A published book doesn't show on the site: the page cache (WP Fastest Cache) is stale. Run
  `$PY $S/prod.py clear-cache`. Don't use `wp fastest-cache clear` over SSH: it can't delete the
  web server's cache files but still reports success. The clear needs the
  `WPFC_CLEAR_CACHE_URL_TOKEN` constant in production's `wp-config.php`; never print the token.
- Tests: `cd $SKILL && $PY -m unittest discover -s tests`
