# Agent Workflow

- **Shared Workspace**: All agents work in the project root.
- **Directories**:
  - `docs/`: Documentation and written content.
  - `designs/`: Design specs and visual plans.
  - `assets/`: Final creative assets.
  - `src/`: Source code.
- **Mandatory Git**:
  - Commit deliverables (code, designs, docs, assets) directly to the repository.
  - No "mental notes" or local-only files.
  - Commit early and often.
- **Branching**: Use feature branches for new work (`feature/name`).
- **Pull Requests**: Open PRs for review before merging to main.

## Review screenshots

`python e2e/screenshots/capture.py` writes a fixed set of phone and desktop pictures to `screenshots/latest/`, for a UI review. See `docs/screenshots.md`.

## The look

Pages are server-rendered templates on **Pico CSS** (vendored, `static/vendor/pico`), with the app's own `static/app.css` on top. Rules:

- **Colours are tokens.** `app.css` has two token blocks, light and dark (the dark one follows the device). A rule uses `var(--la-...)`, never a colour of its own. A new text-on-background pair goes in `TEXT_PAIRS` in `tests/test_theme_contrast.py`, which keeps text at 4.53:1 and field edges and focus rings at 3:1 in both themes.
- **One corner radius** (`--la-radius`) for every button, field, tab, badge and box. Do not give a Pico search form `role="search"` (Pico draws it as a pill): wrap it in `<search>`. Do not put `role="group"` on a row of links (Pico joins them into one button).
- **Phone first.** A tap target is 44 px high. A list of books is the shelf (`templates/_library_list.html`), not a table. A format is the Ebook or Audiobook badge and a state is a state badge (`templates/_ui.html`); never colour alone.
- **Times are `|local_time`**, which draws a `<time>` the browser rewrites in the viewer's time zone (UTC without script). Never format a time with `strftime` in a template.
- **Words are the ones a person would say.** No ids ("media 2"), no state names from the code, no em dashes.
- Pages work with no script: `static/layout.js` only collapses the menu, rewrites times and hides a cover that did not load.
- A menu entry for a page that is not built has `built=False` in `ui.MENU`, so no link leads nowhere.
- A cover is fetched by the server from Open Library once (by ISBN) and served from `/media/<id>/cover`; the browser never contacts another host.

## Agent skills

### Issue tracker

Issues are tracked in GitHub Issues for `crow50/libraryassembler` (via the `gh` CLI). See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `CONTEXT.md` + `docs/adr/` at the repo root. See `docs/agents/domain.md`.

## Provenance

The standard is **W3C PROV-DM**, and this repo already decided how it applies: [ADR 0003](docs/adr/0003-one-shared-provenance-spine.md) (one shared provenance spine) and `CONTEXT.md` (**Provenance**, **History**, **Journal**, **Undo**). Follow those; this section only adds the rules for agents. Use PROV vocabulary (entity, activity, agent, `used`, `wasGeneratedBy`, `wasAssociatedWith`, `wasDerivedFrom`, `wasAttributedTo`, `wasInvalidatedBy`) wherever you describe or record who did what to what, including internal tracking such as handoffs, PR descriptions and issue notes. For your own work: the session is an activity, commits and files are entities, you are a software agent acting on behalf of the human.

