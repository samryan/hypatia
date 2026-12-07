# Add-book skill: design

Date: 2026-12-07
Status: approved 2026-12-07

## Intent

Sam logs every book they read on samryan.net as a `books` post. The slowest part is the
cover: finding one at high enough resolution, of the edition they actually read, and
cropping out borders before resizing. Tags, slug, links and field entry are tedious too.

An agent skill (Claude Code or any agent that reads `.agents/skills/`) should turn "Automatic Noodle, 3 stars, finished Jan 23" into a
**draft** book post on production, with Sam choosing the cover visually from a page
they can open on their Mac or iPhone (over Tailscale). They review and publish the
draft themselves in wp-admin.

## Goals

- One command creates a complete draft: title, slug, ACF fields, tags, featured image
  (or no image, clearly reported, when no high-res cover exists).
- Sam reviews every detail before anything is written to production.
- Sam picks the cover by tapping it on a contact sheet of good candidates.
- Covers match the site's existing conventions without Sam touching an image editor.

## Non-goals

- Publishing. The skill only ever creates drafts.
- Writing review text, quotes or highlights (`post_content`, `book_quotes`,
  `ebook_highlights` stay empty).
- Bulk import or backfilling old books.
- Changing the theme.

## Anti-goals (a failure even if it "works")

- Touching the production database any way other than creating one new draft post and
  its one attachment. Never `sync.sh push`, never build locally and push.
- Attaching a low-res or wrong-edition cover without Sam seeing it first.
- Leaving a picker server or Tailscale route running after the skill finishes.
- Inventing tags that fragment the existing vocabulary (e.g. `sci-fi` next to
  `science fiction`), or creating any new tag Sam hasn't ticked.
- Writing anything to production before Sam has reviewed the details and confirmed.

## Current state (observed)

A recent book post (`books` post type, e.g. ID 5379 "Automatic Noodle") has:

| Thing | Value / convention |
|---|---|
| `post_title` | Book title, subtitle only when it's part of the title |
| `post_name` | sanitized title (`stop-stealing-sheep-find-out-how-type-works`) |
| `post_content`, `post_excerpt` | empty |
| `book_author` (ACF `field_50a1ea217a3fa`) | "Annalee Newitz" |
| `amazon_affiliate_link` (ACF `field_50a1ea557a3fb`) | Bookshop.org product URL, `https://bookshop.org/p/books/<slug>/<id>?ean=<ISBN13>&next=t` (occasionally a publisher/author page) |
| `rating` (ACF `field_50a1eb1fae200`) | integer 1–5 |
| `year_read` (ACF `field_50a1ec18ae201`) | `2026` |
| `date_read` (ACF `field_50a1ec4bae202`) | `20260123` (YYYYMMDD) |
| `book_source` (ACF `field_516037d7baefd`) | usually empty |
| `ebook_highlights`, `book_quotes` | empty; `_has_book_quotes` = `0` |
| Category | none on recent posts (older ones use "Books") |
| Tags | author name, `list-YYYY`, genre tags, sometimes a setting (e.g. "San Francisco") |
| Featured image | JPG named `Title-With-Hyphens.jpg`, 600–650px wide, original aspect ratio (≈900–1040px tall) |

Each ACF value also needs its `_fieldname` → field-key reference row, as above, or ACF
won't treat it as set.

Most-used genre tags: fiction, novel, history, biography, non-fiction, essays,
science fiction, memoir, design, philosophy, poetry, politics, fantasy, music, mystery,
business, historical fiction, stories, graphic novel, journalism, "history of information",
"American Revolution", favorite.

Environment:
- Production: NearlyFreeSpeech, reached with `ssh nfsn`. WP-CLI 2.12 is at
  `/usr/local/bin/wp`; WordPress lives at `/home/public`; ImageMagick is available there.
  `/home/private` is the non-public staging area (used by `sync.sh`).
- Local: MacBook Air (2), Python 3.9 with Pillow 11.3; no ImageMagick. Tailscale CLI at
  `/usr/local/bin/tailscale` (hostname looked up at runtime). `tailscale serve`
  already proxies `/` to `127.0.0.1:8090` for something else; that must be left alone.
- Local and production databases are separate; the local site is refreshed with
  `sync.sh pull`.

## Approaches considered

1. **Contact sheet in the browser, reply in terminal.** Static HTML page of numbered
   candidates; Sam types the number. Simplest, but awkward from a phone.
2. **Contact sheet served by a small local server, tap to choose.** Same page, but
   tapping a cover reports the choice back. Works from the phone over Tailscale.
3. **Fully automatic pick, terminal only.** Rejected: Sam can't see the cover until the
   draft exists, and the visual check is the point.

**Chosen: 2**, because Sam wants to pick from their phone over Tailscale, where tapping
beats switching to a terminal. Typing the number in the terminal still works as a fallback.

## Design

### Invocation

A project skill, `add-book`, in the cross-agent Agent Skills layout so non-Claude agents
(Codex and others that read `.agents/skills/`) can find it too. This follows the pattern
Sam already uses at user level (`~/.agents/skills/` holds the skill, and
`~/.claude/skills/` symlinks to it):

- Canonical: the theme repo, `wp-content/themes/hypatia/.agents/skills/add-book/`
  (`SKILL.md` + scripts + tests), committed to GitHub (`samryan/hypatia`, public).
- Symlink for Claude Code, also committed: `wp-content/themes/hypatia/.claude/skills/add-book`
  → `../../.agents/skills/add-book`.
