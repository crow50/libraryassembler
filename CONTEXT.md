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
Anything a library manages: books, audiobooks, comics, magazines, and so on. Every kind of thing in a library is media.
_Avoid_: Content, asset, item (when meaning the general concept)

**Book**:
A kind of media. A book is not a separate concept from media; it is one kind of it.
_Avoid_: Ebook (as the general term; an ebook is one format of a book)

**Organization**:
Placing media files into the library's canonical layout according to rules.
_Avoid_: Sorting, syncing

**Retrieval**:
Automatically finding and obtaining media the library wants, from a source.
_Avoid_: Acquisition, downloading, fetching (fetching is reserved for metadata)

**Source**:
Where media comes from. One of: Usenet (via NZB), torrent, or a user upload.
_Avoid_: Provider, origin
