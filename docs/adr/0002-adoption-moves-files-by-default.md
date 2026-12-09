---
status: accepted
---

# Adopting an existing library moves its files by default

Adoption (bringing an existing Calibre library or folders of media into the library) is a fourth source, and its default placement is **move**, not copy or hardlink. The household is migrating, not mirroring: the originals are consumed. Because every move is journaled, an adoption can be undone, which is what makes a destructive default acceptable.

## Decisions

- Calibre's `metadata.db` is read-only evidence, from a snapshot, and is never moved or modified. Calibre's own `metadata.opf` is read as evidence; the library writes its own `metadata.opf` from the identified media. Undoing an adoption restores a library Calibre can open again.
- Non-part files in a book folder become leftovers (kept for the retention period, never placed). Emptied source folders are left for the household to remove.
- The adoption preview opens with a plain statement of what will be moved out of where and that the source will stop working in its old tool, and needs an explicit acknowledgement before it runs. Copy remains available through the usual per-source placement override.
- A Calibre book is trusted as curated: it creates its media without review, and joins an existing media only on a shared identifier or an exact kind, title and authors match. A plain folder has no curated record and goes through normal identification, with review when unsure.
- One Calibre book becomes one copy per format on one book media; an audio format becomes its own audiobook media.

## Considered Options

- **Copy by default (the arr convention for imports).** Rejected: doubles disk use at 100k files on a NAS, and the household is leaving the old tool, so keeping the original tree has no value.
- **Hardlink by default.** Rejected: ties the library's bytes to a tree another tool may rewrite in place, and buys nothing when the source is being abandoned.

## Consequences

- A re-run of an adoption naturally sees only what is left in the source, so it needs no sync mechanism and no tracking of Calibre ids beyond recognising a book already seen.
- The destructive path leans on the journal, so adoption cannot ship before journaled, reversible moves do.
- Tags, ratings, read status and custom columns (other than a household-named narrator column) are not carried across.
