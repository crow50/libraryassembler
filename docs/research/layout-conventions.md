# Layout conventions of ebook and audiobook servers

Research for issue #18 (part of #15). This note captures facts only. It does not recommend a canonical layout; that is for a later decision ticket.

Vocabulary: a **media** is one book (ebook, audiobook, or both). A **media file** is one file belonging to it (an audio track, an epub, a cover, a sidecar). **Organization** is the placement and naming of media files on disk. `CONTEXT.md` was not present in the worktree this was written from, so these terms follow the ticket wording.

Retrieved 2026-12-02. Sources are the official documentation source files and, where the docs are silent, the project source code. The rendered doc sites (audiobookshelf.org, manual.calibre-ebook.com, wiki.servarr.com, jellyfin.org, wiki.kavitareader.com) were not reachable from the research environment, so the Markdown/RST/MDX sources in each project's GitHub repository were read instead. Every claim below carries a URL. Items marked **(not confirmed)** were looked for and not found in the sources read.

## Summary table

| Tool | Media types | Unit on disk | Folder pattern | Series in path? | Sidecar / metadata files read |
|---|---|---|---|---|---|
| Audiobookshelf | audiobooks, ebooks | one folder per media (single files may sit in library root) | `Author/Series/Book` or `Author/Book` (optional) | optional, from folder | `metadata.json`, `*.opf`, `*.nfo`, `desc.txt`, `reader.txt`, embedded tags, cover |
| Calibre | ebooks | one folder per media, managed by Calibre | `Author/Title (id)/` | no | `metadata.db` (authoritative), `metadata.opf`, `cover.jpg` |
| Calibre-Web | ebooks (audio upload possible) | Calibre library | `Author/Title (id)/` | no | Calibre's `metadata.db` |
| Kavita | ebooks, comics, manga | one folder per series | `Series/` (optionally `Publisher/Series/`) | folder = series | epub/PDF internal metadata, `ComicInfo.xml`, cover images; no audiobooks |
| Jellyfin | audiobooks, ebooks, comics | one folder per media | `Books/{Audiobooks,Books,Comics}/[Author/]Book/` | not documented | embedded metadata, `content.opf` / `metadata.opf`, `ComicInfo.xml`, cover images |
| Readarr (retired) | ebooks or audiobooks (one per instance) | author folder, then book folder | `{Author Name}/{Book Title}/{Author Name} - {Book Title}{ (PartNumber)}` | no (tokens exist, not in default) | optional extra files (`.cue` recommended) |

## Audiobookshelf

### Folder layout

