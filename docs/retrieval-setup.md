# Setting up retrieval

What the library needs before it can search and fetch (slice 8). Everything here is done on the Settings > Downloading
page; nothing is needed to build or test the code, but nothing is retrieved until a person does this once.

## What to run

| Piece | What it does | Needed |
|---|---|---|
| **Prowlarr** | One place for your indexers. The library reads its list once a day and searches each indexer through Prowlarr. | Recommended. Or add Newznab and Torznab indexers by hand. |
| **SABnzbd** | Downloads Usenet releases. | For Usenet. Needs a Usenet provider account and an indexer that gives NZBs. |
| **qBittorrent** | Downloads torrents (its Web UI must be on). | For torrents. |

The library never runs these and never changes Prowlarr. Indexer accounts, a Usenet provider and what you are allowed to
download are yours to arrange; the library only asks the services you point it at.

## One folder both sides can see

The library reads a finished download from the folder the client reports, mapped to the folder the library sees:

1. On Settings > Downloading, add the client and, under it, a **path mapping**: the client's completed folder (for
   example `/downloads/complete` inside its container) and the library's path to the same folder.
2. If the client runs on the same machine as the library with the same paths, no mapping is needed.
3. For torrents, keep the completed folder on the **same filesystem** as the library roots if you can. The library copies
   what a torrent finished (it never touches a seeding file), and the connection test warns when the folders are on
   different filesystems.

The connection test (Test it) checks that the client answers, that its category exists (the library makes `libraryassembler`
if it can) and that its completed folder is reachable through the mapping.

## Steps

1. Run Prowlarr, SABnzbd and/or qBittorrent and add your indexers in Prowlarr.
2. Settings > Downloading: enter Prowlarr's address and API key, Save, then **Read Prowlarr's indexers now**.
3. Add the download client(s) with their address and key (SABnzbd) or user name and password (qBittorrent), then the path
   mapping, then **Test it**.
4. Settings > Health lists each connection with its state and why it is not well.
5. Mark a book wanted (or Find a book and choose **Get it**) and watch the Wanted and Activity pages.

## Release names

Until the household has collected a sample of real release names (spec slice 8: about a dozen Prowlarr searches per kind,
200 to 500 names with category and size, kept in a private file outside the repository), the library accepts only a name
that has the title as a whole run of words and an author's surname, with nothing beside the title that could make it
another book. Anything unclear is skipped, so some good releases will be skipped. Interactive search lists them with the
reason, and you can choose one anyway.
