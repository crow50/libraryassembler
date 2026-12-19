# PROTOTYPE: adoption preview at full-library size (#60)

Throwaway. Answers one question, then the validated decisions are folded into the real screen and this
directory is deleted from `main`. **Do not merge.** The branch is the primary source.

> Does the shared bulk and adoption preview (#48) stay usable at the size of a whole existing library?

Follows [ADR 0005](../../../docs/adr/0005-server-rendered-ui.md) (server-rendered, forms plus vendored htmx, no
CDN), [ADR 0002](../../../docs/adr/0002-adoption-moves-files-by-default.md) (the statement and the acknowledgement)
and the approach of the #59 prototype (`prototype/review-queue-59`): one route, structurally different layouts
behind `?variant=`, a floating switcher, in-memory state, one POST endpoint family that redirects (plain) or
returns a fragment (htmx).

## Run it

```
pip install flask sqlalchemy alembic           # what the app already needs
PYTHONPATH=src python -m libraryassembler.prototype_adoption --books 3000    # http://127.0.0.1:5062/prototype/adoption/
```

First run generates a synthetic library on disk (a few seconds, sparse files, near-zero disk) under the temp
folder, then scans it. `--books N` is the Calibre book count; N=500 is about 3k plan rows, 3000 about 20k, 18000
about 123k (the "100k files" ADR 0002 talks about). The scan is read-only: nothing is moved, and "Move N files"
only builds the list of journal rows it would write.

| switch | values |
|---|---|
| `?variant=` | `flat` every file, paged / `tree` groups first, opened one at a time / `exceptions` warnings first, one pattern for the rest |
| `?ack=` | `end` box at the end of every page / `sticky` bar that stays on screen / `step` its own page |
| `?htmx=0` | loads no script at all: plain forms and redirects, the ADR baseline |

The library: a Calibre-style tree with a real `metadata.db` (schema trimmed to what adoption reads), plain ebook
folders (with stray files) and plain audiobook folders (many parts). Seeded oddities: duplicates by title and
author (half also sharing an ISBN), formats listed in the database but missing on disk, 200+ byte titles,
characters illegal on some filesystems, plain-folder books also present in Calibre, audio formats on Calibre
books. Names are invented. The destination layout is an invented stand-in.

## What it answered

Measured on the Raspberry Pi this session ran on: local NVMe, warm file cache, headless Chromium on the same
machine over loopback. Counts are solid, timings are indicative.

### 1. How long does the preview take to build and render?

| Calibre books | plan rows | media | scan and plan build | server time per page (paged) | browser load of a paged page |
|---|---|---|---|---|---|
| 500 | 3,351 | 689 | 60-75 ms | 6-10 ms | not measured |
| 3000 | 20,214 | 4,136 | 370-680 ms | 22-28 ms | 230-425 ms |
| 18000 | 122,906 | 24,811 | 2.5 s (+67 MB RSS) | 100-137 ms | 440-540 ms |

- **The build is linear, about 20 microseconds a row**, split, at 123k rows, into listing and
  `stat`-ing every folder (about two thirds), deciding warnings (a fifth) and reading `metadata.db` (under a tenth). It is a background job at the large
  size, not a request: with a progress page polled by htmx (every 600 ms; plain fallback is a meta refresh) the
  123k build took 3.6 s end to end without htmx and 8 s with it (the polls compete with the scan for the
  interpreter lock, so poll less often or run the scan in a process).
- **Per-page cost is not the render, it is the counting.** Every page recounts the selected media (2, 14, 79 ms at
  the three sizes) for the counts strip and the statement. A real build keeps those aggregates and updates them
  on a selection change. A selection change itself is one set insert (under 1 ms).
- **Paging is mandatory, not a nicety.** The same flat table unpaged is 8.7 MB of HTML and takes 12.3 s to load
  at 20k rows (167k DOM nodes, a page 1.4 million pixels tall); at 123k rows (50 MB) it had not loaded after
  170 s.
- Not measured: a cold cache or a NAS source. The scan is directory listings and `stat` calls, which is exactly
  what a cold NFS or SMB share is slow at, so the warm numbers are a floor, not an estimate. Plain-folder
  identification is not part of the preview (it happens on the run), so none of it is counted here, and the
  OPFs are not parsed (the database is the evidence).

### 2. Are paging and group deselection enough to review it?

Task 1, find the media Calibre lists but cannot find on disk, then the over-long names. Task 2, leave out the
plain audiobook folders, every media with a same-format duplicate, and one author. 20k-row library; actions are
clicks and selects; the end state of flat and exceptions is identical (4,491 files, 3,686 media).

| | task 1 actions | task 2 actions | task 2 requests / KB (htmx) | task 2 full page loads (plain) |
|---|---|---|---|---|
| `flat` | 4 | 11 | 9 / 289 | 6 |
| `tree` | cannot (no way to a warning) | 5, but cannot leave out the duplicates | 6 / 112 | 4 |
| `exceptions` | 2 | 5 | 7 / 67 | 4 |

1. **Paging alone cannot review it.** 203 pages of 100 rows at 20k rows, 1,230 at 123k. Nobody reads that; the
   paged table is a look-up and audit view. The rows are also mostly not the point: 47% of the plan rows are
   moves, 33% are leftovers and 20% are the opf files the library writes.
2. **What people do review is groups and warnings.** 62 of 4,136 media carry a warning that needs a look; the
   other 4,074 follow one pattern. `exceptions` puts those 62 first, each warning bucket with a count and one
   click to leave out the lot. It is the only layout where the right action is also the short one.
3. **Group deselection is enough only with a bulk-by-warning action and a filter-then-act path.** Four source
   groups are the real unit; 1,394 author groups (5,560 at 123k) are too many to treat one by one and are only
   for the "leave out this one author" case. `flat` as first built had neither, so leaving out a source group
   meant one author at a time; I added "act on the filtered set" and task 2 came to 11 actions.
4. **Open points the prototype surfaced.** "Only this" (leave out everything else) is the likely first move of
   someone adopting in stages and needs to be explicit. Re-including a source group also forgets per-author
   exclusions inside it, which is a silent choice. A page of `flat` repeats an author's group header whenever
   books and audio formats alternate. The unit of a row (a file, 4.9 rows per media) is a decision, not a given:
   leftovers and opf writes should be behind a toggle.
5. **The risk of `exceptions`: "everything else" is a pattern nobody opened.** If a group's pattern is wrong the
   screen does not show it. Keep `flat` one click away (it is) and show the pattern per source group.
6. **A decision the data forced.** ADR 0002's join rule (same title and authors becomes one media with two
   copies) puts a second copy in the same format beside the first in 46 of 3,000 Calibre books (1.5%). The
   copy's naming in that case is not decided anywhere; the preview can only say so.

