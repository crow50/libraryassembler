# Indexer and download-client APIs

Research for ticket #17 (part of map #15). Vocabulary follows `CONTEXT.md`: **indexer**, **release**, **download client**, **retrieval**, **source**.

This note captures facts only. It does not recommend a design; see "Gaps and open questions" at the end for what later decision tickets will need to settle.

## Scope and sources

Questions asked: how to search an indexer, what a release record contains, how to hand a release to a download client, how to track progress, how to learn where a finished download landed (including path-mapping problems), how to handle failed or stalled downloads, and how each integration authenticates.

Primary sources actually read (sources are listed with the version or state they were read at, because several of these APIs have changed over time):

| Short name | What it is | Version read |
|---|---|---|
| **Newznab API** | Mirror of the Newznab Web API document, published inside the Torznab spec repo under "External References" (`external/newznab/api.html`). The original `newznab.readthedocs.io` host was unreachable from this session's network. | repo `torznab/torznab.github.io`, spec 1.3-draft |
| **Torznab spec** | Torznab specification 1.3 draft plus revision pages 1.0-1.4. | https://github.com/torznab/torznab.github.io (rendered at https://torznab.github.io/spec-1.3-draft/torznab/Specification-v1.3.html) |
| **Servarr wiki** | The official wiki for Prowlarr, Sonarr, Radarr, Readarr (pages under `prowlarr/`, `sonarr/`, `docker-guide.md`). | https://github.com/Servarr/Wiki (rendered at https://wiki.servarr.com) |
| **SABnzbd source** | `sabnzbd/api.py`, `interface.py`, `constants.py`, `database.py`. The wiki page https://sabnzbd.org/wiki/advanced/api was unreachable from this session, so the code that implements the API was read instead. | https://github.com/sabnzbd/sabnzbd, `__version__ = "5.2.0RC3"` |
| **NZBGet source** | `daemon/remote/XmlRpc.cpp`, `daemon/remote/WebServer.cpp`, `daemon/queue/DownloadInfo.cpp`, `nzbget.conf`. The docs site https://nzbget.com/documentation/ was unreachable, so the code and the shipped config reference were read instead. | https://github.com/nzbget/nzbget, `configure.ac` says `21.2-testing` |
| **qBittorrent WebUI API** | The official wiki pages "WebUI API (qBittorrent 5.0)" and "API Key Authentication (>=v5.2.0)". | https://github.com/qbittorrent/qBittorrent/wiki/WebUI-API-(qBittorrent-5.0) and https://github.com/qbittorrent/qBittorrent/wiki/API-Key-Authentication-(%E2%89%A5v5.2.0) |

Not read (so nothing here is claimed from them): the Newznab project's own current docs, the Prowlarr OpenAPI document, the Readarr/Sonarr/Radarr source code, the SABnzbd and NZBGet websites, and the TRaSH Guides (the Servarr wiki links to these for path mapping; they are community material, not first-party).

The Servarr wiki notes that Readarr is retired (`readarr.md`: "the Readarr project has been retired"). It is cited here only because it is the closest existing "arr" for books.

---

## 1. Indexers: Newznab and Torznab

Newznab is the Usenet indexer search API; Torznab is "an api specification based on the Newznab WebAPI" for torrents, designed to be "completely compliant with Newznab" where that does not conflict (Torznab spec, Introduction). Both are plain HTTP GET calls returning RSS 2.0 XML with extra namespaced attributes.

### 1.1 Endpoint and request shape

- All calls are `GET /api?t={function}[&apikey={apikey}]` with UTF-8 URL-encoded query parameters (Torznab spec, "Standard Queries"; Newznab API, "Functions").
- Output is XML by default; Newznab documents `o=json` as an alternative (`o=xxx  Output format, either "JSON" or "XML". Default is "XML"`).
- Function names the Torznab spec lists: `caps`, `search`, `tvsearch`, `movie`, `music`, `book`, plus Newznab-only `details`, `getnfo`, `get`, `card-add`, `card-del`, `comments`, `comments-add`, `register`, `user` (Torznab spec, "Function Overview").
- Per the Newznab API: "Any conforming implementation should support the CAPS and SEARCH functions. Other functions are optional and if not supported will return the '203 Function Not Available'."

### 1.2 Capability discovery (`t=caps`)

`GET /api?t=caps` returns an XML document the client is meant to read before searching. Per the Torznab spec ("Caps Format", "Supported Params") it contains:

- `<server>` metadata, `<limits max= default=>` (bounds for the `limit` parameter), `<retention days=>` (Usenet only; "Should be omitted" for Torznab), `<registration>`.
- `<searching>` with one element per search mode: `search`, `tv-search`, `movie-search`, `audio-search`, `book-search`. Each has `available="yes|no"` and a `supportedParams` list (e.g. `q,rid,tvdbid,season,ep`). The spec says clients "use the supportedParams list to determine whether efficient 'indexed' queries are available or that the client must use the generic q free text search capability."
- If `supportedParams` is absent, clients "shall assume": `search` = `q`; `tv-search` = `q,rid,season,ep`; `movie-search` = `q,imdbid`; `audio-search` = `q`; `book-search` = `q` (Torznab spec, revision 1.1).
- `<categories>` with numeric `id` and `name`, nested `<subcat>`.
- Optional `<groups>`, `<genres>`, and (Torznab) `<tags>`.
- Auth for `caps`: Newznab says no login is required. Torznab says "apikey authentication is usually not required for this function, but some private trackers require it".