- **Use the `prov` library** ([trungdong/prov](https://github.com/trungdong/prov), MIT, Python) for any PROV document, serialisation or export. Never hand-write PROV-N, PROV-JSON or PROV-O serialisers or a graph model. It is not installed: add it to `pyproject.toml` in the first PR that actually builds PROV output (ADR 0003 defers the export past v1), and say so in that PR.
- **The spine's tables are the source of truth, not a PROV file.** ADR 0003 stores activities in the database because undo and crash recovery need relational guarantees. A PROV document is a projection of those rows. Do not add a second write path or let the two drift.
- **Keep ids stable** (activity and entity row ids, one namespace) and put the activity kind in `prov:type`, so metrics can be computed from the PROV document later. No credentials, API keys or tokens in attributes.
- **Use the domain words.** In `CONTEXT.md` a *metadata provider* is not a *source* (Usenet, torrent, upload, adoption). Say "provider" for a metadata service and keep "source" for where media comes from.

### The PROV mapping

| LibraryAssembler | PROV | Notes |
|---|---|---|
| Media, Copy, Part (by content hash), Release (snapshot when seen), metadata value (one field of one media, versioned) | **Entity** | Superseded values are kept, so a metadata edit gives a `wasDerivedFrom` chain. ADR 0008 adds two more kinds of entity: a provider's **claim** for a field (including the losing ones) and a **trust score** per provider and field. See the gaps. |
| Metadata fetch or edit, nightly truth discovery run, release seen / rejected / blocklisted, Grab, Arrival and Ingestion, Identification, Organization move (the Journal), Undo | **Activity** | Each has an agent, a time and an outcome. The Journal is the detail table of a move. An Undo is a new activity that `wasInvalidatedBy`-links the earlier one, never a rewrite. A truth discovery run `used` the claims and `wasGeneratedBy`-produced the trust scores and chosen values (ADR 0008). |
| Household member | **Agent** (person) | Stays in History as a name after removal. |
| API client (an API key's label, through the API or the MCP server) | **Agent** (software), `actedOnBehalfOf` the member | The member stays responsible. The key's id is stored, never the key. ADR 0009. |
| The library itself, named by component (scheduler, ingestion worker, importer) | **Agent** (software) | |
| Metadata provider, Indexer, Download client | **Agent** (external service) | Named. Raw response bodies are cache, not provenance. |
| Embedded file metadata (and a Calibre `metadata.db` or OPF) | **Entity** attributed to the Part | Recorded as read from the file. |

### Gaps found

Checked against `main` after ADR 0008 (#61) and the prototype's removal (#53). Raise each as an issue before building on it.

- **The spine's schema exists; nothing records to it yet.** Migration `0002_provenance_spine` (#81) creates it and [docs/provenance-spine.md](docs/provenance-spine.md) records the decisions. Components record through `src/libraryassembler/provenance/recording.py` (#82) and never build spine rows themselves; History is read through `provenance/history.py` (#83). ADR 0003 says the spine ships with the first journaled moves, so no move may be journaled elsewhere.
- **The prototype is gone; do not model on it.** `Book`, `MediaItem`, `IngestionJob`, `routes/books.py` and `services/metadata.py` were removed in #53. #65 records one defect they had (a metadata fetch overwrote a member's edits, and kept no earlier value). The rebuilt fetch must not repeat it.
- **ADR 0003 and ADR 0008 now agree on the entities** (settled 2026-12-24, ADR 0003's amendment). A provider's claim is a field of a kept extracted record (`provider_record`, or an item's `evidence`), not a spine entity; extracted records are kept forever and raw bodies never; trust scores are `trust_score` entities, one per source and field per run, derived from the previous run's; a chosen value is a `field_value` entity that lists the ids of its supporting records and carries `disputed` when the contest was close. Build the chooser to that.
- **Embedded file metadata and Calibre records are named sources** (agents of kind service), so each carries its own trust score.
- **No PROV export in v1** (by ADR 0003). Anyone adding one must use the `prov` library over the spine rows.

## Truth discovery

The second data standard is **truth discovery** (TruthFinder-style: weigh conflicting claims about one fact by how reliable each source has proved). This repo has decided it: [ADR 0008](docs/adr/0008-truth-discovery-for-conflicting-metadata.md) (#61) and the `CONTEXT.md` entries **Truth discovery** and **Disputed**. Follow those; this section only adds the rules for agents. In ADR 0008 a "source" is any claimant for a metadata field: a metadata provider, embedded file metadata, or a Calibre record. It is not the media **Source** (Usenet, torrent, upload, adoption).

| Same fact, several claimants | Decision | Notes for agents |
|---|---|---|
| **Single-valued metadata fields**: title, authors, series and position, narrator, duration, publisher, publication date, language | **Truth discovery** (ADR 0008). Trust is per source and per field, seeded in #26's order (Hardcover, Audnexus, Open Library) and recomputed across the library by a nightly job. | Providers differ in kind, so never score a provider as a whole. A close contest marks the field **Disputed**; a disputed field does not send the copy to Review. A changed winner is applied as an activity credited to the library, and one that would rename or move files waits in the bulk preview. |
| **Identifiers** (ISBN, ASIN, and so on) | A union (ADR 0008). | Nothing to weigh. |
| **Covers** | Embedded cover first (#26). | Not truth discovery. |
| **Description** | The most trusted source that has one (ADR 0008). | Not a fact to vote on. |
| **Which media an arrival is** (Identification) | #20's signal order. ADR 0008 leaves it unchanged. | Do not feed truth discovery scores into Identification or Review. |
| **Calibre adoption** | ADR 0002: a Calibre book is trusted as curated and creates its media without review. ADR 0008: its record is one source for field values during adoption. | Both hold: ADR 0002 decides which media exists, ADR 0008 decides how its field values compete. |
| **Release facts from several Indexers** (size, name) | Not decided, and not in ADR 0008's field list. | Minor. Raise a ticket only if one release is listed by several indexers with different claims. |

Where it does **not** apply:

- **A member's edit is not a vote.** It always wins and a refresh never overwrites it (ADR 0008, from #26). It is recorded as a revision, and Undo reverts it. A computed score never overrides it.
- **Format rank** (Upgrade) is the household's own ordered list. Nothing to discover.
- **Moves, grabs and journals** have one writer each.

Rules for building it:

- **Do not install a library.** ADR 0008 rejected the `truthdiscovery` package (last release March 2023, pins old Flask, scipy and others, cannot install beside the app). Write the small module (about 100 lines) it describes, tested against the paper's worked example (Yin, Han and Yu, KDD 2007), in the first PR that builds the nightly trust job.
- Keep **claims** separate from the **chosen value**, so a choice can be re-run when trust changes. Claims are entities, each provider a software agent, `wasAttributedTo` it. Each nightly run is a PROV activity on the spine (see the mapping above).
- Trust is learned from **agreement between sources**, which is how TruthFinder works. Nothing a member does is a vote. A library with few books learns little, so the seeded order carries it until there is evidence.
- The thresholds (iterations, the close-contest margin, per-field similarity) are spec values that need tuning against a real library. Do not present them as settled.

## Service layer

Pages, the API and (slice 14) the MCP server are thin fronts over one service layer ([ADR 0009](docs/adr/0009-api-mcp-and-agent-integration.md), spec rule 13). Business logic lives in service functions, in the module of the glossary component they belong to (for example `health.py`); there is no top-level `services/` package (ADR 0004). A service takes the session it works in, so it does not depend on which front called it.

- **A route parses input, calls a service and renders.** Routes live in `src/libraryassembler/routes/`. They do not import SQLAlchemy or models, do not call `.execute()`, `.commit()` and the like, and stay short. `tests/test_service_layer.py` fails on any of that. If a route needs more, the logic is a service.
- **A feature is not done until its API endpoint and a test exist.** An endpoint is a route under `/api/v1` decorated with `spec.validate` (`libraryassembler.api.spec`), with Pydantic models for its query, body and response, so it is in the OpenAPI document; `tests/test_api_v1.py` fails if a `/api/v1` route is missing from it.
- **A refusal raises `ApiRefusal(code, details)`** with a code from the closed list in `reasons.py`, which becomes RFC 9457 problem details. Never invent a free-text error for a refusal.
- **A list uses `PageParams` and `paginate`** from `libraryassembler.api.paging`: an ascending sort that ends in a unique column, 50 items by default and 200 at most.
- **A form post redirects with its message** through `ui.redirect_with_flash`, so a confirmation or refusal is visible on the next page.

## Running version

The app shows its running version, as Plant Dashboard does: the commit's date and short id, for example `2026-12-22 (80c69d8)`. It is in the layout's footer, in the API's `/api/v1/health` answer and from `libraryassembler --version`. It is set at build time and never typed in: every build runs `libraryassembler stamp-version`, which writes `_build_info.json` (git-ignored, shipped in the package) from the commit being built, using `GITHUB_SHA` in CI. CI does this before the tests, a Docker image build must do it (the Dockerfile's `COMMIT` and `COMMIT_DATE` build arguments, which the Publish image workflow sets), and blue runs that image. A build that is not stamped and is not a git checkout reports `unknown`, which is a build to fix. When the Settings page exists (slice 2), the version belongs in Settings > System as well.
