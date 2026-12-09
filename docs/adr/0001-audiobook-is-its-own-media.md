---
status: accepted
---

# An audiobook is its own media, separate from the book it narrates

A book and its audiobook are two different media, each with its own kind, wanted flag, copies and edition constraints; they are not one media holding an epub and an m4b. The two differ in nearly everything the library acts on: identifiers (ISBN vs ASIN), narrator and runtime, metadata source, canonical layout (ecosystem tools keep separate trees), and whether the household wants them at all.

## Considered Options

- **One media with several copies, "audiobook" being just a format.** Rejected: it forces one wanted flag, one layout and one identifier scheme across things that behave differently, and a household that wants the ebook but not the audiobook has no way to say so.
- **Three tiers (abstract work, then per-kind media, then copies).** Rejected for v1: nothing yet needs the "same work" link; it only matters for following an author or series, which is still fog. It can be added above media later without changing media or copy.

## Consequences

- Wanting both formats of a title means two media, each requested and retrieved separately.
- Comics and magazines are not specified, but fit as further kinds without reshaping the model.
