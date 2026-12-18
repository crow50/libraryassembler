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
| Media, Copy, Part (by content hash), Release (snapshot when seen), metadata value (one field of one media, versioned) | **Entity** | Superseded values are kept, so a metadata edit gives a `wasDerivedFrom` chain. |
| Metadata fetch or edit, release seen / rejected / blocklisted, Grab, Arrival and Ingestion, Identification, Organization move (the Journal), Undo | **Activity** | Each has an agent, a time and an outcome. The Journal is the detail table of a move. An Undo is a new activity that `wasInvalidatedBy`-links the earlier one, never a rewrite. |
| Household member | **Agent** (person) | Stays in History as a name after removal. |
| The library itself, named by component (scheduler, ingestion worker, importer) | **Agent** (software) | |
| Metadata provider, Indexer, Download client | **Agent** (external service) | Named. Raw response bodies are cache, not provenance. |
| Embedded file metadata (and a Calibre `metadata.db` or OPF) | **Entity** attributed to the Part | Recorded as read from the file. |

### Gaps found

The code predates ADR 0003, so most of the mapping is design, not implementation. Raise each as an issue before building on it.

- **No spine yet.** `src/libraryassembler/models/` has only `Book`, `MediaItem` and `IngestionJob`: no activity, entity, agent or journal tables. ADR 0003 says the spine ships with the first journaled moves, before the first migration, so its shape is decided first.
- **Fetched metadata is not recorded as provenance.** `MetadataService.fetch_by_isbn` (`src/services/metadata.py`) returns a dict with one `source` label for the whole record: no per-field attribution and no retrieval time. `src/libraryassembler/routes/books.py` (the fetch route and `enrich_book_metadata`) copies it straight onto `Book` columns and only echoes `source` in the response. Nothing is stored. `MediaItem.source` is one free-text string.
- **A fetch overwrites what a person set.** Those same lines assign the provider's title, author, publisher, date, description and cover over the existing `Book` values whenever the provider returns one, and no earlier value is kept. That contradicts the rule below that a household edit always wins, and ADR 0003's kept, superseded values. Fix it before any scorer.
- **`Book` and `MediaItem` overlap** and neither is the Media / Copy / Part model in `CONTEXT.md`. Provenance has no stable entity to attach to until that is settled.
- **ADR 0003 puts no agent on embedded file metadata.** That is valid PROV (an entity with no recorded generation), but it means a wrong embedded value cannot be traced to a tool or publisher. Fine for v1; note it if embedded values start losing disputes.
- **No PROV export in v1** (by ADR). Anyone adding one must use the `prov` library over the spine rows.

## Truth discovery

The second data standard is **truth discovery** (TruthFinder-style: weigh conflicting claims about one fact by how reliable each source has proved). Here "source" means any claimant: a metadata provider, embedded file metadata, an indexer, a household member. LibraryAssembler is the repo most likely to need it, because it pulls the same facts from several places by design.

| Same fact, several claimants | Today | Where truth discovery fits |
|---|---|---|
| **Metadata values** (title, authors, series, position, narrator, edition, ISBN/ASIN) from Open Library, Google Books, Hardcover, Audnexus, embedded file metadata, a Calibre record, and the household | `fetch_by_isbn` takes the first provider that answers (Open Library, then Google Books) and the route overwrites the `Book` with it. Nothing records that another provider disagreed. No field-level precedence rule exists. `docs/research/metadata-sources.md` says no recommendation is made yet. | The core case, and the ticket that chooses providers should decide it. Store every provider's claim per field (ADR 0003 already keeps versioned values and per-field source), score each provider on how often its claims were confirmed or overridden by the household or by other agreeing providers, and pick the best-supported value. Providers do differ in kind: Open Library has no narrator, Google Books no series, so score per field, not per provider. |
| **Identification of an arrival**: identifiers, embedded metadata, names | Fixed order, and a **Review** state when unsure. | Claims here can disagree (embedded title vs folder name). A reliability score can feed the confidence that sends an arrival to Review. The household's decision is final. |
| **Release facts from several Indexers** (size, name; Torznab says `size` is reliable and enclosure length is not) | Not built. | Minor. Only if one release is listed by several indexers with different claims. |
| **Calibre adoption** | ADR 0002 already decides: a Calibre book is trusted as curated, a plain folder is not. | This is a hand-set source weight. Keep it as a stated rule and do not replace it with a score. |

Where it does **not** apply:

- **A household edit is not a claim to be weighed.** It always wins and is recorded as an edit (today's fetch route does not honour this; see the gaps). Undo reverts it. A computed score never overrides it.
- **Format rank** (Upgrade) is the household's own ordered list. Nothing to discover.
- **Moves, grabs and journals** have one writer each.

Rules for building it:

- Keep **claims** (provider, field, value, retrieved-at) separate from the **chosen value**, so a choice can be re-run when scores change. Claims are entities, the provider a software agent, `wasAttributedTo` it, using the spine above.
- Reliability is learned from what the household accepts, edits and reverts. That needs the spine and per-field attribution first (see the gaps above). Do not build a scorer ahead of them.
- No library is chosen or installed. Add one, or a small tested function over the claim records, in the first PR that actually computes a reliability score.