### 1.3 Search functions

All search functions share these optional parameters (Torznab spec, "Search functions" and "Service Implementation Guidelines"):

| Parameter | Meaning |
|---|---|
| `q` | Free-text query (only on `search`; "Indexer specific implementations and patterns may apply") |
| `cat` | Comma-separated category ids; results are OR-ed; unknown categories are silently ignored; no `cat` means all categories |
| `limit`, `offset` | Paging; `limit` is capped by `<limits max>` in caps; an out-of-range `offset` returns an empty set |
| `attrs`, `extended=1` | Which extended attributes to include; `extended=1` returns all and overrules `attrs` |
| `maxage`, `minsize`, `maxsize`, `sort`, `group`, `del` | Newznab-documented extras on `search` (e.g. `sort=size_desc`) |
| `tag` | Torznab 1.3 only, comma-separated, `-` prefix excludes |

Book search (`t=book`) in the Newznab API takes `title`, `author`, `limit`, `offset`, `attrs`, `extended`, `maxage`, `del`, `o`. The Newznab API's `t=book` section describes only `title` and `author` as book-specific parameters. Whether a given indexer supports them is advertised in `<book-search supportedParams="...">`.

Paging: responses carry `<newznab:response offset="0" total="2344"/>`. "It is the clients responsibility to repeat the same query with same parameters but specify an increased offset" (Newznab API, SEARCH).

Rate limiting: Torznab revision 1.4 (status "Draft", adopted by some servers) adds `<newznab:apilimits apiCurrent= apiMax= grabCurrent= grabMax= apiNextAvailable= grabNextAvailable=>` and says "Clients should not make further api calls if the apiCurrent is equal or greater than apiMax". The same revision says clients "should not assume the apilimits element or any of it's attributes to be present".

### 1.4 What a release record contains

Each `<item>` in the RSS result is one release. Standard RSS fields the Newznab API marks important: `title`, `guid`, `pubDate` ("the publishing date ... (not the Usenet date)"), `category` (human readable), `enclosure` (the NZB URL), plus `link` and `comments` in the example.

Extended attributes are `<newznab:attr name=".." value=".."/>` (namespace `http://www.newznab.com/DTD/2010/feeds/attributes/`) or `<torznab:attr .../>` (namespace `http://torznab.com/schemas/2015/feed`). Rules from the Torznab spec: only `size` and `category` are required; `category` can repeat; clients "shall handle attributes with the same name but with different values as a list".

Attributes relevant to books and to any release:

| Attribute | Scope | Notes |
|---|---|---|
| `size` | all (required) | bytes. Torznab revision 1.0 says the RSS `enclosure length` "can be either 0, or the .torrent/.nzb file size, or the actual media size", so `size` is the reliable media size |
| `category` | all (required, repeatable) | numeric id |
| `guid` | all | unique release id |
| `files`, `grabs`, `comments`, `team` | all | file count, times fetched, comment count, release group |
| `poster`, `group`, `usenetdate` | Newznab | NNTP poster, newsgroups, date posted |
| `password` | all | 0 = no, 1 = rar password, 2 = contains inner archive |
| `nfo`, `info`, `year`, `coverurl`, `review` | all/various | |
| `booktitle`, `author`, `publisher`, `publishdate`, `pages` | book | `publisher` is listed for Music and Book |
| `language` | tv, movies, audio | not listed for book in either document |
| `seeders`, `leechers`, `peers` | Torznab | "Services shall omit attributes for which no information is available"; if two of three are given, clients should infer the third |
| `infohash` | Torznab | lower-case hex |
| `magneturl` | Torznab | magnet URI |
| `seedtype`, `minimumratio`, `minimumseedtime` | Torznab | seeding requirements; `seedtype` is `ratio`, `seedtime`, `both` or `either` (default); `minimumseedtime` is in seconds |
| `downloadvolumefactor`, `uploadvolumefactor` | Torznab | default 1.0; freeleech is 0.0 |
| `tag` | Torznab | repeatable |

Observation (from the above): attributes for format (epub/pdf/etc.), ISBN, or audiobook narrator are not defined in either spec's attribute list. Format information, where present, would have to come from the `title`, `category`, or indexer-specific attributes.

Torznab enclosure rules (revision 1.0): torrent releases use an RSS `enclosure` pointing to a `.torrent` URL (type `application/x-bittorrent`) or a magnet URI (`application/x-bittorrent;x-scheme-handler/magnet`); "Multiple enclosures may be provided, clients should select the preferred enclosure"; "The torrent download url must not rely on any additional authentication mechanisms". Newznab enclosures are NZB URLs with type `application/x-nzb`.

### 1.5 Categories relevant to books

Predefined Newznab category ranges (Newznab API, "Predefined Categories"): 3000 Audio (including `3030 Audio/Audiobook`), 7000 Books (`7010 Books/Mags`, `7020 Books/EBook`, `7030 Books/Comics`), custom/site-specific ids start at 100000. Torznab revision 1.0 says torrent services "should map their internal categories" into the 100000+ range and "attempt to map any of the site-specific categories to the default list".

