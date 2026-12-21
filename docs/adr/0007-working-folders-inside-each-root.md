---
status: accepted
---

# The library's working folders live inside each root

Each library root holds one hidden working folder, `.libraryassembler/`, with an empty `.ignore` file in it. Library-owned staging, browser uploads, leftovers and the recycle area for that root's copies all live there. None of them is a household setting.

## Decisions

- **One working folder per root.** Staging, uploads, leftovers and the recycle area are subfolders of `{Root}/.libraryassembler/`. Organizing, recycling and restoring are then always renames on one filesystem, which keeps moves atomic (#24) and lets torrents hardlink (#21).
- **Uploads ask for the kind first**, as requests do, so an upload lands in that kind's root. Identification can still move it to another root, using the copy-verify-remove fallback when the roots are on different filesystems.
- **The drop folder is not a working folder.** It is one optional household setting for both kinds, off by default, and may sit on another filesystem; its files are copied, checked, then removed. Saving it checks that the folder exists and is readable.
- **Reader apps are told to skip it.** The folder name starts with a dot and contains an empty `.ignore`. Jellyfin documents `.ignore` for excluding a directory; Audiobookshelf documents neither, but its scanner source skips both: any path with a dot-named folder, and any folder holding a `.ignore` file (`server/utils/fileUtils.js`, read on Dec 21, 2026 at commit b92e751).
- **Saving a root validates it** (exists, writable, accepts a test hardlink) and creates the working folder; a failed check refuses the save.

## Considered Options

- **A single staging location as a household setting** (the arr convention). Rejected: it must share a filesystem with every root, which breaks as soon as books and audiobooks live on different disks.
- **Staging under the data directory.** Rejected: the data directory is usually local while roots are often on a NAS, so every organize would become a cross-filesystem copy.

## Consequences

- A root path must be writable by the library even before anything is organized into it.
- Backups made by copying a root include in-flight staging and the recycle area; the CLI backup (ADR 0006) does not, since it covers only the data directory.
- Relocating a root carries its working folder with it, so the recycle area stays reversible after a restore.
