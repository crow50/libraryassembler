---
status: accepted
---

# Adopting an existing library moves its files by default

Adoption (bringing an existing Calibre library or folders of media into the library) is a fourth source, and its default placement is **move**, not copy or hardlink. The household is migrating, not mirroring: the originals are consumed. Because every move is journaled, an adoption can be undone, which is what makes a destructive default acceptable.

## Decisions

- Calibre's `metadata.db` is read-only evidence, from a snapshot, and is never moved or modified. Calibre's own `metadata.opf` is read as evidence; the library writes its own `metadata.opf` from the identified media. Undoing an adoption restores a library Calibre can open again.
- Non-part files in a book folder become leftovers (kept for the retention period, never placed). Emptied source folders are left for the household to remove.
- The adoption preview opens with a plain statement of what will be moved out of where and that the source will stop working in its old tool, and needs an explicit acknowledgement before it runs. Copy remains available through the usual per-source placement override.
- **A second copy in the same format is kept alongside the first, in a sibling folder.** One copy per folder holds here too (#21). When the join rule below gives one media two copies in the same format, the first (the lowest Calibre book id) keeps the plain folder name and each later one's folder name carries its Calibre book id, for example `Title (id 2262)`, after the narrator, year and format disambiguation of #21 has had its turn and not separated them. The id never changes, so the name is the same on a re-run or after an undo. Nothing is replaced: a replacement happens only on explicit household intent. The preview shows these as a warning, defaults to keeping both, and offers "leave out the later ones". This is the bulk answer to the review that #23 proposes for an arrival matching a media that already holds a copy. The prototype library (#60) had 46 such books in 3,000, about 1.5%.
- **Byte-identical copies are not detected in the preview.** That needs a full read of every file (about 280 GB for 3,000 books), which a preview cannot afford, least of all on a NAS. The preview says "may be identical" where format and size match within one media. The run's normal hashing (#24) decides, and an identical copy is moved to leftovers and not placed as a copy, so the source ends up empty. It is kept for the retention period like any leftover and is undoable; when retention ends it is deleted, which loses nothing because it is byte-identical to a copy the library holds. This replaces #27's "exact duplicate (skipped)" bucket for adoption, and #24's "left where it is" for the one case where the source is being consumed.
- **A preview row is a media, not a file.** It shows the from-folder, the to-folder, the counts of files moved, leftovers kept and files written, and a warning badge, and opens to its files. Warnings, groups and leaving out all act on a media. The statement and the totals still count files, because files are what move. A paged every-file view is the audit screen. Leftovers and the `metadata.opf` files the library writes sit behind a toggle.
- **A group click undoes only itself.** Re-including a group does not bring back what was left out inside it: the row says how many are left out inside ("included, 3 authors left out inside"), and a separate "include everything in it" resets them. "Only this" leaves out every other group and author, says how many before it does, and keeps the exclusions inside the group you chose.
- A Calibre book is trusted as curated: it creates its media without review, and joins an existing media only on a shared identifier or an exact kind, title and authors match. A plain folder has no curated record and goes through normal identification, with review when unsure.
- One Calibre book becomes one copy per format on one book media; an audio format becomes its own audiobook media.
- **A Calibre book with several formats puts one copy in the base folder.** One copy per folder (#21) means its copies cannot all take the plain name. The copy highest on the household's ordered format list for its kind takes the base folder, and the others take the format as the disambiguator of #21, for example `Title (azw3)`. Ties go to the lowest Calibre book id. The choice is made when the adoption runs and is not revisited, so changing the format list later renames nothing.

## Considered Options

- **Copy by default (the arr convention for imports).** Rejected: doubles disk use at 100k files on a NAS, and the household is leaving the old tool, so keeping the original tree has no value.
- **Hardlink by default.** Rejected: ties the library's bytes to a tree another tool may rewrite in place, and buys nothing when the source is being abandoned.

## Consequences

- A re-run of an adoption naturally sees only what is left in the source, so it needs no sync mechanism and no tracking of Calibre ids beyond recognising a book already seen.
- The destructive path leans on the journal, so adoption cannot ship before journaled, reversible moves do.
- Tags, ratings, read status and custom columns (other than a household-named narrator column) are not carried across.