Not tested with a household member. "Enough to review" is my judgement from the counts above.

### 3. Does the acknowledgement read clearly?

- The statement opens every layout (what moves, out of where, into where, moved not copied, in bold that the old
  tool stops working, the undo) and its numbers and source list follow the selection (checked: leave out
  everything and it says so and the button is disabled).
- Placement: with `end`, the box is 4,818 px down a 5,104 px page, five screens below the statement, and on
  page 1 of 203. With `sticky` it is on screen at load. With `step` it is on its own page and restates the
  counts. The number in the checkbox label matched the counts strip in all three (9,561).
- Found and fixed here: with plain forms a refusal ("tick the box") redirected to the top of the page, so the
  message was off screen below the fold and nothing seemed to happen. Redirecting to `#ack` fixes it (verified).
- Found and kept: the sticky bar's wording is a shortened copy of the full text. Two wordings drift; use one.
- A second tab or a stale page cannot run an old selection: the form carries a revision and the server refuses
  a mismatch with the reason (verified with two tabs, plain and htmx). Each leave-out also adds a browser
  history entry in plain mode (3 actions, 3 entries); `hx-push-url="false"` removes that under htmx.
- Not verified: the Back button restoring a cached page (headless Chromium here showed fresh counts, so the
  stale-page case is covered only through the two-tab test, which uses the same mechanism); and whether anyone
  reads the box differently from the person who wrote it.

### 4. Does anything need more than forms plus htmx?

**No.** Everything is form posts, redirects, boosted links and forms, and one poll for the build progress. The
only script of my own is the arrow-key handler of the prototype's switcher, which is not part of the design.
Run with `?htmx=0` the same tasks complete with the same number of actions: the cost of the plain baseline
was full page loads (6 against 0 for task 2) and about 11% more bytes, with no clear time difference (880 ms
against 860 ms for the action chain). What does need server work that forms and htmx do not give for free:
a background job with progress for the build, cached aggregates for the counts, and a revision check on the run.

## What would change in the screen and the flow

- **Flow:** scan, then the build as a job with a progress page (seconds at 100k files, unknown on a NAS), then the
  preview, then review, then acknowledge, then run. The plan must be stored: the run uses the plan the household
  approved, and refuses it if the selection moved (as here) or if the source changed since the scan (not
  prototyped).
- **Screen:** statement, then counts, then warnings with their bulk actions (the `exceptions` shape), then the
  four source groups with leave out and only this, then the paged, filterable from-and-to table as the audit
  view with act-on-the-filtered-set. Author groups only by search. Leftovers and opf writes behind a toggle.
- **Acknowledgement:** one wording, a step of its own (or sticky with the full wording), with the numbers in the
  label and a refusal that stays in view.
- **Decide:** second copy in the same format (naming), re-include semantics, and whether a row is a file or a
  media.

## ADR 0005 still holds for this screen

Nothing here needed a client-side widget, so nothing in the ADR's "re-evaluate if a screen proves to need rich
client state" is triggered. The ADR says htmx is vendored; this uses the same vendored 2.0.4 (Zero-Clause BSD)
copy as #59.

## Not covered

Synthetic data and a trimmed Calibre schema, no real library; no household member tried it; warm cache, local
disk, no NAS; no OPF parsing; no identification of plain folders; nothing journaled and nothing moved; no copy
placement override (the statement would change); no real destination layout; no provenance (the adoption is an
activity with agents, ADR 0003); no phone width; no accessibility pass; two tabs but no concurrent members.