### 1.6 Fetching the release payload

- Newznab `t=get&id={guid}&apikey=...` returns the NZB document itself (an `<nzb xmlns="http://www.newzbin.com/DTD/2003/nzb">` XML file). In practice the item's `enclosure`/`link` URL is the same fetch.
- Torznab: the enclosure URL is a `.torrent` file or a magnet.

### 1.7 Errors

Newznab returns HTTP 200 even for errors; the body is `<error code="N" description="..."/>`. "One then must check the actual response body/data". Codes: 100 incorrect user credentials, 101 account suspended, 102 insufficient privileges, 103-107 registration errors, 200 missing parameter, 201 incorrect parameter, 202 no such function, 203 function not available, 300 no such item (the doc also lists 300 for "item already exists" and the cart example uses 310), 900 unknown error, 910 API disabled. (Newznab API, "Newznab Error Codes".)

### 1.8 Authentication

`apikey={key}` query parameter, issued per user by the indexer. Optional on some public indexers (Torznab spec, "Standard Queries").

---

## 2. Prowlarr as an indexer manager

Source: Servarr wiki, `prowlarr/search.md`, `prowlarr/indexers.md`, `prowlarr/settings.md`.

- Prowlarr exposes each configured indexer as a Newznab/Torznab endpoint: `http://{host}:{port}/{baseurl}/{indexerid}/api?t=search&q={term}&apikey={key}&cat={list}` (`search.md`, "RSS Compatible - Single Indexer Feed"). The page states "An aggregate multi-indexer endpoint will not be added".
- The API key can be sent as a query parameter or as an `X-Api-Key` header (`search.md`).
- Prowlarr also has its own JSON search feed: `/{baseurl}/api/v1/search?query=...&indexerIds=...&categories=...&type=...`, where `type` is one of `search`, `tvsearch`, `movie`, `music`, `book`; `indexerIds` accepts `-1` (all usenet) and `-2` (all torrents); omitting `categories` searches all (`search.md`, "Search Feed"). The Servarr wiki documents this only as examples; the Prowlarr OpenAPI document was not read.
- "Generic Newznab" and "Generic Torznab" indexer types exist for indexers that are not in Prowlarr's catalogue, and "assumes your indexer supports standardized *znab formats" (`indexers.md`).
- Prowlarr syncs indexers into other apps ("Applications": Sonarr, Radarr, Lidarr, Readarr, etc.) using each app's API key and a Sync Level of Add and Remove Only, Full Sync, or Disabled (`settings.md`, "Applications"). Sync is by capabilities: "if an indexer supports only tv categories it will not be synced to Lidarr, Radarr, and Readarr". "The *Arrs only accept indexers whose test queries return results containing at least one of the configured categories."
- Per-indexer settings that affect retrieval (`indexers.md`): Redirect (mandatory for Usenet indexers; "pass the grab link directly to the application rather than proxying it via Prowlarr"), Query Limit and Grab Limit with a Limits Unit of Day or Hour ("Once the grab limit is reached further queries will trigger an unhandled exception in *Arr Apps"), Seed Ratio and Seed Time (minutes) for torrents, Prefer Magnet URL, Indexer Priority (1 highest, 50 lowest, default 25), tags, and an optional per-indexer download client.
- Sync Profiles (`settings.md`): Enable RSS, Enable Interactive Search, Enable Automatic Search, Minimum Seeders.
- Prowlarr authentication: Forms, External (reverse proxy), or None; API key "used by outside apps accessing Prowlarr"; Basic was removed in Prowlarr v2.0.0 (`settings.md`, "Security"). A Prowlarr API key shorter than 20 characters is rejected (`prowlarr/system.md`, "Invalid API Key").
- Prowlarr's own download-client settings are only used for searches made inside Prowlarr; "Prowlarr does not sync Download Clients to the Applications" (`settings.md`).
- Prowlarr's support list notes that some book indexers (Audiobookbay, Ebookbay) have "requested that Prowlarr not access their API" (`prowlarr/system.md`).

---

## 3. Download clients

Common pattern in the arr apps (Servarr wiki, `sonarr/settings.md`, "Completed Download Handling"): the app sends a download request to the client "and associate[s] it with a label or category name"; then "will monitor your download clients active downloads that use that category name ... via your download client's API"; "When the download is completed, Sonarr will know the final file location as reported by your download client."

### 3.1 SABnzbd (Usenet, NZB)

Source: SABnzbd source, `sabnzbd/api.py`, `interface.py`, `constants.py` (version 5.2.0RC3). The official wiki page for the API was not reachable; this is what the code does.

**Request shape.** `GET|POST /api?mode={mode}&name=...&apikey=...&output=json`. `output=xml` selects XML; any other value yields JSON (`report()` in `api.py`). Handlers are registered in `_api_table` with an access level.

