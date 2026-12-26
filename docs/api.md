# API, API keys and MCP: decided values

The v1 values for the API and MCP server, settled in the grilling round on section 8 of the v1 spec ([#69](https://github.com/crow50/libraryassembler/issues/69)), Dec 21, 2026 (household accepted every recommendation). The decisions they fill in are in section 4.15 and 4.16 of the spec and in ADR 0009.

## API keys

- **Format:** `la_` + an 8-character key id (letters and digits) + `_` + 32 random bytes as URL-safe base64 (43 characters), made with Python's `secrets`. The key id is stored in clear and shown on screens to identify the key.
- **Leak detection:** the `la_` prefix lets secret scanners find a key pasted into code. `.gitleaks.toml` adds a rule for it on top of Gitleaks' defaults, used by CI and the pre-commit hook.
- **Storage and check:** only a SHA-256 hash of the random part is stored; the library looks the key up by its id and compares hashes with `hmac.compare_digest`. No slow password hash and no pepper: 32 random bytes cannot be guessed.
- **Scope:** read-only unless read-write is chosen at creation.
- **Expiry:** chosen at creation from 30 days, 90 days, 1 year or never; never is the default.
- **Last used:** each key records when it was last used; the account page shows it and flags keys unused for 90 days.
- **Admin oversight:** admins see every member's keys (label, scope, last used, expiry, never the key) and can revoke any of them.

## Authenticating a call (built in slice 1)

- **How:** `Authorization: Bearer la_...` and nothing else. The session cookie, a key in the query string or a cookie, and the trusted proxy header are never credentials for the API, so no form token (CSRF) applies to it.
- **Closed by default:** every route under `/api/v1` needs a key unless it is marked public in the code. The open ones are `GET /api/v1/health` and `GET /api/v1/openapi.json`.
- **What a key is:** the member's role is read at each call, so a key follows promotion and demotion. A read-only key may use GET, HEAD and OPTIONS; anything else needs a read-write key. A key is voided when its member is removed or an admin resets their password; a member changing their own password does not void it.
- **Refusals:** no key `api_key_missing` and a key that is not recognised `api_key_invalid` (401, with `WWW-Authenticate: Bearer`), revoked `api_key_revoked` and expired `api_key_expired` (401), scope `api_scope_too_small` (403), rate `api_rate_limited` (429, `Retry-After`). A wrong, revoked or expired key counts against the client address; after 5, `attempts_slowed` (429, `Retry-After`) with a doubling delay up to 15 minutes, and a key from that address is refused until it ends, valid or not. A call with no key at all is not counted. The address is the connecting one, or `X-Forwarded-For` only from a proxy listed in the configuration.
- **`GET /api/v1/me`** says whom a key acts as: the member and their current role, and the key's id, label, scope and expiry (never the key).

## Media (built in slice 4)

- **`GET /api/v1/media`** lists media in the order they were made, one page at a time; `kind=book` or `kind=audiobook` filters. **`GET /api/v1/media/{id}`** reads one, with its identifiers and copies and, in `chosen`, what truth discovery chose for each field: the value, the sources and records (`supported_by`) that supported it, `disputed` with the `runner_up` when the contest was close, and a `waiting` value when a title or author was not applied because copies are filed under the current one. A list leaves `chosen` null. Taking the runner-up is an ordinary `PATCH` of that field, which makes it your edit.
- **`POST /api/v1/media`** adds one (a read-write key): a kind and a title are required; authors, a description, identifiers and `wanted` are optional. An identifier is kept in one normal form (an ISBN is always an ISBN-13 without hyphens) and names one media: one another media already has is refused with 409 `identifier_held`, which says which media holds it.

## Arrivals (built in slice 6)

- **`GET /api/v1/arrivals`** and **`GET /api/v1/arrivals/{id}`** list and read arrivals with their items, files and hashes and the reason an item waits or failed. **`POST /api/v1/arrivals`** uploads files (a read-write key): multipart form data with `kind` (`book` or `audiobook`) and one or more `files`. They are received, identified and placed exactly as on the Upload page, and the answer (201) is the arrival with its items. Refusals carry their reason code, such as `upload_nothing`, `upload_format_not_listed` or a root that is not set. History says "through key". **`POST /api/v1/arrivals/{id}/undo`** and **`POST /api/v1/copies/{id}/undo`** take a placement back.

## The recycle area (built in slice 7)

- **`DELETE /api/v1/copies/{id}`** moves a held copy to the recycle area (a read-write key; an admin's, or the key of the member who brought the copy in, else `recycle_admin_only`, 403). Its files, with the sidecars the library wrote, move into `{root}/.libraryassembler/recycle/` with journaled moves, its copy and part rows are deleted (so a media with no copy left is not held) and a record of the copy is kept. The answer is that record: `id`, `copy_id`, `media_id`, `format`, `state` (`recycled`), `folder`, `removed_at`, `goes_at` (when the retention setting will delete the files, null when kept) and `files` (role, path, size, sha256). `?get_it_again=true` also puts the media on the wanted list; the default is no. A copy that is not settled (`recycle_copy_not_organized`) or whose part is missing from disk (`recycle_file_missing`) is refused, 409, and nothing moves.
- **`POST /api/v1/copies/{id}/restore`** brings a recycled copy back (a read-write key, the same people). `{id}` is the id the copy had; if that id was recycled more than once, the newest one waiting is meant. It comes back as a new copy (`restored_copy_id`) with the same files at the same paths and hashes. Refused, 409 and moving nothing, with `restore_file_changed` (a file is gone or its hash no longer matches), `restore_place_taken` (a place it goes back to is occupied) or `recycle_not_restorable` (it was restored already, was deleted when retention ended, or is stuck). Nothing in the recycle area: `recycle_not_found`, 404.
- **`GET /api/v1/recycle`** lists the records, newest first, whatever state they are in (`removing`, `recycled`, `restoring`, `restored`, `purged`, `failed`). A purged record is what remains once the retention period (the household's one setting, shared with leftovers) has deleted the files.

## Getting media (built in slice 8)

Any read-write key may do what a member does in the pages; settings and connections stay admin-only and UI-only.

- **`POST /api/v1/requests`** `{kind, title, authors, isbn, asin}`: the media an ISBN or ASIN already names, or a new one, marked wanted. `result` is `made`, `wanted`, `already wanted` or `held` (a held media is never re-wanted). The library searches for it in the next round (every 30 seconds).
- **`GET /api/v1/wanted`** lists what is wanted, each with `state` (`searching`, `downloading`, `waiting`, `ingesting`, `attention`, `held`, `idle`), a `label`, a `detail` (why it waits or needs attention, or when the next search is), `progress` and `grab_id`. **`POST /api/v1/media/{id}/want`** and **`/unwant`** set the flag; unwanting stops the searches and a download already in progress is still taken in.
- **`POST /api/v1/media/{id}/search`** is the interactive search: it asks every indexer offered to a person's search (slow) and returns `candidates`, accepted ones first and best first, then every rejected one with its `reason_code` and `reason`; `notes` says which indexers were off, paused or did not answer. **`POST /api/v1/media/{id}/grabs`** `{release_id, force}` hands a candidate to a client. A rejected one is refused with its own reason (409) unless `force` is true, which overrides the rules and is recorded as the member's choice. One grab at a time per media (`grab_already_in_progress`).
- **`GET /api/v1/grabs`**, **`GET /api/v1/grabs/{id}`** and **`POST /api/v1/grabs/{id}/cancel`**: every attempt with its state (`grabbed`, `downloading`, `downloaded`, `imported`, `seeding`, `done`, `failed`, `cancelled`), whether it is `held` (waiting on a setup problem, never blocklisted or counted) and the reason it failed or waits. A cancel removes the job from the client and blocklists nothing.
- **`GET /api/v1/blocklist`** and **`DELETE /api/v1/blocklist/{id}`**: releases that will not be picked again, with who blocked them and why. A removed block stays in the list, marked `removed_at`.
- **`GET /api/v1/health/connections`**: every indexer, download client, Prowlarr and metadata provider with `state` (`working`, `not tried yet`, `paused`, `off`), `ok`, and the reason it is not well. No key or password is ever in it; `problems` counts indexers, clients and Prowlarr that are not well.

## Merging two media (built in slice 7)

- **`POST /api/v1/media/{id}/merge`** with `{"into": <id>}` merges the media in the path (the loser) into `into` (the survivor): an admin's read-write key, else `merge_admin_only`, 403. The loser's copies, the copies waiting in the recycle area, its identifiers, series places, the arrivals' items that name it and its wanted flag move to the survivor; the loser stays as a record with `merged_into` set, hidden from `GET /api/v1/media` and every page list, with no copies or identifiers. Nothing is deleted and no file moves. The survivor's title, authors and description are kept; the loser's stay on its record and in History. A series the survivor is already in keeps the survivor's place. The answer is the survivor. Refused, 409, changing nothing: `merge_same_media`, `merge_kind_differs`, `media_merged` (either one is already merged; a merged media also refuses edits, identifiers, series links and refreshes with it). An unknown id is 404.
- **`POST /api/v1/media/{id}/merge/undo`** splits a merged media from its survivor (an admin's read-write key): every row the merge moved goes back where it was, including a copy that was removed or restored since. Rows added to the survivor after the merge stay. The answer is the media that is back. `merge_not_merged` (409) when it is not merged, `merge_undo_blocked` (409) while its survivor has itself been merged into another media (undo that merge first).

## Truth discovery (built in slice 4)

- **`POST /api/v1/media/{id}/refresh`** looks the media up and lets truth discovery choose each field from every kept claim about it. A media keeps only the most relevant ISBN (#171): the one that identified it or its file carries, else the edition matching the file's publisher and year, else the one from the most trusted source, else the lowest ISBN-13; the other editions' ISBNs stay in the kept provider record. The answer lists `applied`, `kept` (a member set them), `unchanged` and `waiting` fields: a changed title or author on a media that has copies filed on disk waits, because applying it would rename them.
- **`GET /api/v1/truth-discovery/trust`** (an admin's key) lists how far each source is trusted for each field: Hardcover, Audnexus, Open Library, Embedded file metadata and Calibre record, for title, authors, narrators, publisher, year, runtime_seconds and series. `trust` is the nightly run's score, or the seed (`seed`, from the spec) while none has been computed (`claims` 0, `computed_at` null). A trust score is an entity on the provenance spine, so History shows a source's trust change from one run to the next.

- **`POST /api/v1/truth-discovery/run`** (an admin's read-write key) recomputes every source's trust across the library and chooses every media's fields again, now. The worker does the same by itself once a day after 03:00 server time; the command `libraryassembler truth-discovery run` does it from the shell. The answer says how many source and field pairs were scored, how many media were looked at, and how many chosen values changed, are waiting (a title or author on a media with filed copies) or are disputed. A run is a `truth_discovery_run` in History, by the member whose key asked, through `api`.

## Switching the API off (built in slice 2)

An admin can switch the whole API off with one household setting, **The API is on**, on Settings > System. It is on by default, and a change is recorded in History like any setting. While it is off, every call that needs a key is refused with the reason `api_switched_off` (503), before the key is looked at: a valid key, a revoked key and no key at all get the same answer, and nothing is counted against the client address. `GET /api/v1/health` and `GET /api/v1/openapi.json` still answer, so a monitor can tell the library is up. The pages are not affected, and keys can still be made and revoked on the account page. The MCP server (slice 14) uses the same keys and must be refused the same way.

## Requests and responses

- **Paths:** `/api/v1`, the OpenAPI document at `/api/v1/openapi.json`, and the MCP server at `/mcp`, all under the base URL's sub-path. A breaking change becomes `/api/v2` beside v1.
- **Paging:** an opaque cursor on a stable sort; 50 items by default, 200 at most. A `limit` outside 1 to 200 or a cursor the API did not issue is a bad request, not clamped. Lists sort ascending on columns that end in a unique one, and the cursor is the last item's sort key, so rows added or removed between pages cause no repeats or gaps.
- **Rate limit:** per key, with Flask-Limiter, 120 requests a minute by default, in-memory storage (one process, ADR 0004). Going over is refused with a reason code and a `Retry-After` header. Interactive search still obeys each indexer's query limits from Prowlarr (#46). Failed keys are still slowed per client address.
- **Errors:** a refusal is an RFC 9457 problem details response (`application/problem+json`), with the reason code and its details as extension members.
  - A refusal is a problem document with `type` set to `urn:libraryassembler:reason:<code>`, `title` the HTTP status phrase, `status`, `detail` (the reason's sentence), `reason` (the code) and `details` (what the reason declares). The reason decides the status (`STATUS_FOR_REASON` in `api/problems.py`): a revoked or expired key is 401, a scope too small or an admin-only undo 403, the rate limit and a slowed address 429 with `Retry-After`, an undo whose file changed or place was taken 409, and the API switched off 503.
  - Anything else under `/api/v1` that goes wrong (an unknown path, a wrong method, a bad query or cursor, a crash) is a problem document too, `type` `about:blank` and no `reason`. A bad request lists `errors` (`loc`, `msg`, `type`, never the input). A crash says nothing about its cause.
- **CORS:** no CORS headers in v1, so web pages on other origins cannot call the API from a browser. Scripts, agents and MCP clients are unaffected.

## Serving and documents

- **One process, one port:** uvicorn with a single worker (ADR 0004). A small Starlette app mounts the MCP server's streamable-HTTP endpoint at `/mcp` and the Flask app at `/` through the `a2wsgi` adapter.
- **MCP SDK:** the official `mcp` Python package, pinned at 2.4.0 (released Dec 18, 2026) and upgraded deliberately.
- **OpenAPI:** generated from the code with `spectree` (Apache-2.0) on plain Flask routes. Its Pydantic request and response models are also used for the MCP tools' inputs and outputs, so the API and MCP share one definition. A test validates the served document and checks every API route appears in it. Rejected: a hand-kept document (drifts); APIFlask and flask-openapi3 (they replace Flask's app class).