- Each media needs its own folder, except single-file media, which can sit directly in the library root. If the folder structure should supply metadata, use `{Author}/{Series}/{Book}` or `{Author}/{Book}`. [ABS docs: book directory structure](https://github.com/audiobookshelf/audiobookshelf-docs/blob/master/docs/documentation/libraries/book-library/1.book-directory-structure.md)
- Examples given in the docs (library root implied):
  - `Ender's Game.m4b` and `Human Action.m4b` (single files in root)
  - `Steven Levy/Hackers - Heroes of the Computer Revolution {Mike Chamberlain}/Audio File.m4a`
  - `1945 - Animal Farm/Audiobook.mp3`
  - `Terry Goodkind/Sword of Truth/Vol 1 - 1994 - Wizards First Rule {Sam Tsoutsouvas}/Audio Track 1.mp3`, `Audio Track 2.mp3`, `Cover.jpg`
  - `Terry Goodkind/Sword of Truth/Vol 2 - 1995 - Stone of Tears/Audiobook.m4b`
  - The docs flag `Terry Goodkind/Sword of Truth Vol 2.mp3` (a loose file at the author level) as a problem: a stray audio file at the wrong level can merge unrelated books into one item. Fixing it means removing the item and rescanning, which resets progress.
- Grouping logic in the scanner: a media file directly in the root is its own item keyed by file name; otherwise a media file belongs to the group keyed by its first directory under the root, and non-media files (images, text, metadata) attach to a group when a parent directory matches. Podcast libraries drop root files. [scandir.js](https://github.com/advplyr/audiobookshelf/blob/master/server/utils/scandir.js)

### Naming (parsed from folder names)

Per the docs page above and the parsing regexes in [scandir.js](https://github.com/advplyr/audiobookshelf/blob/master/server/utils/scandir.js):

- **Author folder**: `First Last` or `Last, First`. Multiple authors separated by commas, semicolons, ampersands, or "and". Names are not punctuation-normalized, so `J.R.R. Tolkien` and `J. R. R. Tolkien` are different authors.
- **Series sequence** (leading part of the book folder): `1 - Title`, `1. Title`, or `[Text] - Vol. #`. Labels `Vol`, `Vol.`, `Volume`, `Book` (case-insensitive); decimals allowed. Source regex: `/^(?<volumeLabel>vol\.? |volume |book )?(?<sequence>\d{0,3}(?:\.\d{1,2})?)(?<trailingDot>\.?)(?: (?<suffix>.*))?$/i`; a bare leading number with no label or trailing dot is skipped so `101 Dalmations` is not read as sequence 101.
- **Published year**: four digits at the start, or after the sequence, with spaced dashes: `1994 - Title`, `Vol 1 - 1994 - Title`. Source regex: `/^ *\(?([0-9]{4})\)? * - *(.+)/`.
- **Narrator**: curly braces at the end: `Title {Sam Tsoutsouvas}`. Source regex: `/^(?<title>.*) \{(?<narrators>.*)\}$/`.
- **Subtitle**: `Title - Subtitle`, only when subtitle parsing is enabled in settings.
- **ASIN** (Audible identifier, not Amazon's): `[B002V0QK4C]`, space-delimited. Source regex: `/(?: |^)\[([A-Z0-9]{10})](?= |$)/`.
- Folder names are the lowest-priority metadata source (see sidecars below).

### Multi-file audiobooks

- Each audio file is a track. Track order is taken from the file name or ID3 track number, whichever the scanner judges more accurate. Multi-disc media sort by disc, then track. Tracks can be reordered, enabled, or disabled with "Manage Tracks". [ABS docs: book directory structure](https://github.com/audiobookshelf/audiobookshelf-docs/blob/master/docs/documentation/libraries/book-library/1.book-directory-structure.md)
- Disc subfolders are named `Disc`, `CD`, or `Disk` plus a number (docs examples: `Disc 1`, `CD 2`, `Disk 3`, `Disc 004`, `Disc1`). The scanner keeps a disc subfolder's files in the parent item. Source regex: `/^(cd|dis[ck])\s*\d{1,3}$/i`. [scandir.js](https://github.com/advplyr/audiobookshelf/blob/master/server/utils/scandir.js)
- Supported audio extensions: m4b, mp3, m4a, flac, opus, ogg, oga, mp4, aac, wma, aiff, aif, wav, webm, webma, mka, awb, caf, mpg, mpeg. [globals.js](https://github.com/advplyr/audiobookshelf/blob/master/server/utils/globals.js)
- Chapters come from embedded tags (and from `metadata.json` `chapters`); the docs do not describe filename-based or `.cue` chapter sources. The scanner source has no cue pattern. **(`.cue` not supported as far as the sources read show.)**

### Series handling

- Series can come from the folder (`Author/Series/Book`), the sequence prefix, embedded tags, `metadata.json`, or OPF. A book can belong to more than one series. Books sort by sequence number; books without one sort alphabetically after those with one; decimals (2.5) place novellas between entries; non-numeric sequences have no defined order. Series with no books are removed automatically. [ABS docs: series management](https://github.com/audiobookshelf/audiobookshelf-docs/blob/master/docs/documentation/libraries/book-library/3.series-management.md)

### Sidecar and metadata files

- Default per-library precedence, highest to lowest: Audiobookshelf metadata file (`metadata.json`), OPF file, `desc.txt` / `reader.txt`, NFO file, embedded file metadata, folder structure. Higher sources overwrite lower ones. The docs advise keeping the metadata file at highest priority, otherwise edits made in the app can be lost on the next scan. [ABS docs: book metadata](https://github.com/audiobookshelf/audiobookshelf-docs/blob/master/docs/documentation/libraries/book-library/2.book-metadata.md)
- Detection in the scanner: `metadata.json`, `metadata.abs`, `desc.txt`, `reader.txt` by exact file name; `.opf` and `.nfo` by extension (first match wins). [LibraryItemScanData.js](https://github.com/advplyr/audiobookshelf/blob/master/server/scanner/LibraryItemScanData.js)
- `metadata.json` keys read for books: `title`, `subtitle`, `authors[]`, `narrators[]`, `series[]` (each entry a string parsed as series name plus sequence), `genres[]`, `tags[]`, `publishedYear`, `publishedDate`, `publisher`, `description`, `isbn`, `asin`, `language`, `explicit`, `abridged`, and `chapters[]` of `{start, end, title}`. A legacy nested `metadata` object is flattened. [abmetadataGenerator.js](https://github.com/advplyr/audiobookshelf/blob/master/server/utils/generators/abmetadataGenerator.js)
- By default `metadata.json` files are written under the server's `/metadata/items` directory, not in the media folder. The `storeMetadataWithItem` and `storeCoverWithItem` server settings (both default `false`) store them in the item folder instead. [ABS docs: book metadata](https://github.com/audiobookshelf/audiobookshelf-docs/blob/master/docs/documentation/libraries/book-library/2.book-metadata.md), [ServerSettings.js](https://github.com/advplyr/audiobookshelf/blob/master/server/objects/settings/ServerSettings.js)
- Cover: prefers an image whose file name is `cover.*`; otherwise the first image in the folder; otherwise a cover embedded in the audio or ebook. [BookScanner.js](https://github.com/advplyr/audiobookshelf/blob/master/server/scanner/BookScanner.js)
- Recognized extensions: images png, jpg, jpeg, webp; text txt, nfo; metadata opf, abs, xml, json. [globals.js](https://github.com/advplyr/audiobookshelf/blob/master/server/utils/globals.js)
- Online matching is a manual action, not part of scanning. Metadata can be embedded into audio files from the database (ebooks and comics cannot be edited or embedded). [ABS docs: book metadata](https://github.com/audiobookshelf/audiobookshelf-docs/blob/master/docs/documentation/libraries/book-library/2.book-metadata.md)

### Ebooks inside Audiobookshelf

- Supported: epub, pdf, cbr, cbz, azw3, mobi. Audio and ebook files can share a folder and form one item. An item has at most one primary ebook (the only one with stored reading progress); epub wins if several are found; an "audiobooks only" library setting makes all ebooks supplementary. The docs suggest Calibre-Web, Kavita, or Komga for fuller ebook or comic features. [ABS docs: ebooks](https://github.com/audiobookshelf/audiobookshelf-docs/blob/master/docs/documentation/libraries/book-library/4.ebooks.md)

## Calibre

### Folder layout

- Calibre owns its library folder. Books are copied in and sorted into subfolders by author and title; a SQLite `metadata.db` sits at the top level. The FAQ warns not to add files or folders manually because they may be deleted, and says Calibre moves files when title or author change. [Calibre FAQ source](https://github.com/kovidgoyal/calibre/blob/master/manual/faq.rst)
- The number in the title folder is the book's database id, which lets several records share a title and author and helps Calibre rebuild a corrupt database. Calibre does not support user-defined folder structure in the library; "Save to disk" exports to a template-driven structure instead. [Calibre FAQ source](https://github.com/kovidgoyal/calibre/blob/master/manual/faq.rst)
- Path construction in code: `{author}/{title} ({id})`, where `BOOK_ID_PATH_TEMPLATE = " ({})"`. Author and title are ASCII-folded and truncated so the whole path stays within `PATH_LIMIT` (40 on Windows, 100 elsewhere, reduced by half the id tag length); empty title becomes `Unknown`; trailing spaces and dots are stripped from the author; Windows reserved names get a `w` appended. [backend.py](https://github.com/kovidgoyal/calibre/blob/master/src/calibre/db/backend.py), [constants.py](https://github.com/kovidgoyal/calibre/blob/master/src/calibre/db/constants.py)
- File naming: `Title - Author.ext`, with no id; space is reserved for an extension up to 14 characters (for `ORIGINAL_EPUB`). One folder holds all formats of one book. [backend.py](https://github.com/kovidgoyal/calibre/blob/master/src/calibre/db/backend.py)
- Adding books from disk: "Add books from folders and sub-folders" scans recursively and "assumes that each folder contains a single book", with all files in the folder treated as formats of that one book. [Calibre GUI manual source](https://github.com/kovidgoyal/calibre/blob/master/manual/gui.rst)
- Save-to-disk and send-to-device use a user template. The documented send-to-device default is `{author_sort}/{title}/{title} - {authors}`; no save-to-disk default is stated on the pages read. [Template language source](https://github.com/kovidgoyal/calibre/blob/master/manual/template_lang.rst)

### Series

- Not part of the on-disk path. Series is a metadata field (`series`, `series_index`), exposed to templates as `{series}` and `{series_index}` with Python format specs (`{series_index:0>3s}`, `{series_index:0>5.2f}`) and conditional text such as `{series}{series_index:| - | - }{title}`. [Template language source](https://github.com/kovidgoyal/calibre/blob/master/manual/template_lang.rst)
- In OPF, the OPF2 writer emits `<meta name="calibre:series" ...>` and `<meta name="calibre:series_index" ...>`; the EPUB 3 writer uses `belongs-to-collection` with refinements `collection-type=series` and `group-position`, and reads the `calibre:` metas as a fallback. [opf2.py](https://github.com/kovidgoyal/calibre/blob/master/src/calibre/ebooks/metadata/opf2.py), [opf3.py](https://github.com/kovidgoyal/calibre/blob/master/src/calibre/ebooks/metadata/opf3.py)

### Sidecar files

- Constants: `COVER_FILE_NAME = "cover.jpg"`, `METADATA_FILE_NAME = "metadata.opf"`, plus a `data/` subfolder pattern (`data/**/*`) for extra files, `.caltrash`, and `.calnotes`. [constants.py](https://github.com/kovidgoyal/calibre/blob/master/src/calibre/db/constants.py)
- The GUI manual says Calibre backs up each book's metadata as an OPF file in the book's folder, usable to rebuild `metadata.db`. `metadata.db` is the authoritative store. [Calibre GUI manual source](https://github.com/kovidgoyal/calibre/blob/master/manual/gui.rst)
- OPF contents written by Calibre include `calibre:timestamp`, `calibre:title_sort`, `calibre:link_maps`, and `dc:identifier` elements with an uppercased `opf:scheme` (e.g. ISBN). [opf2.py](https://github.com/kovidgoyal/calibre/blob/master/src/calibre/ebooks/metadata/opf2.py)
- Calibre is ebook-centric. Audiobook handling in the Calibre manual or code was **not examined** and is **not confirmed**.

## Calibre-Web

- Calibre-Web reads a Calibre library: setup points it at the folder containing `metadata.db`. Features include upload of "various formats, including audio formats". [Calibre-Web README](https://github.com/janeczku/calibre-web/blob/master/README.md)
- Layout stays Calibre-compatible: the book directory is `Author/Title (id)` (`get_valid_filename(title, chars=96) + " (" + str(book_id) + ")"`) and files are `Title - Author.ext` (title truncated to 42 chars). Illegal characters: `/` and `:` become `_`, `|` becomes `,`. [helper.py](https://github.com/janeczku/calibre-web/blob/master/cps/helper.py)
- On upload the code writes `cover.jpg` into the book folder and records metadata in `metadata.db`; the upload code read does not write `metadata.opf`. [editbooks.py](https://github.com/janeczku/calibre-web/blob/master/cps/editbooks.py)
- Series and audio-specific layout: **not confirmed**. The Calibre-Web wiki pages were not retrievable.

## Kavita

- Kavita targets manga, comics, and books (ebooks), not audiobooks. [Kavita org page](https://github.com/Kareadita)
- Layout rules: every series in its own folder; no files directly in the library root; a series must not be split across parallel folders; two sibling folders with the same series name are not allowed. Optional publisher nesting is supported. Documented tree: `Library Root/Series Name A/Series Name A - v01.cbz`, `.../Specials/Artbook 1.cbz`, and `Publisher A/Series Name A/...`. [Kavita wiki: scanner](https://github.com/Kareadita/Wiki-Nextra/blob/main/content/guides/scanner.mdx)
- Kavita does not mirror the folder structure; it groups by file name, internal metadata, and some folder names. Several series in one folder is "not supported but does work" with caveats. [Kavita wiki: scanner](https://github.com/Kareadita/Wiki-Nextra/blob/main/content/guides/scanner.mdx)
- Cover images named `cover`, `!cover`, or `folder` are covers; files containing `backcover` are not. [Kavita wiki: scanner](https://github.com/Kareadita/Wiki-Nextra/blob/main/content/guides/scanner.mdx)
- Archive-style naming (cb* files): parenthesized text is stripped from the series name (`Series Name (2019)` becomes `Series Name`; use braces `{2019}` to keep it); volume markers `v1`, `vol 1`, `vol. 1`, `volume 01`, `Vol 7.5`, ranges `Vol. 1-5`; chapter markers `c1`, `ch1`, `chapter 1`, decimals and ranges; specials via `SP01` or no volume/chapter parsed. [Kavita wiki: manage files](https://github.com/Kareadita/Wiki-Nextra/blob/main/content/guides/scanner/managefiles.mdx)
- EPUB: parsed mainly from OPF metadata; "metadata overrides everything"; pass 1 uses series, then title, then the filename parser; pass 2 fills gaps from the file name. If volume and series both parse, the book appears as "Volume X". Ebooks do not fall back to folder structure. The page recommends editing Series, Volume, and Title in Calibre; the page is marked under development. [Kavita wiki: epub](https://github.com/Kareadita/Wiki-Nextra/blob/main/content/guides/scanner/epub.mdx)
- PDF: internal metadata first (following the Calibre metadata spec), filename as fallback. [Kavita wiki: pdf](https://github.com/Kareadita/Wiki-Nextra/blob/main/content/guides/scanner/pdf.mdx)
- `ComicInfo.xml` inside archives overrides filename-parsed information. [Kavita wiki: scanner](https://github.com/Kareadita/Wiki-Nextra/blob/main/content/guides/scanner.mdx)

## Jellyfin

- Documented book layout: a top-level `Books` folder with type subfolders; each book in its own folder; author grouping optional. [Jellyfin docs: books](https://github.com/jellyfin/jellyfin.org/blob/master/docs/general/server/media/books.md)

```
Books
├── Audiobooks
│   ├── Author
│   │   └── Book A
│   │       └── Book A.flac
│   └── Book B
│       ├── Book B.aac
│       ├── content.opf
│       └── cover.jpg
├── Books
│   └── Author
│       ├── Book C
│       │   ├── Book C.epub
│       │   ├── cover.png
│       │   └── metadata.opf
│       └── Book D
│           └── Book D.pdf
└── Comics
    ├── Series Name (1944)
    │   └── Series Name #002 (1944).cbz
    └── Comic (2008)
        ├── ComicInfo.xml
        └── Comic #001 (2008).cbr
```

- Formats: audiobooks "most common audio extensions"; books and comics azw, azw3, cb7, cbr, cbt, cbz, epub, mobi, pdf, zip, rar, 7z. Read-along audiobooks are not supported. [Jellyfin docs: books](https://github.com/jellyfin/jellyfin.org/blob/master/docs/general/server/media/books.md)
- Metadata: embedded audio tags and epub metadata are read; `content.opf` or `metadata.opf` supply external metadata for non-epub formats; `ComicInfo.xml` (ComicRack and ComicBookInfo); year and issue number can go in comic file names. [Jellyfin docs: books](https://github.com/jellyfin/jellyfin.org/blob/master/docs/general/server/media/books.md)
- Image names: primary `folder`, `poster`, `cover`; banner `banner`; logo `logo`; thumb `thumb`, `landscape`. [Jellyfin docs: books](https://github.com/jellyfin/jellyfin.org/blob/master/docs/general/server/media/books.md)
- The books page has no information on book series or multi-file audiobooks. The music page (shown for context on multi-disc handling) says each album sits in one folder, optional `Disc 1`/`Disc 2` subfolders, file names matter little, and embedded tags override folder and file names. [Jellyfin docs: music](https://github.com/jellyfin/jellyfin.org/blob/master/docs/general/server/media/music.md)
- Whether book and audiobook support is core or plugin-provided was **not confirmed** from the page read.

## Readarr (project retired)

- Status: the Servarr wiki says Readarr "has been retired", citing unusable metadata and a stalled move to Open Library, and expects it to "wither away". [Servarr wiki: Readarr FAQ](https://github.com/Servarr/Wiki/blob/master/readarr/faq.md), [Readarr settings](https://github.com/Servarr/Wiki/blob/master/readarr/settings.md)
- One instance handles either ebooks or audiobooks, not both; wanting both means two instances. [Servarr wiki: Readarr FAQ](https://github.com/Servarr/Wiki/blob/master/readarr/faq.md)
- Code defaults (`NamingConfig.Default`): `StandardBookFormat = "{Book Title}" + <dir separator> + "{Author Name} - {Book Title}{ (PartNumber)}"`, `AuthorFolderFormat = "{Author Name}"`, `RenameBooks = false`, `ReplaceIllegalCharacters = true`, `ColonReplacementFormat = Smart`. Resulting layout: `{Author Name}/{Book Title}/{Author Name} - {Book Title}{ (PartNumber)}.ext`. [NamingConfig.cs](https://github.com/Readarr/Readarr/blob/develop/src/NzbDrone.Core/Organizer/NamingConfig.cs) The wiki shows `{Book Title}\{Author Name} - {Book Title}` (example `Cujo/Stephen King - Cujo.m4b`) and `{Author Name}` as common schemes without naming them as defaults. [Readarr settings](https://github.com/Servarr/Wiki/blob/master/readarr/settings.md)
- Naming tokens: author (`{Author Name}`, `{Author SortName}`, `{Author CleanName}`, ...), book (`{Book Title}`, `{Book TitleNoSub}`, `{Book Subtitle}`, `{Book Series}`, `{Book SeriesPosition}`, `{Book SeriesTitle}`, ...), multi-part (`{PartNumber:0}`, `{PartNumber:00}`, `{PartCount}`, `{PartCount:00}`), dates (`{Release Year}`, `{Edition Year}`), media info (`{MediaInfo AudioCodec}`, ...), `{Original Title}`, `{Original Filename}`. [Readarr settings](https://github.com/Servarr/Wiki/blob/master/readarr/settings.md)
- Renaming is optional (`Rename Books` default off). When off, existing or release names are used and the book is imported into the author folder. This does not apply when Calibre is used. [Readarr settings](https://github.com/Servarr/Wiki/blob/master/readarr/settings.md)
- Multi-file audiobooks: handled only through part-number tokens; the default format appends ` (PartNumber)`. Sidecars: "Import Extra Files" takes a comma-separated extension list and the wiki recommends adding `.cue` for audiobooks because it holds chapter information. [Readarr settings](https://github.com/Servarr/Wiki/blob/master/readarr/settings.md)
- Series: tokens exist, but the default format does not put series in the path.

## Comparison

### Where the tools agree

- **One folder per media.** Audiobookshelf, Calibre (and Calibre-Web), Jellyfin, and Readarr all put one media in one folder. Kavita's unit is the series folder rather than the media folder.
- **Author as the top-level folder** where an author folder is used (Audiobookshelf, Calibre, Calibre-Web, Readarr, optionally Jellyfin).
- **Cover named `cover.*`.** Calibre writes `cover.jpg`; Audiobookshelf prefers `cover.*`; Jellyfin accepts `cover` (also `folder`, `poster`); Kavita accepts `cover`, `!cover`, `folder`. The shared safe name is `cover.jpg` (or other image extension), and `folder.jpg` is accepted by Jellyfin and Kavita.
- **OPF is the common ebook sidecar.** Calibre writes `metadata.opf`; Jellyfin reads `metadata.opf` and `content.opf`; Audiobookshelf reads any `.opf`; Kavita reads OPF inside epubs.
- **Embedded metadata is read everywhere** and usually outranks folder and file names (Jellyfin, Kavita, Audiobookshelf's order places embedded tags above folder names).
- **Multi-file audiobooks:** all tracks of one audiobook in the same folder (Audiobookshelf, Jellyfin, Readarr's part numbering). Disc subfolders named like `Disc 1` / `CD 2` are accepted by Audiobookshelf and optionally by Jellyfin (music docs).

### Where they conflict or diverge

- **Title folder suffix.** Calibre and Calibre-Web require `Title (id)` in the folder name, where the id is the number from `metadata.db`. Audiobookshelf, Jellyfin, and Readarr use plain titles; Audiobookshelf would parse text such as `(123)` as part of the title. A layout cannot satisfy both unless a Calibre database is involved.
- **Series in the path.** Audiobookshelf can read `Author/Series/Book`. Calibre, Calibre-Web, Readarr's default, and Jellyfin's documented layout do not put series in the path. In Kavita the folder is the series and the author is not part of the path. Audiobookshelf treats a stray file at the series level as a defect.
- **Series sequence in the name.** Audiobookshelf reads `Vol N`/`N -` prefixes in the book folder; Kavita reads `vN`/`volume N` in file names; Calibre uses a template `{series_index}`; Readarr uses `{Book SeriesPosition}`. These patterns differ.
- **Year and narrator in folder names.** Audiobookshelf reads `1994 - ` and `{Narrator}` and `[ASIN]` in folder names; no other tool read here parses these tokens, and Kavita strips parenthesized text from series names.
- **Calibre owns its tree.** Files added by hand may be deleted, and file moves must go through Calibre. Calibre-Web also modifies `metadata.db`. A layout managed by an external tool therefore cannot be a live Calibre library unless Calibre is the one writing it.
- **File-name pattern.** Calibre and Calibre-Web: `Title - Author.ext`; Readarr default: `Author - Title (Part).ext`; Audiobookshelf and Jellyfin: file names largely irrelevant (tags and folders matter).
- **Sidecar file names.** `metadata.opf` (Calibre, Jellyfin), `content.opf` (Jellyfin only), `metadata.json` (Audiobookshelf only, and by default stored outside the media folder), `ComicInfo.xml` (Kavita, Jellyfin), `desc.txt` / `reader.txt` / `.nfo` (Audiobookshelf only), `.cue` (Readarr extra-file only; no server read in this research parses it).
- **Mixed media in one folder.** Audiobookshelf merges audio and ebook files in one folder into a single item; Jellyfin separates `Audiobooks/` and `Books/` top-level folders; Readarr keeps them in separate instances.
- **Name sanitization.** Calibre truncates to a path limit (40 on Windows, 100 otherwise) and ASCII-folds; Calibre-Web replaces `/` and `:` and truncates to 96 bytes for folders; Readarr offers colon replacement and illegal-character replacement.
- **Kavita has no audiobook support**, so its conventions only constrain the ebook and comic side.

### Not found, for follow-up

- Calibre-Web wiki statements on series and audio layout (wiki not retrievable).
- Whether Jellyfin book support is core or plugin-based, and any series or multi-file audiobook rules for books.
- Audiobookshelf rules for deriving track order from file names (`runSmartTrackOrder` not read) and for cue files (none found).
- Kavita pages on `.kavitaignore` or exclude patterns, and the rendered wiki's Book library page.
- Open Library or other metadata-provider naming implications (out of scope for this ticket).
