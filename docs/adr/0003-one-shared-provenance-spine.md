---
status: accepted
---

# One shared provenance spine

Provenance is not only for metadata. The library records every consequential event (a metadata fetch or edit, a release seen, rejected or blocklisted, a grab, an item's state transition, a move, an undo) as an **activity** in one shared record, modelled on a subset of W3C PROV-DM. Each activity has an agent, a time and an outcome, and is linked to the entities it used and generated. Per-kind detail tables hang off the activity: the journal is the detail of a move, the grab record the detail of a grab.

## Decisions

- **Entities** are: a metadata value (one field of one media, versioned, superseded values kept; a chosen value carries what supported it, see the amendment below), a trust score (a source's reliability for one field, one per source and field per nightly run, each derived from the previous run's), a release (a snapshot of an indexer's candidate when it was seen), a part (identified by content hash), a copy, and a media. Item state transitions are activities on a copy. A provider's **claim** about a field is not an entity: it is a field of a kept record (see Retention).
- **Agents** are: a household member; the library itself, named by component (scheduler, ingestion worker, importer); an external service, named (a metadata provider, an indexer, a download client). Embedded file metadata and a Calibre record are each a named source, an agent of kind service ("Embedded file metadata", "Calibre record"), so each can carry its own trust score (amended, see below); the value read from a file is recorded as read, with no activity of a tool or publisher behind it. A removed member stays in history as a name. An API client (an API key, or the MCP server acting through one) is a software agent named by the key's label that acted on behalf of the member whose key it is (PROV actedOnBehalfOf): the member stays responsible, the key's id is stored and never the key, and each activity records how it was made (web, api, mcp or cli). Decided in [0009](0009-api-mcp-and-agent-integration.md).
- **Retention**: everything is kept forever in v1, with no pruning setting. Raw provider response bodies are never kept: only the *extracted* record of an answer is, and every extracted record is kept forever, superseded ones included, because the nightly trust job reads them all and "where did this come from" must still be answerable (amended, see below). A recycled copy's journal entries outlive the copy's retention period as the record that it existed and was removed.
- **Household questions answered in v1**: where a value came from, why a release was rejected or blocklisted, where a copy came from, what happened to a media or copy, who changed something, and undo. Shown as a per-field source and a History panel on each media and copy. A free-form query and a PROV export are not v1, and the model does not preclude them.
- **Undo** covers moves at three levels (one move, a copy's organization, a whole batch) and metadata edits (revert a field to its previous value). An undo is a new journaled activity that invalidates the earlier one. It refuses, with the reason, when the part's hash no longer matches or the destination is occupied, and never guesses.
- The journal keeps its crash-recovery guarantees (written before the move, atomic with the filesystem step) in its detail table; sharing the spine does not weaken them.

## Considered Options

- **Separate records sharing only the vocabulary** (metadata provenance, grabs, item transitions and the journal each in their own tables). Rejected: the household's questions cross kinds ("why is this copy here?" runs grab, arrival, identification, move, metadata), so application code would have to join four shapes by hand, and the vocabulary would drift.
- **Shared history derived from separate operational records.** Rejected: a derived view is a second model to keep in step with the first, and it cannot answer what the operational tables never kept.

## Consequences

- The spine's schema is harder to change later than a per-feature table, so its shape is decided before the first migration.
- Volume is on the order of a million small rows at household scale (about 100k files); no pruning is needed in v1.
- ADR 0002's adoption undo and the recycle area both rest on this record, so the spine ships with, not after, journaled moves.

## Amendment (2026-12-24): claims, trust scores and chosen values

Settled with ADR [0008](0008-truth-discovery-for-conflicting-metadata.md) so the two agree before any claim is stored (decided by the household in a grilling round; #69, slice 4).

- **A claim is not an entity.** It is a field of a kept extracted record: for a provider, a row of the `provider_record` cache (every answer is kept, newest used, none deleted); for a file, the item's `evidence`. Making each claim an entity would be millions of rows for data the cache already holds. The spine records the *fetch* (a `metadata_fetch` activity naming the service) and the *choice*.
- **Extracted records are kept forever; raw bodies never are.** (Replaces "dropped on refresh".) The extracted records are small JSON and are what ADR 0008's nightly job reads.
- **Trust scores are entities** (`trust_score`), attributed to their source: one per source and field per nightly run (about forty rows a night), each derived from the previous run's score, so History can show a source's trust change.
- **A chosen value points at its support by id.** The chosen value is a `field_value` entity whose attributes name the records that supported it (`supported_by`: provider record ids and item ids) and the competing values; the run's activity `used` the trust scores it weighed. "Where did this come from" reads the ids back from the kept records. It does not rely on a derivation link to a claim, because there is none, and it stays right after trust scores move.
- **"Disputed" is stored on the chosen value** (`disputed: true`, with the runner-up and its sources), written when the value is chosen, at a lookup or a nightly run. The media page reads it; it is not recomputed on a view.
- **Embedded file metadata and Calibre records are named sources**, agents of kind service, so trust, which is per source and per field, has something to attach to.
