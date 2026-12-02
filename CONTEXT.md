# LibraryAssembler

A household's digital media library that both organizes the files it holds and automatically retrieves the ones it is missing, in the manner of the Sonarr/Radarr ("arr") family of tools.

## Language

**Library**:
The household's managed collection of media. The unit a user sets up, organizes, and retrieves into.
_Avoid_: Collection (reserved for a grouping of media inside a library), catalogue

**Household**:
The people who share one library: a single person or a family. The target scale; not an organization.
_Avoid_: Tenant, organization, account

**Media**:
A specific thing a household wants or has, independent of any file: one book, for example. It exists before any file does. Books, audiobooks, comics, and magazines are all media.
_Avoid_: Content, asset, item (when meaning the general concept)

**Book**:
A kind of media. A book is not a separate concept from media; it is one kind of it.
_Avoid_: Ebook (as the general term; an ebook is one format of a book)

**Media file**:
A concrete copy of some media on disk, with a path and a format. One media can have several.
_Avoid_: Copy, version, asset

**Wanted**:
Media the library has been told to obtain and has no media file for yet.
_Avoid_: Monitored, requested, missing

## Obtaining media

**Retrieval**:
Automatically finding and obtaining media the library wants, from a source.
_Avoid_: Acquisition, downloading, fetching (fetching is reserved for metadata)

**Source**:
Where media comes from. One of: Usenet (via NZB), torrent, or a user upload.
_Avoid_: Provider, origin

**Indexer**:
An external service that lists releases so they can be searched. The library queries it; it does not host media itself.
_Avoid_: Tracker, search provider

**Release**:
A candidate copy of media offered by an indexer, not yet obtained.
_Avoid_: Result, torrent, NZB (those are release formats)

**Download client**:
An external program the library hands a release to, which downloads it on the library's behalf.
_Avoid_: Downloader, torrent client

## Organizing media

**Ingestion**:
The arrival of a media file into the library from any source, followed by identification and organization.
_Avoid_: Import, sync

**Organization**:
Placing media files into the library's canonical layout according to rules.
_Avoid_: Sorting, syncing
