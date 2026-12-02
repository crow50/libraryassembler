# Download clients and indexer interfaces in use today

Research for ticket #29 (part of map #15), the follow-up to ticket #17. Vocabulary follows `CONTEXT.md`: **indexer**, **release**, **grab**, **download client**, **retrieval**, **copy**.

This note captures facts only. It does not choose what v1 supports; that is for the decision ticket (#22). Section 8 states which options the evidence shows are widely used, using criteria written out there so they can be challenged.

"As of" date for every popularity and maintenance figure: **2026-12-02**.

Earlier findings (ticket #17) are on branch `research/indexer-download-client-apis`, file `docs/research/indexer-download-client-apis.md`. This note extends it and corrects it where noted in section 2.

---

## 1. Scope, method, cut-offs, and what could not be read

**In scope:** Usenet (NZB) and torrent retrieval clients, indexer interfaces and managers, generic hand-off mechanisms. **Out of scope and not researched:** direct-download sites, file-hosting services, debrid services. One out-of-scope item showed up in passing (Soulseek via slskd in Bindery, section 3.14); it is recorded in one line and not examined.

**Lifecycle needs checked for every download client** (from the ticket): (1) a handle for the grab, (2) progress, (3) completion, (4) the final path, (5) explicit failure, (6) stall detection, (7) removal, (8) seeding control.

### Cut-offs used (mine, stated so they can be changed)

| Label | Meaning |
|---|---|
| Active | A release or a commit within the 12 months before 2026-12-02 (on or after 2025-12-02), and the project is not archived |
| Slow | Latest release 12-36 months old, but commits within the last 12 months |
| Retired | Archived by its owner, or no release and no commit in 24+ months |
| Stars | As GitHub displays them (rounded to 0.1k above 1k). High: 10k+. Medium: 1k-10k. Small: under 1k. These bands are a convenience, not a standard |
| Docker pulls | Lifetime pull counts of one image publisher's image (mostly `linuxserver/*`), from the Docker Hub API. They include automated pulls and omit other publishers (hotio, binhex and others). Useful only as an order of magnitude; not comparable across projects |

### How dates were found

`api.github.com` returned HTTP 403 to every request, so GitHub's REST API could not be used. Instead: star counts come from each repository's HTML page; release dates come from `releases.atom` feeds; commit dates from `commits/<branch>.atom` feeds; Docker numbers from `hub.docker.com/v2/repositories/...`; GitLab data from `gitlab.com/api/v4/...`. WebFetch summarises pages with a small model, so exact figures were copied as returned and anything the summary could not confirm is marked.

### Sources that could not be read (hosts unreachable from this session)

Each of these failed with `getaddrinfo ENOTFOUND` (host not on the session's allowed network list). None was worked around; the affected claims are marked "unconfirmed" below or rest on source code instead.

| Host | What it would have given |
|---|---|
| `sabnzbd.org` | SABnzbd's official API wiki (the earlier note also could not read it) |
| `nzbget.com`, `nzbget.net` | NZBGet's official docs; the archived upstream wiki says its docs "moved to nzbget.net" |
| `deluge.readthedocs.io` | Deluge's rendered API reference (its source `.rst` files are only autodoc stubs, so method docs were read from the Python docstrings instead) |
| `aria2.github.io` | aria2's rendered manual (the `.rst` source was read instead, but the fetch was cut off at 100,000 of 157,199 characters, so part of the RPC section was not read) |
| `newznab.readthedocs.io` | Newznab's own docs (the earlier note also could not read it; the Torznab repo mirror was used) |
| `global.download.synology.com` | Synology's Download Station Web API PDF |
| `wiki.servarr.com`, `prowlarr.com` | Rendered Servarr wiki and Prowlarr site (the wiki's Markdown source on `raw.githubusercontent.com` was read instead) |
| `lazylibrarian.gitlab.io` | LazyLibrarian's docs |
| `store.elfhosted.com` | A hosting provider's blog post on Chaptarr and Readarr successors (secondary source anyway) |
| `fleet.linuxserver.io` | LinuxServer.io image statistics (Docker Hub API used instead) |
| `api.github.com` | HTTP 403, see above |

One further search-engine call (WebSearch) was used only to discover the repository names of Chaptarr and Bindery, which are not in the earlier note or the ticket; nothing from the search snippets is cited as evidence, and every Chaptarr and Bindery fact below comes from the project's own repository.

---

## 2. Corrections and additions to the earlier note (ticket #17)

| # | Earlier note said | What this pass found |
|---|---|---|
| 1 | NZBGet read from `nzbget/nzbget`, version `21.2-testing` | That repository was **archived by its owner on 2022-11-18** (repository page). Its last release is `21.2-testing-r2333` on 2021-10-01 and last commit 2021-09-30. The active line is the fork **`nzbgetcom/nzbget`** ("The nzbget.com project continues where the original left off", README), latest release v26.3 (27 Aug 2026 on the releases page; the feed shows a later "updated" stamp of 2026-10-09) plus a rolling `testing` build of 2026-11-27. Section 3.2 re-reads the API from the fork's docs |
| 2 | NZBGet Add account may call only `append` and `version` (from source) | The fork's API reference says the Add account can call `append`, `appendurl` and `version`. The same reference has no page for `appendurl`; unconfirmed whether it is a separate method |
| 3 | NZBGet recovery command `HistoryRetryFailed` (from source) | The fork's `editqueue` page lists `HistoryReturn`, `HistoryRedownload`, `HistoryProcess` as the retry-like commands and no `HistoryRetryFailed`. Unconfirmed whether the command still exists |
| 4 | qBittorrent `torrents/add` documents no hash in its reply (gap 6) | **Closed.** From WebAPI 2.14.0 the reply is JSON with `success_count`, `pending_count`, `failure_count` and `added_torrent_ids`. Section 3.3 has the details and what stays unreachable |
| 5 | SABnzbd read at `5.2.0RC3` | Still the current pre-release (2026-11-27); stable is 5.1.3 (2026-09-08). The 5.2.0 notes say fields `completeness`, `meta`, `series`, `id`, `script_log` were removed from the `history` response. The fields the earlier note relied on (`nzo_id`, `status`, `storage`, `fail_message`) are not in that list |
| 6 | Prowlarr's own API not read | The OpenAPI document was read (section 3.8) |
| 7 | Gap 7 (stalled torrents) | Partly closed: what qBittorrent, Transmission, Deluge, rTorrent and aria2 expose is in the per-client sections, and how Sonarr and Bindery interpret it is in section 5 |

---

## 3. Per-option findings

Common reference for how the arr apps use a client (carried from the earlier note, confirmed again in `sonarr/settings.md`): the app tags a download with a category, polls the client's API for that category, reads the final path from the client, and imports. Download-client support lists below come from the Servarr wiki `supported.md` pages (Sonarr, Radarr, Lidarr, Readarr) and from the folder `src/NzbDrone.Core/Download/Clients` in each app's repository.

### 3.1 SABnzbd (Usenet)

- **Popularity and maintenance.** 3.2k stars (https://github.com/sabnzbd/sabnzbd). Active: 5.2.0RC3 on 2026-11-27, RC2 2026-11-13, RC1 2026-11-09, Beta2 2026-10-06, 5.1.3 2026-09-08 (https://github.com/sabnzbd/sabnzbd/releases.atom). `linuxserver/sabnzbd`: 721.9M pulls (https://hub.docker.com/v2/repositories/linuxserver/sabnzbd/). Licence GPL-2.0. The Servarr wiki calls it "one of the most widely used Usenet downloaders" (Lidarr `supported.md`).
- **Documented API and stability.** The official wiki was unreachable. The API was read from source (`sabnzbd/api.py`, https://raw.githubusercontent.com/sabnzbd/sabnzbd/develop/sabnzbd/api.py; details in the earlier note section 3.1). Handlers are keyed `(mode, name)`; the mode list includes `addurl`, `addfile`, `addlocalfile`, `queue`, `history`, `retry`, `retry_all`, `version`, `auth`, `get_cats`, `watched_now`, `sessions`. API changes between releases are small and announced in release notes: 5.2.0 removed five unused `history` fields and moved `script_log` to a `scriptlog` call; Python 3.10 support ends in 5.3 (https://raw.githubusercontent.com/sabnzbd/sabnzbd/develop/README.mkd). Sonarr accepts any SABnzbd 1.x or newer and 0.7+ (Sonarr `Sabnzbd.cs`), which suggests the core calls have been stable for a long time (inference from Sonarr's minimum version).
- **Authentication.** API key (full access) and a separate NZB key (add-only, level-1 calls: `addurl`, `addfile`, `addlocalfile`, `version`, `auth`); constant-time comparison (earlier note). 5.2.0 adds an active-sessions view and restricts proxied requests to `xff_trusted_hosts` (release notes).
- **Who supports it.** Sonarr, Radarr, Lidarr, Readarr (Servarr wiki); Chaptarr and Bookshelf (client folder `Sabnzbd`); Bindery (README); LazyLibrarian (GitLab README); Prowlarr's own download-client folder.
- **Lifecycle.**

| Need | What SABnzbd gives | Source |
|---|---|---|
| Handle | `nzo_ids` returned by `addurl`/`addfile`; kept for "compatibility with other add-methods" | `api.py` |
| Progress | `mode=queue` slots: `percentage`, `mbleft`, `timeleft`, `status` | earlier note |
| Completion | `mode=history` slot `status: Completed` (post-processing states appear first) | earlier note |
| Final path | history `storage` (completed folder). Empty string while still in post-processing. Client-side path | `api.py`, earlier note |
| Explicit failure | history `status: Failed` plus `fail_message`; `failed_only` filter | earlier note |
| Stall detection | None: "the code has no stalled state". Queue statuses `Grabbing`, `Propagating`, `Fetching`, `Checking` exist. `mbmissing` is exposed | `api.py` |
| Removal | `mode=queue&name=delete&value=...&del_files=1`; `mode=history&name=delete` (archives by default; jobs in post-processing are always permanently deleted) | `api.py` |
| Seeding | Not applicable | |

- **Sonarr's reading of it** (https://raw.githubusercontent.com/Sonarr/Sonarr/develop/src/NzbDrone.Core/Download/Clients/Sabnzbd/Sabnzbd.cs): `Queued`/`Grabbing`/`Propagating` become Queued; history `Failed` becomes Failed (Warning only for the "unpack disk full" message); `Storage` is remapped and then walked upward to the folder whose name equals the job title; encryption is detected only from a queue-title prefix `ENCRYPTED /`; there is no stall detection.

### 3.2 NZBGet (Usenet)

- **Popularity and maintenance.**
  - Upstream `nzbget/nzbget`: 1.3k stars, **Retired** (archived 2022-11-18, last release 2021-10-01) (https://github.com/nzbget/nzbget; https://github.com/nzbget/nzbget/releases.atom). `linuxserver/nzbget`: 810.2M pulls, which says nothing about which line it packages (unconfirmed).
  - Fork `nzbgetcom/nzbget`: 801 stars, **Active**. Releases: v26.3 (27 Aug), v26.2 (18 Jun), v26.1 (7 Apr), v26.0 (2 Feb), v25.4 (9 Oct 2025); `testing` build 2026-11-27 (https://github.com/nzbgetcom/nzbget/releases). GPL-2.0. The README says it is a fork of hugbug's NZBGet and "continues where the original left off".
  - Servarr wiki: "Efficient, low-resource Usenet downloader", a common alternative to SABnzbd (Lidarr `supported.md`).
- **Documented API and stability.** The fork documents the API in its repository, `docs/api/API.md` and one page per method (https://raw.githubusercontent.com/nzbgetcom/nzbget/develop/docs/api/API.md). Transports: XML-RPC, JSON-RPC, JSON-P-RPC, "identical methods". "Covers NZBGet 13.0 and later." Testing builds "may include methods or fields not yet documented, and those may change before stable release." JSON-RPC takes positional parameters only and all are mandatory. Changes since v25 are additive (v25.3 added `AutoCategory` to `append`; v26.3 only "Fixed JSON-RPC param reader") (https://raw.githubusercontent.com/nzbgetcom/nzbget/develop/ChangeLog.md; only the first 100,000 of 222,963 characters read).
  - **Observation:** because JSON-RPC parameters are positional and mandatory, the `append` signature differs by version (10 parameters before `AutoCategory`, 11 after; the docs' own Python example passes 10 although the signature lists 11, `APPEND.md`). A client has to know the daemon version.
  - v27 will require C++20 and newer OS baselines; v26.3 is the last release for MIPS, PowerPC e500 and macOS below 12 (ChangeLog).
- **Authentication.** Control account (full), Restricted account (v15.0: reads queue and history, controls downloads, `faultCode 401` for admin-only methods), Add account (v15.0: `append`, `appendurl`, `version` only). Credentials by HTTP Basic, URL path segment, or `X-Authorization`/`Authorization` header; Basic is unencrypted unless TLS is used (`API.md`).
- **Who supports it.** Sonarr, Radarr, Lidarr, Readarr (Servarr wiki); Chaptarr, Bookshelf (client folder `Nzbget`); Bindery (README); LazyLibrarian (README). Sonarr requires NZBGet 12.0+ (`Nzbget.cs`).
- **Lifecycle** (from the fork's docs unless noted):

| Need | What NZBGet gives |
|---|---|
| Handle | `append` returns a positive integer `NZBID`; "Current version uses only error code `0`" for failure (`APPEND.md`). When `Content` is a URL the item is `Kind=URL` until fetched; the docs do not say whether the `NZBID` survives the URL fetch (unconfirmed) |
| Progress | `listgroups`: `RemainingSizeMB`, `DownloadedSizeMB`, `FileSizeMB`, `Health`, article counters; `Status` of `QUEUED`, `PAUSED`, `DOWNLOADING`, `FETCHING`, then post-processing stages (`LISTGROUPS.md`) |
| Completion | `history` `Status` of `SUCCESS/*` (`HISTORY.md`) |
| Final path | `history`: `DestDir` ("Destination directory for output files") and `FinalDir` ("Final destination, if set by a post-processing script"). Sonarr uses `FinalDir` and falls back to `DestDir`. Client-side paths |
| Explicit failure | `FAILURE/PAR`, `/UNPACK`, `/MOVE`, `/SCAN`, `/BAD`, `/HEALTH`; URL jobs `FAILURE/FETCH`; `WARNING/*` for partial problems. Status values are version-tagged in the docs (some from v15/v16) |
| Stall detection | None documented. `Health` vs `CriticalHealth`, article failure counters and the `HealthCheck` option are the closest signals |
| Removal | `editqueue`: `GroupDelete` (to history), `GroupFinalDelete` (not to history), `HistoryDelete` (hide), `HistoryFinalDelete` (`EDITQUEUE.md`) |
| Seeding | Not applicable |

- **Sonarr's reading of it** (https://raw.githubusercontent.com/Sonarr/Sonarr/develop/src/NzbDrone.Core/Download/Clients/Nzbget/Nzbget.cs): failure is inferred from par, unpack, script and delete statuses rather than `Status` alone; `MANUAL` deletes are skipped unless marked bad.
- **Unconfirmed:** whether the arr apps' NZBGet clients are tested against the fork; the fork's changelog (first 100,000 characters) mentions no Sonarr/Radarr compatibility statement.

### 3.3 qBittorrent (torrent)

- **Popularity and maintenance.** 42.2k stars (https://github.com/qbittorrent/qBittorrent). Active: v5.3.1 2026-11-24, v5.3.0 2026-10-20, v5.2.4 2026-09-28 (https://github.com/qbittorrent/qBittorrent/releases.atom). `linuxserver/qbittorrent`: 349.9M pulls. The Servarr wiki calls it "Widely recommended as the default choice" and says most users choose it over uTorrent (Lidarr and Sonarr `supported.md`). GPL-2.0 and GPL-3.0 files.
- **Documented API and stability.** Official wiki "WebUI API (qBittorrent 5.0)" (applies to v5.0+) plus a per-version changelog, `WebAPI_Changelog.md` (https://raw.githubusercontent.com/qbittorrent/qBittorrent/master/WebAPI_Changelog.md), now at WebAPI 2.17.0. The API is versioned (`app/webapiVersion`), changes are announced per version, and there have been breaking removals: 2.16.0 removed the `skip_checking` parameter of `torrents/add` (replaced by `seedMode`) and removed `export_dir`/`export_dir_fin` preferences. The pause-to-stop rename shows in Sonarr's version gate: "stopped" instead of "paused" for WebAPI >= 2.11.0 (Sonarr `QBittorrentProxyV2.cs`). The wiki and changelog disagree on one date range: the wiki ties the new `torrents/add` return codes to qBittorrent v5.2.0, the changelog ties the same change to WebAPI 2.14.0; the app-version to API-version mapping is not stated on either page (unconfirmed).
- **Authentication.** Cookie session from `auth/login`, or (v5.2.0 / WebAPI 2.14.1) a stateless Bearer API key, rotated and deleted through `app/rotateAPIKey` and `app/deleteAPIKey`. WebAPI 2.17.0 makes an invalid key return 401 with `WWW-Authenticate: Bearer` (earlier it was 403 or 404). The `Referer`/`Origin` header must match `Host` for cookie auth (earlier note).
- **Who supports it.** Sonarr, Radarr, Lidarr, Readarr; Chaptarr, Bookshelf; Bindery (cookie auth only, per its client code); LazyLibrarian (`qbittorrent.py` in the repo tree, README).
- **Hash discovery (gap closed).** The source of `addAction` (https://raw.githubusercontent.com/qbittorrent/qBittorrent/master/src/webui/api/torrentscontroller.cpp) returns `success_count`, `failure_count`, `pending_count` and `added_torrent_ids`:
  - Magnets and uploaded `.torrent` files get their ID immediately (`infoHash.toTorrentID()`: the v1 info-hash for v1 torrents, a truncated v2 hash for v2 and hybrid torrents, per comments in the source) and appear in `added_torrent_ids`.
  - A source with no valid info-hash yet (an HTTP URL to a `.torrent` file, a search-plugin download) is counted in `pending_count`, is **not** in `added_torrent_ids`, and its outcome is not reported by this response.
  - The HTTP status is 202 when anything is pending, 409 when nothing was added and nothing is pending (changelog 2.14.0).
  - Before WebAPI 2.14.0 the reply carries no ID at all, so a caller must compute the hash itself.
  - How the apps cope: Sonarr passes in a hash it computed itself (base class, not read here) and then polls `torrents/properties` up to 10 times at 100 ms; it does not read `added_torrent_ids` (https://raw.githubusercontent.com/Sonarr/Sonarr/develop/src/NzbDrone.Core/Download/Clients/QBittorrent/QBittorrent.cs, `QBittorrentProxyV2.cs`). Bindery tries, in order, `added_torrent_ids[0]`, the `btih` in the magnet, then polls the torrent list matching (a) the SHA-1 info-hash computed from the uploaded file, (b) a unique marker tag it sent with the add (`bindery-add-<random>`, deleted afterwards), (c) a before/after snapshot diff, accepted only if exactly one new torrent appears (https://raw.githubusercontent.com/vavallee/bindery/main/internal/downloader/qbittorrent/client.go).
- **Lifecycle.**

| Need | What qBittorrent gives |
|---|---|
| Handle | `hash` (torrent ID), from `added_torrent_ids` (WebAPI 2.14.0+), the magnet, or a locally computed info-hash. Pending adds need a tag or snapshot fallback |
| Progress | `torrents/info`: `progress`, `state`, `dlspeed`, `eta`, `amount_left`; `sync/maindata?rid=` for deltas (earlier note) |
| Completion | `progress` = 1 and a `*UP` state; `completion_on`. Seeding then continues until limits (earlier note) |
| Final path | `content_path` and `save_path`; Sonarr prefers `root_path` when WebAPI >= 2.11.2 and falls back to `content_path` if it differs from `save_path`, else warns (Sonarr `QBittorrent.cs`). `root_path` is not in the wiki field list read in the earlier note (unconfirmed in docs). Client-side paths; `moving` state during relocation |
| Explicit failure | No failure history. States `error` and `missingFiles`; from WebAPI 2.17.0 an `error` string field explains an error state (changelog). Sonarr maps `error` to Warning on purpose ("a warning keeps failed-download handling from triggering") |
| Stall detection | State `stalledDL` ("Torrent is being downloaded, but no connection were made"), `metaDL`; filters `stalled`, `stalled_downloading`, `stalled_uploading`. No timeout or automatic action documented. Fields for a caller's own rule: `last_activity`, `added_on`, `seen_complete`, `availability`, `num_seeds`, `progress`. Sonarr maps `stalledDL` to Warning; Bindery treats `stalledDL` as client-reported and adds its own "no metadata" inference with an age gate (section 5) |
| Removal | Sonarr calls `RemoveTorrent(hash, deleteData)` (`QBittorrentProxyV2.cs`); the endpoint's parameters were not read in the wiki in this pass (unconfirmed in docs) |
| Seeding | Per-torrent `ratioLimit`, `seedingTimeLimit` (minutes) on add; categories can carry `ratioLimit`, `seedingTimeLimit`, `inactiveSeedingTimeLimit`, `shareLimitsMode` and `shareLimitAction` (`Stop`, `Remove`, `RemoveWithContent`, `EnableSuperSeeding`) from WebAPI 2.16.2; `torrents/setShareLimits` requires `shareLimitsMode` from 2.15.3. Sonarr only removes when state is `pausedUP`/`stoppedUP` and a limit is reached |

### 3.4 Deluge (torrent)

- **Popularity and maintenance.** 1.8k stars (https://github.com/deluge-torrent/deluge). **Slow:** latest release 2.2.0 on 2025-04-28 (19 months before the as-of date), a 2.2.1.dev0 tag on 2025-08-17, but commits on `develop` as late as 2026-11-22 (https://github.com/deluge-torrent/deluge/releases.atom; https://github.com/deluge-torrent/deluge/commits/develop.atom). `linuxserver/deluge`: 333.4M pulls. Licence not named on the page (unconfirmed).
- **Documented API and stability.** Two interfaces. (a) The daemon protocol, DelugeRPC: "All messages are zlib compressed with rencode encoded strings"; request, response, error and event messages (https://raw.githubusercontent.com/deluge-torrent/deluge/develop/docs/source/reference/rpc.rst). No TLS statement on the page. (b) The Web JSON-RPC at `/json`, "follows the JSON-RPC v1 specification" (`webapi.rst`). Both reference pages are stubs that pull method docs from Python docstrings; the rendered docs were unreachable, so the method list was read from `deluge/core/core.py` and `deluge/ui/web/json_api.py`. No stability or deprecation statement was found on either page.
- **Authentication (Web JSON-RPC).** `auth.login` takes a single shared password (salted SHA-1 compared to config; no username), sets a `_session_id` cookie, always grants admin level (`deluge/ui/web/auth.py`). Daemon RPC user accounts were not read (unconfirmed).
- **Who supports it.** Sonarr, Radarr, Lidarr, Readarr; Chaptarr, Bookshelf; Bindery; LazyLibrarian. Flood marks Deluge support "experimental" (https://github.com/jesec/flood).
- **Lifecycle** (from `core.py` and `torrent.py` source):

| Need | What Deluge gives |
|---|---|
| Handle | `add_torrent_magnet` returns the torrent ID (`str`); `add_torrent_file` returns "The torrent_id or None"; `add_torrent_url` returns a Deferred of the ID or None. The ID is the info-hash (Sonarr uses it as the hash, uppercased) |
| Progress | `get_torrent_status(id, keys)`: `progress`, `total_done`, `total_remaining`, `eta`, `download_payload_rate` |
| Completion | `is_finished`, `is_seed`, `completed_time`, `state` |
| Final path | `download_location` (`save_path` is a deprecated alias); `move_completed` and `move_completed_path` when a move is configured. Sonarr picks among a configured completed dir, a download dir, a Label plugin move path, the global move path, else `download_location` |
| Explicit failure | `state` of `Error` plus a `message` key. No failure history |
| Stall detection | No stalled state. Keys for a caller's own rule: `time_since_transfer`, `last_seen_complete`, `time_since_download`, `num_seeds` (there is no `availability` key). Sonarr: a stalled torrent "falls through" to Downloading |
| Removal | `remove_torrent(torrent_id, remove_data)`; `remove_torrents` returns per-ID errors |
| Seeding | `stop_at_ratio`, `stop_ratio`, `remove_at_ratio`, `seeding_time`, `is_auto_managed`. Categories need the **Label plugin**: Sonarr checks for `label.*` methods and fails the test if the plugin is inactive |

### 3.5 Transmission (torrent)

- **Popularity and maintenance.** 15.5k stars (https://github.com/transmission/transmission). Active: 4.1.4 2026-10-24, 4.1.3 2026-06-30, 4.1.2 2026-06-02, 4.1.1 2026-02-20, 4.1.0 2026-02-15 (https://github.com/transmission/transmission/releases.atom). `linuxserver/transmission`: 538.9M pulls. The Servarr wiki: "popular on Linux and NAS devices" (Lidarr `supported.md`).
- **Documented API and stability.** `docs/rpc-spec.md` in the repository (https://github.com/transmission/transmission/blob/main/docs/rpc-spec.md). **Breaking transition in progress:** Transmission 4.1.0 (`rpc_version_semver` 6.0.0) "added support for the JSON-RPC 2.0 protocol and converted all RPC strings to snake_case". The old kebab-case and camelCase protocol "still works in Transmission 4 but is deprecated and will be removed." `rpc_version` and `rpc_version_minimum` are deprecated in favour of `rpc_version_semver`. **Observation:** Sonarr's current proxy still speaks the legacy dialect (`torrent-add`, `torrent-get`, `hashString`; https://raw.githubusercontent.com/Sonarr/Sonarr/develop/src/NzbDrone.Core/Download/Clients/Transmission/TransmissionProxy.cs), so the arr family had not moved at the time of reading. Bindery was not checked for dialect (unconfirmed).
- **Authentication.** Optional HTTP Basic, plus an `X-Transmission-Session-Id` handshake: a wrong or missing ID gets HTTP 409 with the right ID, and the caller resends. From rpc_version_semver 6.0.0 the 409 also carries `X-Transmission-Rpc-Version`.
- **Who supports it.** Sonarr, Radarr, Lidarr, Readarr; Chaptarr, Bookshelf; Bindery; LazyLibrarian.
- **Lifecycle** (spec):

| Need | What Transmission gives |
|---|---|
| Handle | `torrent_add` returns `torrent_added` `{id, name, hash_string}`, or `torrent_duplicate` in the same shape with `result` still `success`. The numeric `id` is session-scoped: Bindery's code notes ids "are renumbered on every daemon restart" and refuses to remove by numeric id; the hash is the stable handle |
| Progress | `percent_done`, `status` (0 stopped, 1 queued to verify, 2 verifying, 3 queued to download, 4 downloading, 5 queued to seed, 6 seeding) |
| Completion | `left_until_done` = 0 with status stopped or seeding; `is_finished`; `done_date` |
| Final path | `download_dir` plus the torrent `name` (Sonarr replaces `:` with `_`); `files[].name`. Client-side paths |
| Explicit failure | `error` (number) and `error_string`. Sonarr treats a non-empty error string as Warning. Bindery treats "stopped plus error string" as client-reported failure |
| Stall detection | `is_stalled` (boolean) and `eta_idle` are listed in the spec. The Sonarr and Bindery code read does not reference `is_stalled`; what it means in practice is not defined on the page (unconfirmed) |
| Removal | `torrent_remove` with `ids` and `delete_local_data` (default false) |
| Seeding | `seed_ratio_limit`/`seed_ratio_mode`, `seed_idle_limit`/`seed_idle_mode` (minutes of inactivity, not total seeding time), `honors_session_limits`. Sonarr's code comment: Transmission "lacks a seed-time limit", so the idle limit is used |
| Categories | Transmission 4+ `labels`; older versions fall back to a category sub-folder (Sonarr `TransmissionBase.cs`); Sonarr refuses to combine a category and a directory without label support |

### 3.6 rTorrent and ruTorrent (torrent)

- **Popularity and maintenance.**
  - rTorrent: 4.9k stars, Active: 0.16.29 on 2026-11-26, then 0.16.28 (2026-11-11), 0.16.27 (2026-10-28), 0.16.26, 0.16.25, 0.16.24 (2026-09-22); commits through 2026-11-30 (https://github.com/rakshasa/rtorrent/releases.atom). GPL-2.0. Docker: `crazymax/rtorrent-rutorrent` 4.4M pulls; the `linuxserver/rutorrent` image (154.4M pulls) is marked **DEPRECATED** in favour of crazymax's (Docker Hub `full_description`).
  - ruTorrent: 2.2k stars, Active: v5.3.27 on 2026-11-27, with a release every few days (https://github.com/Novik/ruTorrent/releases.atom). GPL-3.0.
  - Flood (a web UI for rTorrent, qBittorrent, Transmission and Deluge): 2.9k stars, Active: v4.16.4 2026-11-01; `jesec/rtorrent-flood` 0.7M pulls (https://github.com/jesec/flood).
- **Documented API and stability.** XML-RPC over SCGI, documented on the rTorrent wiki "RPC Setup XMLRPC" (https://github.com/rakshasa/rtorrent/wiki/RPC-Setup-XMLRPC): rTorrent must be built `--with-xmlrpc-c` (1.00+; 1.07+ for 64-bit integers); expose it on a Unix socket or `127.0.0.1` port and put a web server in front; `system.listMethods` lists commands; "All commands require a target argument, even if it is an empty string." The wiki has a page "RPC Migration 0.9", i.e. command names changed once across the 0.9 line. The README is silent on RPC. The full command reference page did not load, so command names below come from the arr and Bindery code that calls them (unconfirmed against the wiki). No JSON-RPC page was found in the visible wiki titles (the page list was truncated: 15 of 43 shown), so JSON-RPC support is unconfirmed.
- **Authentication.** None in rTorrent itself. The wiki says exposing the API "is like exposing a system shell" (code execution as the rTorrent user) and tells the operator to add authentication in the web server; "most clients only support basic auth". ruTorrent's wiki home: "Currently ruTorrent does not have any sort of authentication" and defers to the web server. An rTorrent client therefore speaks to either a raw SCGI socket or an authenticated HTTP endpoint (`/RPC2` or ruTorrent's `httprpc` plugin); Bindery lists "XML-RPC over HTTP or SCGI".
- **Who supports it.** Sonarr, Radarr, Lidarr, Readarr (as rTorrent; ruTorrent is a front end, not a separate client in their lists); Chaptarr, Bookshelf; Bindery ("rTorrent or ruTorrent"); LazyLibrarian (`rtorrent.py`).
- **Lifecycle** (from Sonarr `RTorrent.cs` and Bindery; the proxy files were not read):

| Need | What rTorrent gives |
|---|---|
| Handle | The info-hash, computed by the caller: both Sonarr and Bindery poll for the hash after the add (Sonarr: up to 10 tries at 500 ms; for a `.torrent` file a missing hash is an error, for a magnet only a warning) |
| Progress | Items carry total size, ratio (in thousandths), finished time, path, message (Sonarr). Sonarr reports Completed / Downloading / Paused only |
| Completion | `IsFinished` |
| Final path | Item `Path`, remapped; Sonarr skips torrents whose path is empty or starts with `.` |
| Explicit failure | A per-torrent message string (Bindery: "rTorrent has no stall state. d.message is its per-torrent error"). Sonarr's client has no Warning or Failed mapping at all |
| Stall detection | No stall state (Bindery comment). Bindery's rule: non-empty message on an incomplete torrent counts as client-reported |
| Removal | Sonarr deletes data itself (`DeleteItemData`) and then removes the torrent via the proxy |
| Seeding | The Servarr compatibility table marks rTorrent as supporting seed ratio and time; Sonarr itself decides removal by comparing `Ratio` and `FinishedTime` to its seed configuration |
| Categories | A label on the torrent plus an "imported" view for post-import state (Sonarr) |

### 3.7 aria2 (multi-protocol, includes BitTorrent)

- **Popularity and maintenance.** 43.7k stars (https://github.com/aria2/aria2). **Slow:** latest release 1.37.0 on 2023-11-15 (about 36 months old), earlier releases 2021-08, 2019-10, 2018-05; recent commits are small (2026-06-22 and 2026-06-25 CI bumps, 2026-05-15 a TLS validation merge) (https://github.com/aria2/aria2/releases.atom, https://github.com/aria2/aria2/commits/master.atom). GPL-2.0. `p3terx/aria2-pro`: 11.8M pulls. Under the cut-offs above it is Slow, close to Retired.
- **Documented API and stability.** The manual's RPC section (`doc/manual-src/en/aria2c.rst`, https://raw.githubusercontent.com/aria2/aria2/master/doc/manual-src/en/aria2c.rst): JSON-RPC 2.0 and XML-RPC over HTTP (`/jsonrpc`, `/rpc`), JSON-RPC over WebSocket adds server-initiated notifications. "The JSON-RPC interface does not support notifications over HTTP." JSON-RPC "does not support floating-point numbers". Read only to character 100,000 of 157,199, so `tellStatus` fields beyond `errorCode` and the notification list were not read.
- **Authentication.** `--rpc-secret` token passed as the first parameter `token:...`; `--rpc-user`/`--rpc-passwd` are deprecated. `system.listMethods` and `system.listNotifications` need no token.
- **Who supports it.** Sonarr, Radarr, Lidarr, Readarr (the Servarr wiki does not classify it as usenet or torrent); Chaptarr, Bookshelf. Not in Bindery's list. LazyLibrarian: no aria2 file among the integration files found in its repository tree (unconfirmed, the file list was filtered).
- **Lifecycle:**

| Need | What aria2 gives |
|---|---|
| Handle | A **GID** (16-hex string) from `aria2.addUri`/`addTorrent`, not the info-hash. Sonarr polls up to 10 times at 500 ms to learn the info-hash from the GID, and still returns the hash if it never matches (Sonarr `Aria2.cs`) |
| Progress | `aria2.tellStatus`: `status` (`active`, `waiting`, `paused`, `error`, `complete`, `removed`), `totalLength`, `completedLength`, `downloadSpeed` |
| Completion | `complete`; Sonarr treats `active` with `completedLength == totalLength` as completed (seeding) |
| Final path | `dir` option plus file paths; Sonarr uses the single file path or the longest common path |
| Explicit failure | `status: error` (with `errorCode`; `errorMessage` not read); Sonarr maps error to Failed |
| Stall detection | None found in the part read |
| Removal | `aria2.remove`, `aria2.forceRemove`. Sonarr: "Aria2 doesn't support file deletion", so the app deletes files itself |
| Seeding | Options `--seed-ratio` (default 1.0) and `--seed-time` (minutes); `--seed-time=0` disables seeding. The Servarr compatibility table: ratio supported, time not |

### 3.8 Synology Download Station and other NAS download managers

- **Popularity and maintenance.** Closed-source Synology package; no star, release or commit data exist for it, and the official API document (a PDF on Synology's host) was unreachable. No popularity evidence was gathered.
- **Documented API and stability.** Unconfirmed from first-party docs. What is known comes from how Sonarr uses it (https://github.com/Sonarr/Sonarr/tree/develop/src/NzbDrone.Core/Download/Clients/DownloadStation): separate usenet and torrent clients over one NAS API (`TorrentDownloadStation.cs`, `UsenetDownloadStation.cs`), a `DownloadStation2Task.cs` alongside `DownloadStationTask.cs` (suggests two task APIs; unconfirmed), a requirement for API version 2, and a `SharedFolderResolver` that asks the NAS for each shared folder's physical path (cached for one hour).
- **Authentication.** Not read.
- **Who supports it.** Sonarr, Radarr, Lidarr, Readarr (listed twice: torrent and usenet); Chaptarr, Bookshelf (folder `DownloadStation`); LazyLibrarian (`synology.py`, README "Synology DownloadStation" for usenet and torrent). Not in Bindery.
- **Lifecycle** (only as seen through Sonarr `TorrentDownloadStation.cs`):

| Need | What Sonarr can get |
|---|---|
| Handle | The Download Station task ID, prefixed with a hash of the NAS serial number. **Not** the info-hash: the hash parameter passed to the add methods is unused. After adding, Sonarr finds the new task by matching `Additional.Detail["uri"]` to the magnet or file name |
| Progress, completion | `Waiting`/`Unknown` queued; `Finished`, `Seeding` completed; `Paused`; `Error` failed; otherwise downloading |
| Final path | Task `destination` as a shared-folder path, resolved to a physical path through a File Station call, then remapped. Only set when status is Completed or Failed |
| Explicit failure | `Error` status with `StatusExtra["error_detail"]` |
| Stall detection | None in the code |
| Removal | Remove task; data removal done by the app first |
| Seeding | None. The Servarr compatibility table marks Download Station unsupported for both ratio and time; Sonarr only reports `uploaded / downloaded` |

- **Other NAS managers** (QNAP Download Station, Asustor, Unraid or TrueNAS plugins): none appears in the Servarr `supported.md` pages, in Sonarr's client folder, or in the Bindery and LazyLibrarian lists. No evidence of support was found; nothing further was researched.

### 3.9 Indexer interfaces: Newznab and Torznab (protocols)

- **Status of the specifications.** Newznab's own docs were unreachable. The Torznab specification (1.3 draft and revisions 1.0-1.4) and a mirror of the Newznab API document live in `torznab/torznab.github.io`: 5 stars, 4 commits, contents `spec-1.3-draft/` (https://github.com/torznab/torznab.github.io; commit dates not shown). The spec is a draft and no maintained project is behind it. This describes a de facto convention, not a governed standard (observation). Details (caps, `t=search|tvsearch|movie|music|book`, release attributes, error codes returned with HTTP 200) are in the earlier note section 1, which was read from this repository.
- **Adoption evidence.** The Servarr wiki lists Newznab as "a standardized API used by many usenet indexing sites" for Sonarr, Radarr, Lidarr and Readarr, and Torznab as "primarily only supported by" Prowlarr and Jackett. Bindery: "Newznab and Torznab indexers queried in parallel" (README). Prowlarr: "any Newznab compatible indexer via Generic Newznab", "any Torznab compatible tracker via Generic Torznab" (README). NZBHydra2 consumes and serves both (section 3.12).
- **Authentication.** `apikey` query parameter (earlier note); Prowlarr also accepts `X-Api-Key` as a header.
- **Support among book-focused apps.** Readarr's Servarr page lists Newznab and Torznab; Bindery lists both; LazyLibrarian's README (GitLab) does not name them, and its repository file list was filtered, so Newznab/Torznab support there is unconfirmed from first-party text (it is a Prowlarr sync target, section 3.10). Chaptarr's README says only "Works with the usual *arr-family download clients and indexer protocols."
- **Book-specific caveat (from the earlier note, still open):** the attribute set has `booktitle`, `author`, `publisher`, `publishdate`, `pages`, `coverurl` but nothing for format, ISBN or narrator; whether `t=book` is offered is per indexer through `caps`.

### 3.10 Prowlarr (indexer manager)

- **Popularity and maintenance.** 7.7k stars; GPL-3.0 (https://github.com/Prowlarr/Prowlarr). Active: 3.1.0.5799 (Latest) 2026-11-23, 3.0.2.5780 2026-11-16, 3.0.2.5777 (pre-release), 3.0.1.5752 (pre-release) 2026-11-08, 3.0.0.5737 (pre-release) 2026-11-02 (https://github.com/Prowlarr/Prowlarr/releases.atom). Version 3.0.0 appeared on 2026-11-02 and 3.1.0 on 2026-11-23 (observation; what changed between 2.x and 3.x was not examined). `linuxserver/prowlarr`: 46.8M pulls.
- **Documented API and stability.** OpenAPI document `src/Prowlarr.Api.V1/openapi.json`, `info.version` 1.0.0, path prefix `/api/v1` (https://raw.githubusercontent.com/Prowlarr/Prowlarr/develop/src/Prowlarr.Api.V1/openapi.json; read to 145,360 characters in two reads). Paths include `/api/v1/search` (GET, POST), `/api/v1/search/bulk`, `/api/v1/indexer*`, `/api/v1/downloadclient*`, `/api/v1/applications*`, `/api/v1/indexerstats`. `ReleaseResource` has `guid`, `indexerId`, `indexer`, `infoHash`, `magnetUrl`, `downloadUrl`, `protocol` (`usenet` or `torrent`), `seeders`, `leechers`, `grabs`, `size`, `categories`, `indexerFlags`, `downloadClientId`. Whether `POST /api/v1/search` is the "push to download client" call was not confirmed from the schema read.
- **Per-indexer Newznab/Torznab endpoint:** `http://{host}:{port}/{baseurl}/{indexerid}/api?t=search&q=...&apikey=...` and no aggregate endpoint ("An aggregate multi-indexer endpoint will not be added"); also `/api/v1/search` with `type=book` and `indexerIds` (`-1` all usenet, `-2` all torrents) (earlier note section 2).
- **Authentication.** API key via `X-Api-Key` header or `apikey` query parameter (OpenAPI `securitySchemes`); UI auth Forms, External or None, Basic removed in v2.0.0 (earlier note).
- **Catalogue.** About 660 indexer rows in `supported-indexers.md`: roughly 640 torrent (85 public, 63 semi-private, about 492 private) and 21 usenet (the summariser's manual count; treat as estimates). Book and audiobook indexers in it: MyAnonamouse, Bibliotik, ABtorrents, SAPIbr, LibraNet, BookTracker, EBookBay, Internet Archive, Periodical (magazines). AudioBookBay is not in this list (and the earlier note records that some book indexers asked Prowlarr not to access their API). Prowlarr README: 24 native Usenet indexers, over 500 trackers.
- **Application sync.** Prowlarr's `Applications` folder in code: LazyLibrarian, Lidarr, Mylar, Radarr, Readarr, Sonarr, Whisparr (https://github.com/Prowlarr/Prowlarr/tree/develop/src/NzbDrone.Core/Applications). Its README lists only Lidarr, Mylar3, Radarr, Readarr and Sonarr, so documentation lags the code. Bindery says Prowlarr "can sync its indexers into Bindery, with seed ratio and seed time per indexer". Whether Chaptarr and Bookshelf accept the Readarr application type is unconfirmed (both are Readarr forks; not tested in anything read).
- **Download clients.** Prowlarr has its own client implementations (16 folders, the same set as the arr apps minus RQBit and Tribler), used only for pushing releases from Prowlarr's own search; "Prowlarr does not sync Download Clients to the Applications" (`prowlarr/settings.md`).
- **Lifecycle:** not a download client; its role is indexing and release lookup. Operational points for a consumer: grab limits ("further queries will trigger an unhandled exception in *Arr Apps"), mandatory Redirect for Usenet indexers so the app fetches the NZB directly, Seed Ratio and Seed Time per indexer, Minimum Seeders (earlier note).

### 3.11 Jackett (indexer proxy for torrent trackers)

- **Popularity and maintenance.** 16.5k stars; GPL-2.0 (https://github.com/Jackett/Jackett). Active: builds published daily, v0.25.77 on 2026-12-02, v0.25.72 2026-12-01, down to v0.25.48 2026-11-27 (https://github.com/Jackett/Jackett/releases.atom). `linuxserver/jackett`: 1.58B pulls, the largest indexer-side number found, with the caveat above. The README lists about 600 trackers (roughly 95 public, 66 semi-private, 440 private by a manual count), some "no active maintainer".
- **Documented API.** "Implements the Torznab and TorrentPotato APIs" and "works as a proxy server that translates queries from applications"; endpoint `/api/v2.0/indexers/{indexer}/results/torznab` with `all` for the aggregate (limit of 1000 total results, loses per-indexer settings) and `apikey` as a query parameter (README; the exact path in the README was summarised, not quoted). The wiki page "Jackett API" only points back to the README's Torznab sections. Torrent only: no Newznab. Stability: no API versioning statement found; the Torznab spec (3.9) is the contract.
- **Authentication.** `apikey` query parameter.
- **Who supports it.** As a Torznab endpoint it works with every consumer of generic Torznab: Sonarr, Radarr, Lidarr, Readarr (Servarr wiki: Torznab "primarily only supported by Prowlarr and Jackett"), Bindery (Torznab). The README names Sonarr, Radarr, Lidarr and others. No book-app-specific Jackett integration was found; the generic path is enough (inference).
- **Book trackers in its list:** MyAnonamouse, Bibliotik (no active maintainer), BookTracker, AudioBook Bay, EBook Bay, EpubLibre (README).

### 3.12 NZBHydra2 (Usenet meta search, also a Newznab proxy)

- **Popularity and maintenance.** 1.8k stars (https://github.com/theotherp/nzbhydra2). Active: v9.4.0 2026-11-30, v9.3.4 2026-11-24, v9.3.3 2026-11-19, v9.3.2 2026-11-17, v9.3.1 2026-11-11, v9.3.0 2026-11-08 (https://github.com/theotherp/nzbhydra2/releases.atom). `linuxserver/nzbhydra2`: 168.5M pulls. The page sidebar says GPL-3.0 while the README says Apache 2.0; the page does not reconcile them (unconfirmed which applies). The repository's wiki home was last edited 2017, but the "External API" and "Torrents" pages exist and are readable.
- **Documented API.** Newznab-compatible `/api`, `/rss`, and `/torznab/api`; plus an `/externalapi/v1` for scripts; full reference in a Swagger UI served by each instance at `/swagger-ui/index.html` (wiki "External API, RSS and cached queries"). Adds an `indexers` parameter, always returns all Newznab attributes, `cachetime` caching. Authentication by `apikey` parameter. As a downstream, it searches Newznab indexers and Torznab endpoints; the wiki names **Jackett and Cardigann** for torrents and does not mention Prowlarr; torrent support is called "a bit experimental".
- **Torrent hand-off.** NZBHydra2 has no torrent client; its "blackhole" setting saves a clicked `.torrent` file into a folder for another program (wiki "Torrents").
- **Who supports it.** The README lists Sonarr, Radarr, NZBGet, SABnzbd, nzb360 and others (CouchPotato, Mylar, Sick Beard, Watcher). No book app is named. The Servarr wiki recommends "Prowlarr or NZBHydra2" to manage Newznab indexers. Because it exposes Newznab, any generic Newznab consumer, including Bindery, can use it (inference; no book-app-specific text found).

### 3.13 Blackhole (watched-folder hand-off)

Not a product; a mechanism. Evidence from Sonarr's implementation (https://github.com/Sonarr/Sonarr/tree/develop/src/NzbDrone.Core/Download/Clients/Blackhole) and its settings class:

- **Hand-off.** The app writes `{release title}.torrent` (or a `.magnet` text file if "Save Magnet Files" is enabled, otherwise magnets throw "Blackhole does not support magnet links") or `{release title}.nzb` into a configured folder. Another program (a client's own watch-folder feature) picks it up. On the receiving side NZBGet's `NzbDir` and SABnzbd's watched folder (an API mode `watched_now` exists) are such features (NZBGet's changelog 26.0 confirms archives dropped in `NzbDir` are auto-processed; SABnzbd's side not read in detail).
- **Lifecycle.**

| Need | What the blackhole gives |
|---|---|
| Handle | None: `AddFromNzbFile` and the torrent adds return `null`. The "download id" is later synthesised from the watch folder: folder name plus creation-time ticks, or file name plus last-write ticks. A renamed or recreated item is a new download (`ScanWatchFolder.cs`) |
| Progress | None. Binary: any locked file means Downloading; unchanged for a grace period (default 30 s) means Completed |
| Completion | Item in the **watch folder** unchanged and unlocked past the grace period. The watch folder is a separate configured folder, usually the client's output |
| Final path | The watch-folder item's own path |
| Explicit failure | None: "There is no failed status. Only Completed and Downloading are assigned." Items that disappear from the folder are dropped |
| Stall detection | None |
| Removal | Cannot remove without deleting data (`NotSupportedException` otherwise) |
| Seeding | None. The Servarr compatibility table marks Torrent Blackhole unsupported for ratio and time |

- **Who supports it.** Sonarr, Radarr, Lidarr, Readarr ("Use this if your torrent client doesn't have a direct API integration", Lidarr `supported.md`); Chaptarr, Bookshelf (folder `Blackhole`); LazyLibrarian ("saved in a black hole where your download client can pick it up", README). Bindery has no blackhole client (its only folder feature is a post-import drop folder for other tools); NZBHydra2 has a torrent blackhole folder.
- **Observation:** with a blackhole the library gets no signal from the client about the grab itself; everything it learns comes from the filesystem.

### 3.14 Other clients and managers seen

| Item | Evidence | Notes |
|---|---|---|
| uTorrent | Listed by Sonarr, Radarr, Lidarr, Readarr; LazyLibrarian | The Servarr wiki: "adware and formerly spyware, it is not recommended"; most users use qBittorrent |
| Vuze, Hadouken, NZBVortex (Mac-native), Pneumatic (NZB to watch folder, "primarily used with Kodi"), Freebox Download | Servarr wiki lists and client folders | No popularity evidence gathered |
| RQBit, Tribler | Present in Sonarr's `develop` client folder; absent from the Servarr `supported.md` pages and from Readarr, Chaptarr, Bookshelf | Not examined |
| Flood | Listed by the arr apps; 2.9k stars, Active (3.6) | A web UI in front of rTorrent, qBittorrent, Transmission, Deluge; its own API was not read |
| Soulseek via slskd | Bindery README, off by default, "interactive only, never automatic" | Out of scope; recorded only |

### 3.15 The book-focused apps themselves (context for "who supports what")

| App | State as of 2026-12-02 | Client support |
|---|---|---|
| Readarr | 3.5k stars, **archived 2025-06-27**, last release 0.4.18.2805 on 2025-06-15; the Servarr wiki says the project "has been retired", no official successor named (https://github.com/Readarr/Readarr, https://raw.githubusercontent.com/Servarr/Wiki/master/readarr.md). `linuxserver/readarr` last updated 2025-06-27 | 15 client folders: Aria2, Blackhole, Deluge, DownloadStation, Flood, Hadouken, NzbVortex, Nzbget, Pneumatic, QBittorrent, Sabnzbd, Transmission, Vuze, rTorrent, uTorrent |
| Chaptarr (https://github.com/Chaptarr/chaptarr) | 849 stars, GPL-3.0, "beta software", Docker only. Active: v0.9.1000 2026-11-18 (releases feed). `chaptarr/chaptarr` 1.2M pulls. A Readarr fork for ebooks and audiobooks in one instance; "not affiliated with the Servarr team"; own metadata pipeline | The same 15 client folders as Readarr; README: "Works with the usual *arr-family download clients and indexer protocols" |
| Bookshelf (https://github.com/pennydreadful/bookshelf) | 828 stars, "a revival of Readarr", Docker only (`ghcr.io/pennydreadful/bookshelf`), one format per instance. The releases feed and the tags page were both empty, and the README gives only "Copyright 2025-2026", so its latest release or commit date could not be found | The same 15 client folders; README names no client; native MyAnonaMouse support without Prowlarr |
| Bindery (https://github.com/vavallee/bindery) | 603 stars, MIT, own codebase. Active: v1.53.3 2026-11-28, v1.53.2 2026-11-25, v1.53.0 2026-11-21 (releases feed; the page itself shows no release) | SABnzbd, NZBGet, qBittorrent, Transmission, Deluge, rTorrent or ruTorrent (XML-RPC over HTTP or SCGI). Newznab and Torznab with Prowlarr sync. Re-reads clients' state: has a stall report and seeding limit tests in its source tree (`adapter_stall_test.go`, `adapter_seed_limits_test.go`) |
| LazyLibrarian (https://gitlab.com/LazyLibrarian/LazyLibrarian) | 400 stars (GitLab; the GitHub copy of 302 stars says "no longer maintained"), created 2018-11-10; **Active**: commits on 2026-12-02 (GitLab API). Ebooks, audiobooks, magazines | SABnzbd, NZBGet, Synology DownloadStation (usenet and torrent), Deluge, Transmission, uTorrent, qBittorrent, rTorrent, blackhole (GitLab README; matching `.py` files `qbittorrent.py`, `deluge.py`, `transmission.py`, `rtorrent.py`, `sabnzbd.py`, `nzbget.py`, `synology.py`, `utorrent.py`). Mylar3 and others were not examined |

Observation: Chaptarr, Bookshelf and Readarr share an identical client folder listing because they are one code lineage, so they count as one body of evidence for "supported by Readarr-derived apps", not three independent ones. Chaptarr and Bookshelf listings were from a truncated folder view ("View all files"), so the lists could be incomplete.

---

## 4. Popularity and maintenance comparison

| Option | Kind | Stars | Latest release or commit (as of 2026-12-02) | State | Docker pulls (lifetime, one publisher) |
|---|---|---|---|---|---|
| SABnzbd | Usenet client | 3.2k | 5.2.0RC3 2026-11-27 (stable 5.1.3 2026-09-08) | Active | 721.9M (`linuxserver`) |
| NZBGet (upstream) | Usenet client | 1.3k | 21.2-testing 2021-10-01 | Retired (archived 2022-11-18) | 810.2M (`linuxserver/nzbget`, line unconfirmed) |
| NZBGet (fork `nzbgetcom`) | Usenet client | 801 | v26.3 27 Aug 2026; testing 2026-11-27 | Active | not found |
| qBittorrent | Torrent client | 42.2k | v5.3.1 2026-11-24 | Active | 349.9M |
| Deluge | Torrent client | 1.8k | 2.2.0 2025-04-28; commits 2026-11-22 | Slow | 333.4M |
| Transmission | Torrent client | 15.5k | 4.1.4 2026-10-24 | Active | 538.9M |
| rTorrent | Torrent client | 4.9k | 0.16.29 2026-11-26 | Active | 4.4M (`crazymax`, with ruTorrent) |
| ruTorrent | rTorrent web UI | 2.2k | v5.3.27 2026-11-27 | Active | `linuxserver` image deprecated (154.4M) |
| Flood | Web UI for 4 clients | 2.9k | v4.16.4 2026-11-01 | Active | 0.7M |
| aria2 | Multi-protocol | 43.7k | 1.37.0 2023-11-15; commits to 2026-06-25 | Slow | 11.8M (`p3terx`) |
| Synology Download Station | NAS manager | n/a (closed) | n/a | Unconfirmed | n/a |
| Prowlarr | Indexer manager | 7.7k | 3.1.0.5799 2026-11-23 | Active | 46.8M |
| Jackett | Torznab proxy | 16.5k | v0.25.77 2026-12-02 | Active | 1.58B |
| NZBHydra2 | Newznab meta search | 1.8k | v9.4.0 2026-11-30 | Active | 168.5M |
| Newznab / Torznab specs | Protocols | 5 (Torznab spec repo) | spec 1.3-draft; commit dates not shown | Draft, de facto | n/a |
| Blackhole | Mechanism | n/a | n/a | n/a | n/a |
| For scale: Sonarr 17.9k, Radarr 14.9k, Lidarr 5.9k stars | arr apps | | | Active | Sonarr 2.36B, Radarr 2.38B |

## 5. How lifecycle needs are exposed (comparison)

Y = documented and usable as is; P = partial or only via a workaround; N = not offered. "Doc" means first-party documentation or the project's own source was read this pass or in the earlier note. Cells reflect what is exposed by the client, not what the arr apps choose to do with it.

| Need | SABnzbd | NZBGet | qBittorrent | Deluge | Transmission | rTorrent | aria2 | Download Station | Blackhole |
|---|---|---|---|---|---|---|---|---|---|
| Handle for a grab | Y `nzo_ids` | Y `NZBID` (URL-job id continuity unconfirmed) | Y `hash`; `added_torrent_ids` from 2.14.0, P for pending adds and older versions | Y torrent id from add | Y `hash_string` (numeric id unstable) | P hash computed by caller | P GID, hash by polling | P task id, not hash | N |
| Progress | Y | Y | Y | Y | Y | P (fields seen via callers) | Y | P | N (binary) |
| Completion | Y history | Y history | Y state + progress | Y `is_finished` | Y | Y `IsFinished` | Y `complete` | Y | P (grace period) |
| Final path (client's namespace) | Y `storage` | Y `FinalDir` or `DestDir` | Y `content_path` (`root_path` per Sonarr) | Y `download_location` or move path | Y `download_dir` + name | Y path | P `dir` + files | P shared folder, needs resolution | P watch folder path |
| Explicit failure | Y `Failed` + message | Y `FAILURE/*` | P `error` states, no history | P `Error` + message | P `error_string` | P message string | Y `error` | P `Error` | N |
| Stall detection | N | N (health only) | P `stalledDL`, no timeout | N | P `is_stalled` (meaning unconfirmed) | N | N found | N | N |
| Removal | Y | Y | Y (Sonarr uses; endpoint docs not read) | Y `remove_data` | Y `delete_local_data` | P (caller deletes files) | P (no file deletion) | P | P (data deleted with item) |
| Seeding control | n/a | n/a | Y most complete | Y | Y (idle not total time) | Y | P (ratio, time options; arr table: no time) | N | N |

How the two reference implementations interpret the weak cells (so the library is not the first to face them):

- **Sonarr** never emits Failed for qBittorrent, Transmission, Deluge or rTorrent torrents (errors and `stalledDL` become Warning; the code comment says so deliberately to avoid triggering failed-download handling); it emits Failed for aria2 `error`, SABnzbd `Failed`, NZBGet failure statuses, Download Station `Error`. The Servarr wiki states "Failed Download Handling is only compatible with SABnzbd and NZBGet by default." Stalled torrents have no first-party arr documentation found (`sonarr/faq.md` and `sonarr/system.md` do not mention them).
- **Bindery** adds its own layer: a stall report with three parts (`ClientReported`: qBittorrent `stalledDL`, Transmission stopped with an error string, Deluge `error`, rTorrent non-empty message; `NoMetadata`: a time-gated inference for torrents the client accepted but never resolved; `Incomplete`: a count), with SABnzbd reporting none. Numeric thresholds were not in the excerpt read.
- Both resolve final paths through a remote-path mapping or "path remap" because every path is in the client's namespace (earlier note section 4); Bindery's "Diagnose" feature checks the path remap, read access and hard-link ability per client.

---

## 6. Which book-focused apps support which client

Rows are options; columns are the apps examined. "Yes" is from the app's own client list or repository folder; "-" means no evidence of support in what was read.

| Option | Sonarr / Radarr / Lidarr (Servarr wiki and folders) | Readarr (retired) | Chaptarr | Bookshelf | Bindery | LazyLibrarian |
|---|---|---|---|---|---|---|
| SABnzbd | Yes | Yes | Yes | Yes | Yes | Yes |
| NZBGet | Yes | Yes | Yes | Yes | Yes | Yes |
| qBittorrent | Yes | Yes | Yes | Yes | Yes | Yes |
| Deluge | Yes | Yes | Yes | Yes | Yes | Yes |
| Transmission | Yes | Yes | Yes | Yes | Yes | Yes |
| rTorrent (ruTorrent front end) | Yes | Yes | Yes | Yes | Yes, "rTorrent or ruTorrent" | Yes |
| aria2 | Yes | Yes | Yes | Yes | - | - (unconfirmed) |
| Synology Download Station | Yes | Yes | Yes | Yes | - | Yes |
| Torrent / Usenet blackhole | Yes | Yes | Yes | Yes | - | Yes |
| Flood | Yes | Yes | Yes | Yes | - | - |
| uTorrent | Yes (not recommended) | Yes | Yes | Yes | - | Yes |
| Newznab | Yes | Yes | "indexer protocols" | "Usenet" | Yes | unconfirmed in README |
| Torznab | Yes (via Prowlarr, Jackett) | Yes | "indexer protocols" | "BitTorrent" | Yes | unconfirmed in README |
| Prowlarr sync | Yes | Yes | unconfirmed | unconfirmed | Yes | Yes (Prowlarr code; not in its README) |
| Jackett / NZBHydra2 | As Torznab / Newznab | same | same | same | as Torznab / Newznab (inference) | unconfirmed |

---

## 7. Gaps and unconfirmed items

Read these with the unreachable-host list in section 1.

1. **Official docs for SABnzbd, NZBGet (upstream and fork website), Deluge, aria2, Newznab and Synology were unreachable** (hosts blocked). SABnzbd and the NZBGet daemon's earlier behaviour rest on source code; NZBGet's current API rests on the fork's in-repo docs; Deluge on Python docstrings; aria2 on the manual source, partly read; Synology's API on nothing first-party. Anything in these sections might differ from what the owners' published docs say.
2. **Synology Download Station** (and any other NAS manager): no first-party API documentation read; popularity unknowable from stars or releases; only Sonarr's client code was read. QNAP and other NAS managers: no evidence either way.
3. **rTorrent command names** (add, status, path, delete) were taken from the arr and Bindery callers because the wiki's command reference did not load. JSON-RPC for rTorrent: unconfirmed.
4. **Deluge**: daemon RPC accounts and authentication not read; licence not named on the page.
5. **Transmission**: the meaning of `is_stalled` and `eta_idle` is not defined on the spec page as read; Bindery's dialect (legacy or JSON-RPC 2.0) not checked; the timeline for removing the legacy dialect is not given.
6. **qBittorrent**: the app-version to WebAPI-version mapping for 2.14.0 (the `added_torrent_ids` change) is not stated on the pages read; `torrents/delete` parameters and `root_path` were taken from Sonarr's code, not from the wiki. The `pending_count` outcome (what hash a pending add ends up with) is not reported by the API.
7. **NZBGet**: whether the `NZBID` stays the same when a `Kind=URL` item turns into an NZB item; whether `appendurl` exists; whether `HistoryRetryFailed` still exists; whether the arr apps are tested against the fork; which line `linuxserver/nzbget` packages; the second half of the fork's changelog (characters beyond 100,000 of 222,963).
8. **aria2**: `tellStatus` fields after `errorCode`, notifications, and any stall-related fields not read (fetch cut at 100,000 of 157,199 characters).
9. **Prowlarr**: whether `POST /api/v1/search` is the push-to-client call; whether Chaptarr and Bookshelf accept it as a Readarr application; the stability of the major-version 3 release (not examined). Indexer catalogue counts are the summariser's manual count.
10. **Stars and dates**: GitHub's REST API was blocked, so exact star counts, commit dates and contributor counts could not be pulled; star figures are the rounded values shown on repository pages. Bookshelf's latest release or commit date could not be found at all. Newznab/Torznab spec repo commit dates were not shown.
11. **Docker pull counts** are single-publisher, lifetime and partly automated; the figures for NZBGet, Prowlarr and the Readarr-family apps cannot be interpreted beyond order of magnitude.
12. **Popularity evidence is mostly proxy evidence** (stars, container pulls, arr support lists, a project's own statements such as "widely recommended"). No survey, telemetry or user count for self-hosted households was found; nothing here measures what *book* users specifically run, apart from the client lists of book-focused apps.
13. **Book-app coverage is incomplete**: Mylar3 (comics), Talearr, ChaptarrNG and "Readarr Redux" were mentioned in search results only and not examined; Chaptarr and Bookshelf client folders were from truncated views; LazyLibrarian's Newznab/Torznab support is unconfirmed from first-party text.
14. **Remaining gaps from the earlier note that this pass did not touch**: book-specific indexer metadata (gap 1), which indexers support `t=book` (gap 2), Torznab `get` authentication (gap 3), the shared-filesystem assumption and hard-link requirement (gaps 8 and 9, though Bindery's "Diagnose" feature shows how one app surfaces them), and grab limits (gap 10).

---

## 8. Options the evidence shows are widely used enough to justify v1 support

This section reports what the evidence supports; it is not a decision. The decision ticket (#22) remains with the owner.

### Criteria applied (mine; challenge them)

An option counts as **widely used** when, as of 2026-12-02, all of these hold: (a) it is in the client or indexer lists of the Servarr apps (Sonarr, Radarr, Lidarr), (b) it is supported by the book-focused apps that are not retired, i.e. Bindery and LazyLibrarian, and by the Readarr-derived apps (Chaptarr, Bookshelf), (c) it is Active under the cut-offs in section 1, and (d) it has first-party or project-source documentation of an API usable by a program. An option that fails exactly one of these is called **partly supported**.

### Meets all four criteria

| Option | Evidence |
|---|---|
| **SABnzbd** | In every list (section 6); Active (5.2.0RC3 2026-11-27); 3.2k stars; 721.9M pulls; the Servarr wiki calls it "one of the most widely used Usenet downloaders"; API read from source (official wiki unreachable); exposes handle, progress, completion, path, failure and removal; no stall signal |
| **qBittorrent** | In every list; Active (v5.3.1 2026-11-24); 42.2k stars (the highest of any client in scope); 349.9M pulls; the Servarr wiki says "Widely recommended as the default choice"; official wiki plus a per-version changelog; handle discoverable (`added_torrent_ids` from WebAPI 2.14.0, with documented fallbacks for older versions and pending adds); the richest seeding controls; `stalledDL` signal without a timeout |
| **Transmission** | In every list; Active (4.1.4 2026-10-24); 15.5k stars; 538.9M pulls; spec in repository; hash returned on add. **Flag:** a protocol dialect change (4.1.0, JSON-RPC 2.0 and snake_case) with the legacy dialect "deprecated and will be removed"; the arr apps still use the legacy dialect |
| **Newznab (protocol)** | In every list; Prowlarr, NZBHydra2 and indexers expose it; **Flag:** the spec is a draft mirrored in a 5-star repo, errors arrive as HTTP 200, `t=book` support is per indexer |
| **Torznab (protocol)** | Same as Newznab; torrent side; Jackett and Prowlarr both expose it; same flags |
| **Prowlarr** (as an indexer manager exposing Newznab/Torznab, plus indexer sync) | In the arr and book-app integrations (sync into Readarr, LazyLibrarian by code, Bindery by README; Chaptarr and Bookshelf unconfirmed); Active (3.1.0.5799 2026-11-23); 7.7k stars; OpenAPI document; its per-indexer seed ratio/time and grab limits are consumer-visible. Without Prowlarr-specific features, it is reachable as generic Newznab/Torznab |

### Partly supported (fails one criterion)

| Option | Which criterion it fails, and the evidence |
|---|---|
| **NZBGet** | Criteria (a) to (b), (d) hold. (c): the upstream project is Retired (archived 2022-11-18); only the fork `nzbgetcom` is Active (v26.3, testing build 2026-11-27, 801 stars). Which line the arr apps and book apps target is not documented. The fork documents the API in its repository |
| **Deluge** | (a), (b), (d) hold. (c): Slow, latest release 2025-04-28. Categories need the Label plugin; no stall state; API docs are autogenerated stubs |
| **rTorrent / ruTorrent** | (a), (b) hold; (c) Active. (d): XML-RPC over SCGI is documented on the wiki but the command reference did not load and there is no built-in authentication (needs a web-server front end); handle and failure are weak (the caller computes the hash; the message string is the only failure signal) |
| **Jackett** | (a): works through Torznab, not listed as a client or indexer type by name beyond the Servarr text. (b): no book-app-specific text, reachable as generic Torznab. Active, 16.5k stars. Its role overlaps Prowlarr's; it adds no new interface beyond Torznab |
| **NZBHydra2** | Same overlap: it adds Newznab and `/torznab/api`; Active, 1.8k stars; no book app named in its README |

### Does not meet the criteria on the evidence found

| Option | Evidence |
|---|---|
| **Blackhole** | Present in all Servarr lists, in Readarr-derived apps and LazyLibrarian, but Bindery has none; it exposes essentially no lifecycle (no handle, no progress, no failure, no stall, no seeding; completion is a folder that stopped changing). It is the only generic hand-off found, so it is the sole path to clients with no API integration (section 3.13) |
| **Synology Download Station** | In Servarr, Readarr-derived and LazyLibrarian lists, not in Bindery; no first-party API docs read; weak lifecycle through Sonarr (task id instead of hash, no seeding control, no stall signal, shared-folder path resolution) |
| **aria2** | In Servarr and Readarr-derived lists, not Bindery or (on the evidence found) LazyLibrarian; Slow (last release 2023-11-15); GID instead of hash; no file deletion; ratio-only seeding control |
| **Others** (uTorrent, Vuze, Hadouken, NZBVortex, Pneumatic, Freebox Download, Flood, RQBit, Tribler) | Listed by the arr apps but not by Bindery; no popularity evidence gathered; uTorrent is "not recommended" in the Servarr wiki |

### Short statement

On the evidence gathered, the options used widely enough across the Servarr apps, the Readarr-derived apps, Bindery and LazyLibrarian are: **SABnzbd and NZBGet (Usenet)**, **qBittorrent, Transmission and Deluge (torrent)**, **rTorrent (torrent, with the caveats above)**, **Newznab and Torznab as the indexer interfaces**, reached directly or through **Prowlarr**, **Jackett** or **NZBHydra2**. The intersection of the book-focused apps' client lists is exactly SABnzbd, NZBGet, qBittorrent, Deluge, Transmission and rTorrent. Weighted by popularity and activity, SABnzbd, qBittorrent and Transmission are the strongest; NZBGet has a maintenance split; Deluge is Slow; rTorrent has the weakest API ergonomics of the six. The generic **blackhole** and **Synology Download Station** are supported by most but not all of the book-focused apps and expose the least of the lifecycle. **aria2** is supported by the Servarr family and Readarr-derived apps only.
