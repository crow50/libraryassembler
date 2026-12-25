---
status: accepted
---

# Truth discovery chooses metadata values when sources disagree

When metadata sources disagree on a field, the library chooses the value by **truth discovery**: it learns how reliable each source is for each field and weighs the claims by that, using TruthFinder (Yin, Han and Yu, KDD 2007). This replaces the fixed field-level precedence decided in #26 (Hardcover over Audnexus over Open Library). The rest of #26 stands: the provider interface, the fallback chain per need, covers, attribution, manual edits as revisions and the Hardcover token. Decided in #61.

## Decisions

- **Fields.** Truth discovery chooses the single-valued facts: title, authors, series and position, narrator, duration, publisher, publication date and language. Identifiers stay a union. Covers keep #26's rule (embedded cover first). A description comes from the most trusted source that has one, since it is not a fact to vote on.
- **Algorithm.** TruthFinder: source trustworthiness and value confidence are computed together, iteratively. Similar values support each other, with a comparison per field: titles and names normalized, dates compared by year, durations equal within a minute.
- **Sources.** Each metadata provider (Hardcover, Open Library, Audnexus), embedded file metadata, and a Calibre record during adoption. A member's manual edit is not a vote: it always wins and a refresh never overwrites it (#26).
- **Trust is per source and per field**, so a source can be trusted more for narrators than for titles.
- **Seeding and recomputing.** A new library starts with trust seeded in #26's order, so it behaves like the fixed precedence until there is evidence. Trust is recomputed across the whole library by a nightly scheduled job; a single lookup uses the current scores.
- **A changed winner** is applied as an activity credited to the library and shown in History. Manual edits are never touched. A change to author, title or series would rename or move files, so it waits in the normal bulk preview, batched, as a naming change does.
- **Close contests.** When the winner's confidence is close to the runner-up's, the field is marked **disputed** on the media page, with the alternatives and their sources. Picking one is a manual edit. A disputed field does not send the copy to review.
- **Provenance (ADR 0003).** Each nightly run is a PROV activity that used the source claims and generated trust scores and chosen values; each chosen value names the claims that supported it. "Where did this come from" can then say why a value won. How this is stored is settled in the amendment to [ADR 0003](0003-one-shared-provenance-spine.md): a claim is a field of a kept extracted record, not an entity; trust scores are entities; a chosen value lists the ids of its supporting records and carries its own `disputed` mark.
- **Identification is unchanged.** #20's signal order decides which media a copy is; truth discovery only chooses field values once a media is identified.

## Considered Options

- **Keep the fixed field-level precedence (#26).** Rejected: it ignores agreement between sources and never learns that a source is wrong for a field. The household's standard for data from more than one source is truth discovery.
- **The `truthdiscovery` Python package.** GPL-3, compatible with this repository, and it implements TruthFinder among others. Rejected: its last release was March 2023 and it pins exact old versions of Flask, matplotlib, pycairo, scipy and others, so it cannot be installed beside the app. A small module of our own (about 100 lines) is tested against the paper's worked example instead.
- **Simple majority voting.** Rejected: with two or three sources it ties often and cannot tell a reliable source from an unreliable one.

## Consequences

- The scheduler gains a nightly trust job; it reads every stored provider record, so superseded records being kept (#26) matters. They are: ADR 0003's amendment keeps every extracted record forever and never a raw body.
- The thresholds (iterations, the "close contest" margin, per-field similarity) are spec values and need tuning against a real library.
- A fresh library with few books learns little; the seeded order carries it until there is evidence. Concretely (#180): TruthFinder's learned scores are put back at the level of the seeds, so only the differences between sources are learned, and each score is then blended with its seed as if the seed were `PRIOR_WEIGHT` (10, PROPOSED) extra claims. With 30 books of evidence a provider that disagrees with the files and the other provider has fallen below one that agrees, whatever order they were seeded in; with two books nothing has moved.
- The media page and the "where did this come from" view (#48) show disputed fields and why a value won.
- A winner that would rename filed copies is recorded as not applied, and the media keeps its value, until the bulk preview exists to apply it (slice 11). A member's edit, and a value a member took back with Undo, are never chosen over.
- A series and its place is one fact (#188). The chooser links a media that has no series to the winner by the linking rule (#140) and never replaces a series a member chose: a different winner is recorded as waiting. Two series are never merged.
- Disputed is stored when a value is chosen, so retuning the close-contest margin takes effect at the next lookup or nightly run, not at once.
