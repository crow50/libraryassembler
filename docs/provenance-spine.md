# The provenance spine: schema decisions

The shape of the spine (ADR 0003, ADR 0009, spec 4.3), as migrated in `0002_provenance_spine` and modelled in `src/libraryassembler/provenance/`. The tables are the source of truth for provenance; a PROV document would be a projection of them (AGENTS.md). Vocabulary is W3C PROV-DM.

## Tables

| Table | PROV | Holds |
|---|---|---|
| `agent` | Agent | `kind` (member, library, service, api_key), `reference` (the stable id inside the kind: a member's id, a component or service name, an API key's 8-character id), `name` as shown in History, `acted_on_behalf_of_id`, `created_at`. Unique on kind and reference. |
| `activity` | Activity | `kind`, `started_at`, `ended_at`, `outcome` (pending, succeeded, failed, rejected, refused), `through` (web, api, mcp, cli, background), `reason_code` and `reason_details` (from the closed list in `reasons.py`), `invalidated_by_id` (the undo). |
| `entity` | Entity | `kind` (media, copy, part, field_value, release, setting, member), `subject_id` (the thing's own id, as text), `attributes` (JSON: what was recorded as it was then), `created_at`, `generated_by_id`, `invalidated_by_id`. |
| `association` | wasAssociatedWith | activity, agent and `role` (responsible, delegate, service). |
| `usage` | used | activity and entity. |
| `derivation` | wasDerivedFrom | generated entity, used entity, and the activity if known. |
| `attribution` | wasAttributedTo | entity and agent. |
| `journal_entry` | (detail of a move) | one per move activity: source, destination, temporary path, method (rename, hardlink, copy), expected size, content hash (SHA-256 hex), state (intended, done, failed). |

## Decisions

- **Relations with at most one are columns, the rest are tables.** An entity has at most one generation and one invalidation, an agent at most one delegation, an activity at most one undo, so those are columns. Association, usage, derivation and attribution are many-to-many, so they are tables. There is one write path for each fact.
- **Delegation is on the agent.** A key's software agent acts on behalf of one member for its whole life. The database enforces it: an `api_key` agent must name a member, and no other kind may. The model also refuses a delegate that is not a member, and a `reference` that is not an 8-character key id, so the key itself can never be stored there. Removing a member removes nothing: foreign keys restrict, and the agent row keeps the name.
- **The key's responsibility is two associations.** An API call records the member as `responsible` and the key's agent as `delegate`, and `through` is `api`. History reads "by Sam, through key agent-laptop" from those.
- **Background work needs a fifth way.** ADR 0009 lists web, api, mcp and cli. The nightly job and the pollers are made through none of them, so `through` also has `background`, credited to a `library` agent as `responsible`.
- **The closed sets are in code, not in the database.** Kinds, outcomes, roles and methods are checked by the models against `provenance/vocabulary.py`, and the database has no CHECK on them, so adding one is a code change and never a migration. Reason codes are the same (`reasons.py`). The database does enforce what is structural: delegation, time order, no self-reference, details only with a reason, and foreign keys on both engines (SQLite is told to).
- **Entities are generic, linked by id.** An entity row stands for a thing and says what was recorded about it; the thing's own table (media, copy, part) comes with its slice. `subject_id` is text so any id fits. A superseded value is a new entity derived from the old one, never an overwrite.
- **Times are UTC on both engines.** `UTCDateTime` refuses a naive datetime and returns aware UTC, because SQLite would otherwise drop the zone that PostgreSQL keeps.
- **Constraint names follow one convention** (`pk_`, `fk_`, `uq_`, `ck_`, `ix_` plus table and columns), set before the first table, so a later migration can find and drop any of them.
- **Everything is kept forever.** There are no deletes and no cascades. Volume is on the order of a million small rows at household scale (ADR 0003).

## Not decided here

- **Claims, trust scores and chosen values are settled** (ADR 0003's amendment, 2026-12-24): a claim is a field of a kept extracted record, not an entity; `trust_score` is a new `EntityKind` (attributed to its source, derived from the previous run's score) and a chosen value is the existing `field_value` with `supported_by` and `disputed` in its attributes. Neither needs a migration: `entity` is generic. `trust_score` is in `vocabulary.EntityKind` (#178) and the chooser (#179, `src/libraryassembler/truth/chooser.py`) records chosen values with a new activity kind, `value_chosen`, credited to the library (agent `truth discovery`). A chosen value's attributes are `field`, `value`, `chosen` (true), `supported_by` (`provider_record:<id>` and `item:<id>`), `sources`, `disputed`, `confidence`, `runner_up` (value, sources, confidence) and, for a title or author that would rename filed copies, `applied: false` (it waits, and is not the field's current value). The entity is attributed to its supporting sources; the activity used the trust scores it weighed and the value it replaces.
- **Embedded file metadata and a Calibre record are named sources**, agents of kind service, so they can carry trust.

## Recording

Every component writes to the spine through `provenance/recording.py` and nowhere else (#82).

- **Who:** an `Actor` is the responsible agent and, for a program, the API key it went through (`Actor.member`, `Actor.member_through_key`, `Actor.library("scheduler")`); a `service(...)` names a provider, indexer or client that took part. Agents are created on first sight and never changed or deleted.
- **What:** `record(...)` writes an activity that is over as soon as it happens; `start(...)` and `finish(...)` bracket one that takes time. A move starts with its `Journal`, before the file is touched, and `finish` marks the journal done or failed with the outcome. `record_settings_change`, `record_metadata_edit` and `start_move` are the shapes components use most.
- **Why:** a `Cause` is a code from the closed list, the kind of outcome it is for, and its details; it is checked by `reasons.record`.
- **It never commits.** The record joins the transaction of the change it describes, so both are kept or both are rolled back.
- **Secrets are refused, not trusted to the caller.** A secret setting's change is recorded as changed, with no old or new value. Any attribute or detail named like a secret (password, token, api key, credential, authorization), or holding a whole API key, raises `ValueError`.
- **Renaming an agent is not recorded here.** An agent keeps the name it was first recorded under. Members cannot be renamed in v1 (slice 1), so the question does not arise; a removed member's name is taken again only by a new member with a new id.
- **Members are entities too (slice 1).** Adding a member, changing their role and removing them each record a `member` entity (name, role, removed) derived from the member's previous version, so `history.member_history` can answer for a member who is gone. No password or hash is ever recorded.

## History

The reads pages and the API answer from the spine are in `provenance/history.py` (#83). They are service functions, read-only, newest first, paged with the API's cursor helper.

- `media_history`, `copy_history` and `release_history`: what happened to it, when, and by whom ("Sam, through key agent-laptop"). A release's items carry the sentence of the reason it was rejected or blocklisted.
- `field_origin`: where a field's current value came from (a person, a provider, the library, or the file) and the values it was derived from. A value with no generating activity is embedded file metadata, recorded as read (ADR 0003). A reverted value is skipped.
- `activity_log`: everything, for admins, filtered by member, kind of event and date. A member filter includes what their API keys did.