- Symlink at the site root so agents started there find it too:
  `/Users/sam/Sites/samryan/.agents/skills/add-book` and
  `/Users/sam/Sites/samryan/.claude/skills/add-book` → the theme copy.

The theme deploy excludes dotfiles (`rsync --exclude='.*'`), so none of this reaches the
web root. The repo is public, so the skill must contain no secrets (it needs none: it
uses the `nfsn` SSH alias, and looks up the Tailscale hostname at runtime).
`.claude/settings.local.json` is added to the theme's `.gitignore` so it is never committed.
`SKILL.md` uses the standard frontmatter (`name`, `description`) and agent-neutral
instructions: it relies only on a shell, the bundled scripts, and asking the user in
plain text, never on Claude-specific tools. Invoked as `/add-book <free text>` in Claude
Code, or by asking any agent to "add a book", e.g.
`add-book Automatic Noodle, 3 stars, finished Jan 23`.

Inputs the agent parses from the text:
- **title** (required)
- **rating** 1–5 and **date finished**: only Sam knows these. If missing, ask once for
  both. A date without a year means the current year.
- optional **author**, **ISBN**, or an **edition hint** ("2024 Tor paperback"), used to
  disambiguate and to rank covers.
- optional extra tags.

### Steps

1. **Duplicate check.** Search production for a `books` post (any status) with the same
   title; if one exists, show it and stop unless Sam says to continue.
2. **Look up metadata** from Open Library and Google Books (no API keys): author,
   ISBN-13s for known editions, subjects/categories, publication year. If the title is
   ambiguous (several different books), ask Sam which.
3. **Propose tags:** author name, `list-<year read>`, plus genre/setting tags mapped onto
   the existing tag vocabulary (fetched from production). A suggested tag that doesn't
   already exist is marked as new and starts unticked on the review page (step 6); it
   is created only if Sam ticks it.
4. **Find the Bookshop link** for the chosen edition's ISBN-13, in the
   `…?ean=<ISBN13>&next=t` form. If none is found, leave the field empty and say so.
5. **Gather cover candidates** from several sources (Open Library large covers, Google
   Books at the highest zoom, Bookshop, Amazon's ISBN image URLs, publisher pages found
   by search), across the editions found. For each: auto-trim uniform borders with
   Pillow, then drop it if it's under 600px wide after trimming, and drop near-duplicates.
   Record source, pixel size and edition details (publisher, year, format, ISBN) where
   known. Rank edition-hint/ISBN matches first.
6. **Review page (contact sheet + details).** Start a Python stdlib HTTP server on
   `127.0.0.1` (a free port),
   and expose it with `tailscale serve --set-path /book-covers` so the root route is
   untouched. Print the local URL and
   the Tailscale URL (`https://<this Mac's tailnet name>/book-covers/`). The page is mobile-first:
   a grid of numbered, already-trimmed candidates with their source, size and edition.
   Tapping a cover selects it; each also has a **Trim more** control that crops further from the edges
   and shows the result before confirming. Page-level: **None of these** (the agent searches
   further, e.g. more editions or a web image search, and refreshes the sheet).
   Sam can also type the number into the terminal instead.

   The same page shows the details for review before anything is written: title, slug,
   author, Bookshop link, rating, date finished, and tags (existing ones ticked; new ones
   marked and unticked). Sam can edit these fields and tick or untick tags. One
   **Create draft** action submits the chosen cover and the reviewed details together.

   **No high-res cover:** if no candidate is at least 600px wide (including after
   "None of these"), the page says so plainly and still shows the details, and
   **Create draft** makes the post with no featured image. Small covers are not offered.
   The final report states that the draft has no cover.
7. **Prepare the image** (skipped when there's no cover): apply any extra trim, resize to 600px wide keeping the aspect
   ratio, save as high-quality JPEG named `Title-With-Hyphens.jpg`.
8. **Tear down:** stop the server and remove only the `/book-covers` serve route. This
   runs even if the skill fails or is interrupted after step 6.
9. **Create the draft on production** over `ssh nfsn` with WP-CLI:
   - `wp post create --post_type=books --post_status=draft` with title and slug
   - all ACF fields plus their `_field` key rows; `year_read` from the finish date;
     `_has_book_quotes` = 0
   - tags via `wp post term set`, which *replaces* tags. The theme's
     `hypatia_auto_tag_new_book` hook adds `list-<current year>` on creation; replacing
     the tags afterwards keeps a December book logged in January on the right year's list.
     *(Builder's call, from the review.)*
   - (if there's a cover) copy the image to `/home/private`, `wp media import --post_id=<id> --featured_image`,
     then delete the staged copy
10. **Report:** a short summary (title, author, rating, date, tags with new ones flagged,
    link, chosen cover) and the draft's edit link on samryan.net.

### Failure behavior

- If anything fails before step 9, nothing is written to production.
- If step 9 fails partway, report exactly what was created (post ID, attachment ID) so
  Sam can delete or fix it; don't retry blindly.

## Left to the builder

- How the skill is split between `SKILL.md` instructions and helper scripts (e.g. a
  Python script for candidate gathering/trimming, one for the picker server).
- Exact source URLs and scraping details for each cover source, and the border-trim
  threshold.
- How the picker server hands Sam's choice back to the agent (e.g. writes a JSON file and
  exits; the agent waits on it).
- Nothing further on location (settled above).