**Authentication.** Two keys, checked in `interface.py` `check_apikey()`: the **API key** (full access) and the **NZB key** (only for access-level-1 calls). Level 1 calls are `addurl`, `addfile`, `addlocalfile`, `version`, and `auth`; queue, history, retry, delete, get_cats, config and so on are level 2 or 3 and need the full API key (or a logged-in session with CSRF token). A missing key returns "API Key Required"; a wrong key returns "API Key Incorrect". Key comparison is constant-time.

**Hand-off (add a release).**

| Mode | Parameters (from the handler docstrings) | Result |
|---|---|---|
| `addurl` | `name` = URL of the NZB, plus `pp`, `script`, `cat`, `priority`, `nzbname`, `password` | `{"status": true, "nzo_ids": [...]}` |
| `addfile` | multipart upload in `name` or `nzbfile`, plus `pp`, `script`, `cat`, `priority`, `nzbname`, `password` | `{"status": ..., "nzo_ids": [...]}` |
| `addlocalfile` | `name` = path on SABnzbd's own filesystem (must exist and be `.nzb` or a supported archive) | same |

With `addurl`, SABnzbd itself fetches the URL (`sabnzbd.urlgrabber.add_url`); the queue shows such a job with status `Grabbing` until the NZB is retrieved. The returned `nzo_ids` is the handle for all later calls.

**Progress tracking.** `mode=queue` (level 2) returns `queue` with overall `status` (`Idle`, `Paused`, `Downloading`), `speed`, `kbpersec`, `mbleft`, `mb`, `timeleft`, `noofslots`, and a `slots` array. Each slot has `nzo_id`, `filename`, `cat`, `priority`, `status`, `mb`, `mbleft`, `size`, `sizeleft`, `percentage` (string integer), `timeleft`, `mbmissing`, `direct_unpack`, `labels`, `time_added`, `avg_age`. Filters: `nzo_ids`, `cat`/`category`, `priority`, `status`, `search`, `start`, `limit`. Queue slot statuses seen in code: `Queued`, `Paused`, `Downloading`, `Checking`, `Fetching` (extra par2), `Grabbing` (fetching the NZB), `Propagating` (delayed), plus `Deleted`.

**Post-processing and completion.** After download, a job moves through post-processing states `QuickCheck`, `Verifying`, `Repairing`, `Extracting`, `Running` (user script), `Moving`, and ends as `Completed` or `Failed` (`constants.py`, class `Status`). Jobs still in post-processing appear in `mode=history` ahead of finished ones (`build_history` merges the postproc queue into history).

**Finished download location.** `mode=history` (level 2; params `start`, `limit`, `search`, `failed_only`, `archive`, `cat`, `status`, `nzo_ids`) returns slots including `nzo_id`, `name`, `nzb_name`, `category`, `status`, `storage`, `path`, `fail_message`, `bytes`, `size`, `completed`, `download_time`, `postproc_time`, `stage_log`, `url`, `url_info`, `script`, `script_line`, `action_line`, `duplicate_key`, `md5sum`, `password`, `time_added`. In `database.py`'s `build_history_info`, the stored `storage` is the completed-job folder (`workdir_complete`) and `path` is `nzo.download_path` (the working/incomplete folder). Both are paths as SABnzbd sees them, i.e. valid on SABnzbd's filesystem. For jobs still in post-processing, `storage` is an empty string and `path` is the download folder. Category folders are relative to the Completed Download Folder (`cfg.py`: "Category folders are relative to the Completed Download Folder").

**Failure handling.** A failed job appears in history with `status: "Failed"` and a `fail_message`. History can be filtered with `failed_only=1`. `mode=retry&value={nzo_id}` (optionally with a replacement NZB in `nzbfile`) re-queues a failed job and returns the new `nzo_id`; `retry_all` retries all failed jobs. Deletion: `mode=queue&name=delete&value={nzo_ids}&del_files=1`, and `mode=history&name=delete&value={nzo_id|all|failed|completed}&del_files=1` (history deletion archives by default unless `archive=0`). `mode=history&name=mark_as_completed` also exists. There is no password-protected or "stalled" state in the queue status list; `slot["password"]` and `mbmissing` expose some of this.

**Categories.** `mode=get_cats` lists configured categories.

### 3.2 NZBGet (Usenet, NZB)

Source: NZBGet source (`daemon/remote/XmlRpc.cpp`, `WebServer.cpp`, `DownloadInfo.cpp`, `nzbget.conf`), version string `21.2-testing`. The documentation site was not reachable. This is the RPC API's implementation, not its published docs.

**Request shape.** JSON-RPC, XML-RPC, and a JSON-over-HTTP flavor, all served by the daemon (`WebServer.cpp` routes `/jsonrpc`, `/xmlrpc`). Default port 6789 (`ControlPort`), TLS on `SecurePort` (6791 in the shipped config).

**Authentication** (`nzbget.conf`, `WebServer.cpp`): HTTP Basic Auth, or credentials in the URL path as `http://host:6789/username:password/jsonrpc`, or an `X-Auth-Token`. Three accounts: `ControlUsername`/`ControlPassword` (full control; default `nzbget` / `tegbzn6789`), `RestrictedUsername`/`RestrictedPassword` (cannot call `saveconfig`; config returns `***` for protected options), and `AddUsername`/`AddPassword` which "give other programs or web-services access to NZBGet with only two permissions: add new downloads using RPC-method `append`; check program version using RPC-method `version`". Empty `ControlPassword` "disable[s] authorization request". `AuthorizedIP` can bypass.

