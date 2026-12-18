# PROTOTYPE: review queue screen (#59)

Throwaway. Answers one question, then the validated decisions are folded into the real screen and this
directory is deleted from `main`. **Do not merge.** The branch is the primary source.

> Does the review queue work as a server-rendered page ([ADR 0005](../../../docs/adr/0005-server-rendered-ui.md))
> when the household works through a real backlog?

## Run it

```
pip install flask sqlalchemy requests          # what the app already needs
PYTHONPATH=src python -m libraryassembler.prototype_review      # http://127.0.0.1:5059/prototype/review/
```

Three structurally different layouts of the same screen, switched with `?variant=` or the bar at the bottom
(left/right arrow keys also work):

| variant | shape | JavaScript |
|---|---|---|
| `stack` | every copy is a card with the full evidence table; plain forms, redirect back to the next card | none on the screen |
| `table` | one dense row per copy (best candidate only); a row expands for evidence, search, hand entry | htmx |
| `focus` | rail of every copy, one copy's evidence at a time, next open copy loads itself | htmx + ~8 lines for keys |

State is in memory (nothing is written; "Reset sample data" restarts the backlog). The 39 sample copies in
`data.py` are invented: real titles, generated identifiers, no provider is called. They include a series pack
(one arrival, three copies, one with a wrong top candidate), an audiobook of 14 parts whose tags disagree,
tied candidates decided only by narrator or duration, copies with no embedded metadata, and four that no
provider knows. `htmx.min.js` 2.0.4 (Zero-Clause BSD) is vendored under `static/`, never loaded from a CDN.

One POST endpoint serves all three: a plain form post redirects back (the ADR's baseline); with `HX-Request` it
returns only the changed fragment.

## What it answered

Measured by driving each layout in a real browser through the same two tasks (loopback on a Raspberry Pi, so
timings are indicative only). Task 1: clear the first ten copies in queue order (one has a wrong top candidate).
Task 2: the six hard copies (second candidate x3, search and pick, enter by hand, leave unidentified).

| | actions | scrolls to reach the next control | full page loads | htmx requests | bytes moved |
|---|---|---|---|---|---|
| Task 1 `stack` | 10 | 0 | 10 | 0 | 1,292 KB |
| Task 1 `table` | 11 | 0 | 0 | 11 | 14 KB |
| Task 1 `focus` (mouse / keys) | 10 / 10 | 0 / 0 | 1 | 10 | 206 KB |
| Task 2 `stack` | 14 | 4 | 7 | 0 | 967 KB |
| Task 2 `table` | 19 | 4 | 0 | 12 | 34 KB |
| Task 2 `focus` (mouse / keys) | 15 / 16 | 1 / 1 | 1 | 11 | 207 KB |

1. **Clearing ten without losing the place: yes, with plain forms alone.** Ten easy copies is ten clicks in every
   layout. `stack` keeps the place by redirecting to `#item-N` (no scrolling needed), `table` never moves, and
   `focus` loads the next open copy itself; reloading mid-queue returns to the same copy (`HX-Push-Url`).
   What differs is what happens around the clicks:
   - **The last action is invisible.** In `stack` and `focus` the next copy replaces what you just did, so the
     "Confirmed, Undo" line is off screen. Needs an "undo last" line on the next view (a flash message works for
     plain forms and as an htmx out-of-band swap).
   - **`stack` weight grows with the queue**: 130 KB per click at 39 copies, linear. A real backlog needs a
     window of open copies per page (the ADR's "bookmarkable page" still holds).
   - **`table` piles up finished rows** above the open ones (the first ten resolved rows fill the screen); hides
     the alternatives, so any copy that is not "confirm the first" costs an extra expand (19 vs 14 actions).
   - **Jumping to the hard copies** costs 4 scrolls in `stack` and `table`, 1 in `focus` (the rail). A filter by
     reason would serve all three.
   - **Back button is stale** in `stack` and `focus`: Back shows a resolved copy open again with a live Confirm,
     and the server accepts it, silently replacing the earlier decision. Actions must check the copy's current
     state and answer "already resolved by ..., undo it first?" (also what two members clearing one queue need).
2. **Is the right choice obvious from the side-by-side evidence? Mostly, for me, once the colouring was right.**
   Each cell is judged against *the file* (agrees / contradicts / the file says nothing), never candidate against
   candidate; the first version coloured candidates' unrelated fields amber and misled. A per-candidate "k of n
   fields match the file" is the sentence people will read. The hard cases read at a glance: the Hobbit tie is the
   narrator row, the Dune tie is the duration row, the Abaddon's Gate copy has an embedded ISBN that agrees with the
   *wrong* candidate while title, series and position agree with the right one (3 of 6 vs 5 of 6). That copy's top
   candidate by confidence (71% vs 69%) is wrong, so **rank alone must not preselect or bulk-confirm**: "confirm the
   best candidate for all 3" on the pack resolves it as Caliban's War. A rule "top candidate contradicts nothing in
   the file and leads by 0.10 or more" kept all 5 wrong tops out of a bulk set and still admitted 27 of the 35 copies
   with candidates (it held back 3 right ones). That is one hand-made data set, not evidence the rule is safe.
   **Not tested with a household member.** "Obvious" means obvious to the person who wrote the data.
3. **Does anything need more than forms plus htmx? No.** Everything above is form posts, htmx attributes
   (`hx-post`, `hx-get`, `hx-target`, `hx-swap`, `hx-push-url`, out-of-band swaps) and server templates. The only
   JavaScript is optional keyboard sugar on `focus` (c/1/2/3 confirm, s search, x leave, z undo, j/k move): 10 keys
   cleared ten copies in 10 presses, equal to 10 clicks, so it is about comfort, not capability. Nothing needed
   client-side state. Gaps found are server work: undo-last, a window of open copies, state checks on every action,
   a reason filter, bulk-confirm limits.
   Not solved: **a phone or tablet**. None of the layouts survives 390 px wide (the matrix clips or crushes). I
   expect CSS alone (one candidate per block) to fix it but did not try.

## ADR 0005 still holds for this screen

No screen here needed a client-side widget, so nothing in the ADR's "re-evaluate if a screen proves to need rich
client state" is triggered. Two notes for the ADR and the screen:

- The ADR allows "a small vendored library" but does not name one; this prototype read that as htmx, vendored. If
  htmx is the intent, name it in the ADR so the next contributor does not pick another.
- The existing landing page (`templates/index.html`) loads water.css from a CDN, which the ADR forbids.

## What I would change in the real screen

- Master/detail (`focus`) for the copy being decided, with the rail doubling as the place-keeper and filterable by
  reason. Swap only the pane and the rail row, not the whole rail (206 KB for ten resolves is avoidable).
- Evidence as the matrix here: columns file / parsed name / up to three candidates, cells judged against the file,
  a "k of n match" line, a kind warning on a candidate of the wrong kind, parts listed behind a toggle.
- An undo line after each decision, state checks on every action, and a window of open copies per page.
- Bulk confirm only for copies whose top candidate contradicts nothing in the file, behind one confirmation that
  lists what will be confirmed. Prototype that list before building it; multi-select was not exercised here.

## Not covered

No provenance is recorded (a confirm, pick or hand entry is an Identification activity by a member, ADR 0003);
no real provider search (it would be a live call inside a request, with latency and rate limits, #24); no
concurrent members; no backlog beyond 39 copies; no accessibility pass; the confidence numbers are invented, not
from truth discovery (ADR 0008).
