# LibraryAssembler

A household's digital media library that both organizes the files it holds and automatically retrieves the ones it is missing, in the manner of the Sonarr/Radarr ("arr") family of tools.

## Language

**Library**:
The household's managed collection of media. The unit a user sets up, organizes, and retrieves into.
_Avoid_: Collection (not a concept in v1: the only grouping is a series, and a publisher's box set is an omnibus media), catalogue

**Household**:
The people who share one library: a single person or a family. The target scale; not an organization.
_Avoid_: Tenant, organization, account

**Member**:
A person in the household with their own login. Everything a member does is recorded under their name; background work is credited to the library itself.
_Avoid_: User, account (when meaning the person)

**Admin**:
A member who may also change household settings, connections and members, and run adoption and relocation. A plain member can undo only what a plain member could have done. The library always has at least one admin.
_Avoid_: Owner, superuser

**API key**:
A credential a member creates so a program (a script, an agent) can act as them through the API or the MCP server. Shown once, read-only or read-write, optionally expiring, revocable, and acting with its member's role. What it does is recorded under the member, through the key's label.
_Avoid_: Token (a Hardcover token is a household secret), password (a password signs a person in), service account

**Setup code**:
A one-time code the library prints to the console on each start until the first admin exists, never to its log file; first-run setup will not create that admin without it.
_Avoid_: Token, PIN

**Setup checklist**:
The list on the home page, shown to admins after the first admin is created, that links to each settings page a new library still needs (roots, metadata, a download client and indexers, then optional items) until the required ones are done.
_Avoid_: Wizard, onboarding

**Household setting**:
A choice the household makes about how its library behaves (roots, layout templates, format lists, connections to external services, schedules), made through the library and recorded in provenance like any other change. Distinct from the startup configuration that says where the library keeps its data and how it is reached, which the household edits outside the library.
_Avoid_: Preference (kept for the later quality-profile idea), option, config (when meaning a household setting)

## Media

**Media**:
A specific thing a household wants or has, independent of any copy: one book, or one audiobook, for example. It exists before any copy does. Every media has exactly one kind.
_Avoid_: Content, asset, item (when meaning the general concept)

**Kind**:
What sort of media it is. Today: book, audiobook. Comics and magazines are other kinds the model must not preclude.
_Avoid_: Type, format (a format belongs to a copy)

**Book**:
The kind of media that is read as text. A book and the audiobook that narrates it are two different media.
_Avoid_: Ebook (as the general term; an ebook is one format of a book)

**Audiobook**:
The kind of media that is listened to. It is its own media, separate from the book it narrates.
_Avoid_: Audio book, spoken edition

**Work**:
What a metadata provider calls a book as a creation, apart from any edition or format: the thing an ebook and an audiobook of the same title are both forms of. A media made from a work remembers it (`work`), so the ebook and the audiobook of one work can be found from each other. A work is not an identifier: an identifier names one media.
_Avoid_: Title (a title is a field), edition (an edition is one publication of a work)

**Series**:
A named run of related media that the household sees as one thing, such as a trilogy or a saga. It has its own identity (a name and the identifiers providers give it), so it can be corrected once for all its members. A book and its audiobook can belong to the same series. A media may belong to several series; one is its primary series, which the layout and sidecars use.
_Avoid_: Collection, saga, franchise

**Position**:
Where a media sits in a series. Optional and numeric, so a prequel is 0 and a novella between the first two books is 1.5; a media may have none (unnumbered). An omnibus covers a range of positions.
_Avoid_: Index, volume number, order

**Metadata provider**:
An external service that supplies metadata about media, never media itself, queried by identifier or by title and author. Distinct from a source.
_Avoid_: Source, metadata source, API

**Provenance**:
The recorded history of where anything in the library came from and who changed it: a metadata value (a provider's answer, a file's embedded metadata, or a household member's edit), a release the library saw, a grab, an arrival's path through ingestion, a move. One shared record for all of them, kept forever, and attributed to a household member, to the library itself (naming the component), or to a named external service.
_Avoid_: Source (of metadata), audit trail

**Truth discovery**:
How the library chooses a metadata value when sources disagree: it learns how reliable each source is for each field and weighs their claims by that (TruthFinder). A member's own edit is not a claim; it always wins.
_Avoid_: Precedence, voting, merge order

**Disputed**:
A metadata field whose chosen value only narrowly beat another source's value. Shown on the media page with the alternatives; picking one is a manual edit.
_Avoid_: Conflict, uncertain

**Edition**:
A specific published version of a media (a publisher, a year, a narrator, an ISBN or ASIN). The household may choose one when requesting media.
_Avoid_: Version, release (a release is an indexer's candidate)

**Copy**:
One concrete holding of a media on disk, in one format, which may span several parts. A media can have several copies, and can have none.
_Avoid_: Media file, file, version

**Part**:
One physical file of a copy, in order: the tracks of an audiobook, for example. A single-file ebook has one part.
_Avoid_: Track, chapter (those are contents of a part)

**Wanted**:
Media the library has been told to obtain and has no copy of yet.
_Avoid_: Monitored, requested, missing

## Obtaining media

**Retrieval**:
Automatically finding and obtaining media the library wants, from a source.
_Avoid_: Acquisition, downloading, fetching (fetching is reserved for metadata)

**Source**:
Where media comes from. One of: Usenet (via NZB), torrent, a user upload, or an existing library (by adoption).
_Avoid_: Provider, origin

**Indexer**:
An external service that lists releases so they can be searched. The library queries it; it does not host media itself.
_Avoid_: Tracker, search provider

**Release**:
A candidate copy of media offered by an indexer, not yet obtained.
_Avoid_: Result, torrent, NZB (those are release formats)

**Grab**:
One attempt to obtain a media using one release. A media can have several over time; the wanted flag clears only when a copy is attached. Every grab carries an intent.
_Avoid_: Download, request, job

**Intent**:
What a grab is for: _fill_ (the media has no copy; the default), _add_ (keep the new copy alongside the held ones), or _replace_ (the new copy takes the place of a named held copy). The household chooses add or replace when picking a release by hand for a media that already holds a copy.
_Avoid_: Mode, request type

**Edition constraints**:
The optional facts a wanted media's copy must satisfy, chosen when the household requests it: ISBN or ASIN, narrator and language (strong), year and publisher (weak). Empty means any edition. They are not an edition record.
_Avoid_: Edition choice, edition filter

**Want list**:
A list of titles the household pastes or uploads to be matched to media and marked wanted in one go. It is kept until every entry is resolved or discarded. A list of titles, not of files; adopting existing files is a different act.
_Avoid_: Import list, batch, request list

**Follow**:
A standing household instruction to keep the library supplied with an author's or a series' entries. It covers the kinds the household chooses, wants entries released after the follow began, and takes the back catalogue only through an explicit backfill the household confirms. Its new entries become wanted automatically or are first offered as suggestions, as the household sets per follow. An author is followed through the providers' own author identifiers; the library keeps no author record of its own.
_Avoid_: Subscription, monitor, watch, import list (a want list is one-shot intake, not a follow)

**Backfill**:
The explicit act of wanting a followed author's or series' existing entries, as opposed to the new ones a follow picks up by itself. Shown first in a preview of what is held, what would be wanted, and what is unclear, and done on one confirmation.
_Avoid_: Catch-up, import

**Suggestion**:
An entry a follow offers the household instead of wanting it: a new entry from a follow set to suggest, a near match to something already held, or a batch held back because it was unusually large. It waits, without expiring, until the household accepts or dismisses it.
_Avoid_: Recommendation, pending

**Blocklist**:
The set of releases the library will not grab automatically again, each with a reason. Global, not per media.
_Avoid_: Blacklist, ban list

**Reason**:
Why something was rejected, failed, blocklisted, paused, switched off, held for attention or refused: one code from a single closed list, with a few details such as the offending value and the rule that fired. The sentence a person reads is built from the code when shown.
_Avoid_: Error, message, status

**Needs attention**:
The state of a media, grab or item that the library will not move forward until the household acts, always with exactly one reason, such as the retry cap reached or a missing path mapping. Not the same as review, which asks the household to confirm an identification.
_Avoid_: Stuck, error, warning

**Download client**:
An external program the library hands a release to, which downloads it on the library's behalf.
_Avoid_: Downloader, torrent client

**Notification target**:
A place the library sends messages to, set up by an admin: a name, one Apprise address (kept as a secret) and the events it receives.
_Avoid_: Connection, channel, notifier

## Organizing media

**Path mapping**:
A pair (the download client's path, the library's path) on a download client, used to find a finished download when the two see the filesystem differently. A finished download whose mapped path does not exist waits as needing attention.
_Avoid_: Remote path, remap

**Arrival**:
One file or folder reaching the library from a source, before it is split into copies. A series pack is one arrival and several copies.
_Avoid_: Download, drop, job

**Ingestion**:
What happens to an arrival: it is split into copies, each copy is identified, and each is organized.
_Avoid_: Import, sync

**Adoption**:
Bringing files the household already has into the library: an existing library (a Calibre library, for example) or folders of media. Always a bulk operation, and it moves the files by default. A different act from a want list, which names titles rather than files.
_Avoid_: Import (ingestion's term to avoid), migration

**Identification**:
Deciding which media an arriving copy belongs to, existing or new, from identifiers, embedded metadata, and names.
_Avoid_: Matching, tagging

**Staging**:
Where arrivals wait, unorganized, until they are identified. A copy in staging is never in the library's layout. Library-owned staging is a hidden working folder inside each root, so organizing is a rename on the same filesystem; an arrival in a client's folder or the drop folder is staged where it lies.
_Avoid_: Inbox, incoming

**Review**:
The state of an arrival whose identification is not certain enough to proceed on its own; the household resolves it.
_Avoid_: Quarantine, pending

**Duplicate**:
An arrival for a media that already holds a copy. _Exact_ when its parts are identical to a held copy (never organized); otherwise a different file of the same media, which is kept alongside, replaces a held copy, or is rejected.
_Avoid_: Dupe, conflict

**Upgrade**:
A replacement by a copy whose format ranks higher on the household's ordered format list for that kind. Format rank is the only measure of "better"; edition facts such as narrator or year never make a copy better.
_Avoid_: Better version, quality upgrade

**Replacement**:
A new copy taking the place of a held copy of the same media, with the old copy moved to the recycle area. Happens only on explicit household intent, never unprompted.
_Avoid_: Overwrite

**Recycle area**:
Where a replaced or removed copy waits, journaled and reversible, until its retention period ends. Kept in the working folder of the copy's own root, so recycling and restoring are renames. The library never deletes a copy outright.
_Avoid_: Trash, archive

**Merge**:
Combining two media that are really one title: all copies move to the surviving media, which accumulates the other's identifiers, and the emptied media is removed. An explicit household action, never automatic.
_Avoid_: Dedupe

**Canonical layout**:
The folder and file naming scheme that organization places copies into. One root per kind, one copy per folder, set by an editable template.
_Avoid_: Folder structure, naming scheme

**Relocation**:
Pointing a root at the new path where its files already are, after a restore or a remount, without moving anything. Distinct from changing a root, which moves files through the bulk preview.
_Avoid_: Remap, moving a root

**Organization**:
Placing copies into the library's canonical layout according to rules.
_Avoid_: Sorting, syncing

**Journal**:
The record of every move organization makes, so that it can be reversed. The move part of provenance.
_Avoid_: Log

**History**:
What the household sees of provenance: for a media or a copy, a time-ordered account of what happened to it and who did it; for a metadata value, where it came from; for a release, why it was rejected or blocklisted.
_Avoid_: Audit trail, activity log

**Undo**:
Reversing a move, a copy's organization, a whole batch (an arrival or an adoption), or a metadata edit. Itself recorded, never a rewriting of history. Refused, with the reason, when the file has changed since or the original place is occupied.
_Avoid_: Rollback, revert (a revert is how a metadata edit is undone)