**Hand-off.** `append(NZBFilename, NZBContent, Category, Priority, AddToTop, AddPaused, DupeKey, DupeScore, DupeMode, Parameters[])`. If `NZBContent` starts with `http://` or `https://` the daemon queues a URL fetch (`NzbInfo::nkUrl`); otherwise the content is base64 NZB data. Returns an integer `NZBID` ("v13 (new param order and new result type)"); for the file-content case the code initialises the id to -1 and passes whatever the scanner sets, and the older (pre-v13) form returns a boolean (`nzbId > 0`). `DupeKey`, `DupeScore`, `DupeMode` (`score`, `all`, `force`) drive NZBGet's own duplicate handling; `Parameters` are name/value pairs passed through to post-processing scripts.

**Progress tracking.** `listgroups` returns the active queue; each group has `NZBID`, `NZBName`, `Category`, `Status`, `RemainingSizeMB`, `PausedSizeMB`, `FileSizeMB`, `DownloadedSizeMB`, `ActiveDownloads`, `MinPriority`/`MaxPriority`, health fields (`Health`, `CriticalHealth`), article counters, and post-processing fields (`PostInfoText`, `PostStageProgress`). The `Status` string is one of `QUEUED`, `PAUSED`, `DOWNLOADING`, `FETCHING` (URL job), or a post-processing stage: `PP_QUEUED`, `LOADING_PARS`, `VERIFYING_SOURCES`, `REPAIRING`, `VERIFYING_REPAIRED`, `RENAMING`, `UNPACKING`, `MOVING`, `EXECUTING_SCRIPT`, `PP_FINISHED`, plus `QS_QUEUED`/`QS_EXECUTING` for queue scripts (`ListGroupsXmlCommand::DetectStatus`). Finished items move to `history`.

**Finished download location.** The NZB info fields appear in both `listgroups` and `history` items (`AppendNzbInfoFields`): `NZBID`, `NZBName`, `Kind` (`NZB` or `URL`), `URL`, `NZBFilename`, `DestDir`, `FinalDir`, `Category`, `ParStatus`, `UnpackStatus`, `MoveStatus`, `ScriptStatus`, `DeleteStatus`, `MarkStatus`, `UrlStatus`, `FileSizeMB`, `DownloadedSizeMB`, `Health`, `CriticalHealth`, `DupeKey`, `DupeScore`, `DupeMode`, `DownloadTimeSec`, `PostTotalTimeSec`, `ParTimeSec`, `RepairTimeSec`, `UnpackTimeSec`, `MessageCount`, `Parameters`, `ScriptStatuses`, `ServerStats`. `DestDir` and `FinalDir` are the download directory and the final destination directory as NZBGet sees them. Destination configuration: `DestDir` (default `${MainDir}/dst`), optional `InterDir` for in-progress files ("If the option InterDir is set to empty value the downloaded files are put directly to destination directory"), and a per-category `CategoryN.DestDir` that, if empty, falls back to `DestDir` (optionally with a category subdirectory when `AppendCategoryDir` is on). Categories are defined by `CategoryN.Name` entries in `nzbget.conf` and are matched by the name passed in `append`.

**Failure handling.** The `history` method (`struct[] history(bool hidden)`) gives a combined status string built from the sub-statuses (`NzbInfo::MakeTextStatus`): `SUCCESS/ALL`, `SUCCESS/UNPACK`, `SUCCESS/PAR`, `SUCCESS/HEALTH`, `SUCCESS/GOOD`, `SUCCESS/MARK`, `WARNING/DAMAGED`, `WARNING/REPAIRABLE`, `WARNING/HEALTH`, `WARNING/SPACE`, `WARNING/PASSWORD`, `WARNING/SCRIPT`, `FAILURE/PAR`, `FAILURE/UNPACK`, `FAILURE/MOVE`, `FAILURE/HEALTH`, `FAILURE/SCAN`, `FAILURE/BAD`, `DELETED/MANUAL`, `DELETED/DUPE`, `DELETED/GOOD`, `DELETED/COPY`; URL jobs add their own failure statuses. NZBGet's own `HealthCheck` option (default `park`) decides what happens when download health falls below critical health (`delete`, `park`, `pause`, `none`). `editqueue` commands relevant to recovery include `HistoryRetryFailed`, `HistoryRedownload`, `HistoryReturn`, `HistoryProcess`, `HistoryDelete`, `HistoryFinalDelete`, `HistoryMarkBad`, `HistoryMarkGood`, `HistoryMarkSuccess`, `GroupDelete`, `GroupParkDelete`, `GroupDupeDelete`, `GroupFinalDelete` (`EditCommandNameMap`). Delivery retries are configured by `ArticleRetries` (default 3) and `UrlRetries` (default 3, `UrlInterval` 10).

### 3.3 qBittorrent (torrent)

Source: qBittorrent wiki, "WebUI API (qBittorrent 5.0)" (API v2) and "API Key Authentication (>=v5.2.0)". The wiki says later API changes are tracked in `WebAPI_Changelog.md` in the main repo, which was not read.

**Request shape.** `/api/v2/{APIName}/{methodName}`; `GET` for reads, `POST` for state changes (from v4.4.4 the server returns `405` on the wrong method).

**Authentication.**
- Cookie session: `POST /api/v2/auth/login` with `username` and `password`. Success returns a session cookie (`SID` by default in v5.0.0; port-qualified `QBT_SID_<port>` in other versions: "Reuse the cookie name and value returned by the server rather than deriving the name"). Status codes: 200 for both success and failure until v5.2.0, then 204 on success and 401 on failure; 403 if the IP is banned for too many failures. The `Referer` or `Origin` header must match the `Host` ("Set `Referer` or `Origin` header to the exact same domain and port").
- API key (v5.2.0 / WebAPI v2.14.1 onward): single key of the form `qbt_` + 28 alphanumerics, sent as `Authorization: Bearer <API_KEY>`, "stateless authentication without the use of cookies". Cannot call `login`/`logout` or fetch WebUI assets. The key can be rotated, which invalidates the previous key.
- The preferences object also exposes `web_ui_csrf_protection_enabled` and `web_ui_host_header_validation_enabled`, with a `web_ui_domain_list` for host validation.

**Hand-off.** `POST /api/v2/torrents/add` (multipart/form-data). `urls` accepts newline-separated `http://`, `https://`, `magnet:` and `bc://bt/` links; `torrents` accepts raw `.torrent` file bytes (repeatable). Optional: `savepath`, `category`, `tags` (comma-separated), `paused`, `skip_checking`, `root_folder`, `rename`, `upLimit`, `dlLimit`, `ratioLimit`, `seedingTimeLimit` (minutes), `autoTMM`, `sequentialDownload`, `firstLastPiecePrio`. Documented responses are status codes only: `200`, `415` (invalid torrent file); from v5.2.0 also `202` (pending items), `409` (nothing added and nothing pending). No torrent hash or id is documented in the response. Starting with v5.2.0, an uploaded file, a magnet/base hash, or a local `.torrent` is imported immediately; an HTTP URL to a `.torrent` file and a "Magnet with a downloader" are imported asynchronously.

Observation (from the above and the Torznab spec): since `add` documents no hash in its reply, the identifier for follow-up calls (`hash`) has to come from elsewhere: Torznab's `infohash` attribute or the magnet's `xt=urn:btih:` value, from the `.torrent` file's info-dict, or by listing torrents filtered by `category` or `tags`. The `tags` and `category` fields on `add` are the documented ways to mark a torrent as belonging to a caller.

**Progress tracking.** `GET /api/v2/torrents/info` with optional `filter` (`all`, `downloading`, `seeding`, `completed`, `stopped`, `active`, `inactive`, `running`, `stalled`, `stalled_uploading`, `stalled_downloading`, `errored`), `category`, `tag`, `hashes` (pipe-separated), `sort`, `reverse`, `limit`, `offset`. Per-torrent fields include `hash`, `name`, `state`, `progress` (0..1), `size`, `total_size`, `downloaded`, `amount_left`, `dlspeed`, `eta`, `category`, `tags`, `added_on`, `completion_on`, `last_activity`, `seen_complete`, `availability`, `num_seeds`, `num_leechs`, `num_complete`, `num_incomplete`, `ratio`, `ratio_limit`, `max_ratio`, `seeding_time`, `seeding_time_limit`, `max_seeding_time`, `save_path`, `content_path`, `magnet_uri`, `tracker`, `isPrivate` (added in 5.0.0), `auto_tmm`, `force_start`. `GET /api/v2/sync/maindata?rid=N` returns only changes since the previous `rid` (`torrents`, `torrents_removed`, `categories`, `server_state`, `full_update`). Per-torrent `properties` (`save_path`, `completion_date`, etc.), `files` (per-file `name` relative path, `size`, `progress`, `priority`), `trackers`, and `webseeds` are separate calls keyed by `hash`.

**Torrent states** (wiki table): `error`, `missingFiles`, `uploading`, `pausedUP`, `queuedUP`, `stalledUP`, `checkingUP`, `forcedUP`, `allocating`, `downloading`, `metaDL`, `pausedDL`, `queuedDL`, `stalledDL`, `checkingDL`, `forcedDL`, `checkingResumeData`, `moving`, `unknown`. Doc inconsistency: the 5.0 page's `filter` list uses `stopped` while its state table still says `pausedUP`/`pausedDL`; the `completed` filter and the `stalled_*` filters exist. A torrent is "downloaded" when `progress` reaches 1 and `state` is one of the `*UP` states; a finished torrent continues as an upload (seeding) until a ratio or time limit is reached. The wiki defines `stalledDL` as "Torrent is being downloaded, but no connection were made" and `metaDL` as "fetching metadata". The wiki does not define a timeout or an automatic action for either; the `max_ratio`, `max_seeding_time`, `seeding_time_limit` fields and `ratio_limit` are the documented seeding limits (the wiki has TODO notes on how `ratio_limit` differs from `max_ratio`).

**Finished download location.** Per torrent: `save_path` ("Path where this torrent's data is stored") and `content_path` ("Absolute path of torrent content (root path for multifile torrents, absolute file path for singlefile torrents)"). `files` gives each file's relative `name`. All paths are as seen by qBittorrent. Categories can carry their own `savePath` (`GET /torrents/categories`, `createCategory` with `savePath`); `setLocation` moves a torrent; state `moving` shows a relocation in progress. A torrent is not "done" for removal purposes until seeding limits are met; `torrents/delete` takes `hashes` (pipe-separated or `all`) and `deleteFiles`.

**Failure handling.** There is no failed-history. A torrent in state `error` ("Some error occurred, applies to paused torrents") or `missingFiles` is visible via `info` (filter `errored`). The documented recovery calls are `recheck`, `reannounce`, `resume`, `pause`/`stop`, `delete`, and `setLocation`. The Servarr wiki states "Failed Download Handling is only compatible with SABnzbd and NZBGet by default" (`sonarr/settings.md`).

---

## 4. Locating a finished download and path mapping

What each client reports (all paths are in the client's own filesystem view):

| Client | Where the path comes from | Per-job fields |
|---|---|---|
| SABnzbd | `mode=history`, slot for `nzo_id` | `storage` (completed folder), `path` (working folder) |
| NZBGet | `history` item | `FinalDir`, `DestDir` |
| qBittorrent | `torrents/info` (and `properties`, `files`) | `content_path`, `save_path`; per-file relative names from `files` |

What the arr apps do about it (Servarr wiki):

- Completed Download Handling "gets the path to be imported directly from the download client" and "only works properly if the download client and Sonarr are on the same machine ... otherwise a remote map is needed" (`sonarr/system.md`, health check "Completed Download Handling is disabled").
- Remote Path Mapping "acts as a dumb find Remote Path and replace with Local Path", per host ("where it finds the REMOTE value, replace it with LOCAL value for the specified Host"). It is "primarily used for either merged local/remote setups using mergerfs or similar or ... when the application and download client are not on the same server"; "Generally, a remote path map is only required if your download client is on Linux when *Arr is on Windows or vice versa", or mixing Docker and native clients (`sonarr/settings.md`, "Remote Path Mappings").
- The wiki's documented Docker failure case: the client reports `/downloads`, the app container only mounts `/data`, so "it throws this error" (`sonarr/system.md`, "Docker bad remote path mapping"). The stated remedy is "CONSISTENCY": use one scheme across containers, e.g. `/data` in both (`sonarr/system.md` and `docker-guide.md`, "Consistent and well planned paths"). The Docker guide says "If both *Arr and your Download Client are Docker Containers it is rare a remote path map is needed."
- The same consistent-mount advice has a second purpose: hard links and atomic moves between the download folder and the library only work when both are on the same file system and mount (`docker-guide.md`; `sonarr/settings.md`, "Atomic Moves ... The file system and mounts must be the same"); otherwise the app copies and deletes.
- Torrents: completed files are left in place so the client can keep seeding; the app hard-links or copies into the library. With Remove Completed enabled, the app asks the client to delete the torrent and data only if "the client reports that seeding is complete, the torrent is in the same category (i.e. not using a post-import category), the seed goal reached is supported by Sonarr, and torrent is paused (stopped)" (`sonarr/settings.md`).
- Usenet: after import, leftover files are removed from the client's history ("Remove Completed ... when finished (usenet) or stopped/complete (torrents)").
- A Post-Import Category on the client "breaks completed download handling removal" (`sonarr/settings.md`).
- Category is the primary scoping mechanism: "To avoid unrelated downloads showing in Activity it is strongly recommended to set a category" (`sonarr/settings.md`, download-client settings).
- Prowlarr: anything grabbed through Prowlarr's own search uses Prowlarr's configured category, which "may require a manual import in your app program from a non-standard directory" (`prowlarr/search.md`).

---

## 5. Failed and stalled downloads

What the clients expose (from section 3):

- **SABnzbd**: explicit `Failed` history status with a `fail_message`; `failed_only` filter; `retry`/`retry_all`; delete with `del_files`. Queue has no explicit "stalled" status, only `Propagating`, `Checking`, `Fetching`, `Grabbing`, `Paused`.
- **NZBGet**: explicit `FAILURE/*` history statuses by cause (`PAR`, `UNPACK`, `MOVE`, `HEALTH`, `SCAN`, `BAD`); `WARNING/*` for partial problems (`DAMAGED`, `REPAIRABLE`, `PASSWORD`, `SPACE`, `HEALTH`); `HealthCheck` setting acts automatically; `HistoryRetryFailed` and `HistoryRedownload` commands.
- **qBittorrent**: states `error`, `missingFiles`, `stalledDL`, `stalledUP`, `metaDL`; no failure history; the wiki documents no built-in timeout, so any "stalled too long" decision relies on fields such as `last_activity`, `added_on`, `seen_complete`, `availability`, `eta`, `num_seeds`, `progress`.

What the arr apps do (Servarr wiki, `sonarr/settings.md`, "Failed Download Handling"):

- "Failed Download Handling is only compatible with SABnzbd and NZBGet by default."
- Detection inspects the client's queue for "password-protected (encrypted) releases marked as a failure" and the client's history for failure ("not enough blocks to repair, or extraction failed").
- On detection the app: adds a failed event to its history; optionally removes the failed download from the client ("Remove" option); optionally searches for a replacement ("Redownload Failed", plus "Redownload Failed from Interactive Search"); and blocklists the release so it "will not be automatically downloaded by Sonarr ever again (You can still force the download via a manual search)". All three options are on by default.
- Prowlarr indexer limits can make later grabs fail: when a Grab Limit is reached, "further queries will trigger an unhandled exception in *Arr Apps" (`prowlarr/indexers.md`).

---

## 6. Summary tables

### Search and release-record contract

| Aspect | Newznab (Usenet) | Torznab (torrent) |
|---|---|---|
| Transport | HTTP GET `/api?t=...` | same |
| Auth | `apikey` query param (some public indexers none) | same |
| Capability discovery | `t=caps` (categories, per-mode `supportedParams`, limits, retention) | same, no retention |
| Book search | `t=book` with `title`, `author`; or `t=search&q=` | same |
| Release payload | NZB document at enclosure URL / `t=get` | `.torrent` URL or magnet in enclosure; `infohash`, `magneturl` attrs |
| Size | `size` attr (bytes); enclosure `length` unreliable | same |
| Health signal | `grabs`, `password`, `files` | `seeders`, `leechers`, `peers`, `minimumratio`, `minimumseedtime`, volume factors |
| Errors | HTTP 200 with `<error code=...>` | same |

### Download-client contract

| Aspect | SABnzbd | NZBGet | qBittorrent |
|---|---|---|---|
| Protocol | HTTP query API, JSON/XML | JSON-RPC / XML-RPC | HTTP form API, JSON |
| Auth | API key (full) and NZB key (add-only); session cookie for the UI | Basic auth, URL credentials, or `X-Auth-Token`; separate Control / Restricted / Add accounts | Session cookie from `auth/login`; Bearer API key from v5.2.0 |
| Hand-off by URL | `addurl` (client fetches URL) | `append` with `http(s)://` as content (client fetches URL) | `torrents/add` `urls` (http, https, magnet) |
| Hand-off by content | `addfile` (multipart) | `append` with base64 NZB | `torrents/add` `torrents` (multipart) |
| Handle returned | `nzo_ids` | `NZBID` (int) | none documented (use `hash` from infohash/magnet, `category`, or `tags`) |
| Scoping | `cat` | `Category` | `category`, `tags` |
| Progress | `mode=queue` slots, `percentage`, `status` | `listgroups`, `Status`, remaining/downloaded MB | `torrents/info`, `progress`, `state`; `sync/maindata` for deltas |
| Completion signal | history slot `status: Completed` | history `Status: SUCCESS/*` | `progress` = 1 and `*UP` state; ends in seeding |
| Final path | history `storage` | `FinalDir` / `DestDir` | `content_path`, `save_path` |
| Failure | history `Failed` + `fail_message` | history `FAILURE/*` | `error`, `missingFiles`, `stalledDL` states only |
| Retry | `retry`, `retry_all` | `HistoryRetryFailed`, `HistoryRedownload` | `recheck`, `reannounce`, `resume` |

---

## 7. Gaps and open questions for decision tickets

These are facts not found in the primary sources read, or points the sources leave open. They are listed to help later decision tickets, not to answer them.

1. **Book-specific indexer metadata.** The attribute lists define `booktitle`, `author`, `publisher`, `publishdate`, `pages`, `coverurl`, but nothing for file format, ISBN, or audiobook narrator/duration. Which of these real book indexers return was not examined.
2. **Which indexers support `t=book`.** Only advertised per indexer via caps `book-search supportedParams`; the default if omitted is `q` only. Prowlarr's catalogue (`prowlarr/supported-indexers.md`, not analysed here) would be the place to check coverage.
3. **Torznab `get` for torrents.** The torrent file URL "must not rely on any additional authentication mechanisms" per the spec, but Prowlarr's Redirect flag and "Prefer Magnet URL" show real indexers vary.
4. **SABnzbd and NZBGet API docs were not read.** The wiki and documentation sites were unreachable; the above is from source code of specific versions (SABnzbd 5.2.0RC3, NZBGet 21.2-testing branch). Field names and status strings in older releases may differ.
5. **Prowlarr's own API.** Only the Newznab/Torznab proxy endpoint and the `v1/search` URL shape from the wiki were captured; the OpenAPI document was not read.
6. **qBittorrent hash discovery.** `torrents/add` documents no hash in its reply, and in v5.2.0+ URL-based adds may be "pending". The reliable correlation key is not stated in the docs.
7. **Stalled torrents.** qBittorrent exposes `stalledDL`/`metaDL` and activity timestamps but documents no timeout; the arr apps' wiki states failure handling is SABnzbd/NZBGet only.
8. **Shared-filesystem assumption.** Every "final path" field is a path in the download client's namespace. Whether the library process can see that path is outside the API; the arr apps solve it with Remote Path Mappings or identical mount layouts.
9. **Hard-link/atomic-move requirement** applies to torrent seeding imports; it depends on both the download folder and the library living on one file system.
10. **Rate and grab limits.** Indexers may enforce API and grab limits (Newznab revision 1.4 draft, Prowlarr Query Limit/Grab Limit), with failure behaviour that varies by client.
