# LibraryAssembler for agents

<!-- Generated: python -m libraryassembler.mcp_server.docs > docs/for-agents.md. Do not edit by hand. -->

A program or an AI agent can use the library two ways, with the same keys: a JSON API under `/api/v1` and an MCP server at `/mcp`. Both are thin fronts over the same code the pages use, so they say the same things and refuse for the same reasons ([ADR 0009](adr/0009-api-mcp-and-agent-integration.md)). The household's other fronts (the pages, the command line) are not described here.

## Keys and scopes

- A member makes a key on their account page: a label (what History calls the agent), a scope and an expiry. The key is shown once, as `la_<8 characters>_<43 characters>`; keep it like a password. An admin can revoke any key; a key stops working when its member is removed or an admin resets their password.
- Send it as `Authorization: Bearer la_...` and nothing else. A cookie, a key in the address and the proxy header are never credentials.
- **Read-only** keys can read and search. **Read-write** keys can also ask for titles, run an interactive search, pick a release and answer suggestions. Give an agent the smallest scope that does its job.
- A key acts as its member, with their role as it is now. History reads "by Sam, through key agent-laptop", and says `api` or `mcp` for how it was made.
- An admin can switch the whole API and MCP server off (Settings > System): every call is then refused with `api_switched_off` (503). A key is limited to 120 calls a minute (`api_rate_limited`, 429, with `Retry-After`).
- A refusal is an RFC 9457 problem document with a `reason` code from a closed list ([reasons.md](reasons.md)). Over MCP the same code and sentence come back as a tool error (`code: sentence`).

## What an agent is never offered

Replacing or removing a copy, merging, undoing, adopting an existing library, and changing settings or connections are not tools. An agent acts without a person reading each step, so these stay in the pages (and, for undo, the API for a person's own program). An agent also cannot force a release the library rejected.

## The MCP server

Streamable HTTP at `/mcp` under the library's base address, one JSON answer per request, no session kept. Point an MCP client at it with the key in an `Authorization` header. Tools that only read are marked read-only.

### Tools

#### `accept_follow_suggestion`

Get a suggested book from a follow, as `book`, `audiobook` or both.

- changes the library (read-write key)
- arguments: `entry_id` (integer), `formats`? (array)

#### `dismiss_follow_suggestion`

Dismiss a suggestion: that follow does not suggest it again.

- changes the library (read-write key)
- arguments: `entry_id` (integer)

#### `field_origin`

Where one field of a book (title, authors, description, narrators, publisher, year, runtime_seconds, series) got its current value: who or what supplied it, and what it was derived from.

- read-only
- arguments: `media_id` (integer), `field` (string)

#### `get_health`

Every indexer, download client, Prowlarr, metadata provider and notification target with its state and the reason it is not well. No key or password is ever in it.

- read-only
- arguments: none

#### `get_media`

One book or audiobook with its identifiers, copies, what truth discovery chose for each field and its recent History (who changed what, and through which key).

- read-only
- arguments: `media_id` (integer), `history_limit`? (integer)

#### `get_review_item`

One item waiting in review with what its files say and up to three candidate records, each field judged against the file (agrees, differs, or the file says nothing). No candidate is preselected. Give `query` to search the services for other text.

- read-only
- arguments: `item_id` (integer), `query`? (string)

#### `list_activity`

Recent arrivals, newest first, each with its items, their state and the reason one waits or failed.

- read-only
- arguments: `limit`? (integer), `cursor`? (string)

#### `list_follow_suggestions`

Every suggestion waiting for an answer, of every follow.

- read-only
- arguments: none

#### `list_review`

Items that need a person: in review (with the reason each waits) or failed, newest first. Use get_review_item to see one with its evidence and candidates, and resolve_review_item to decide it.

- read-only
- arguments: none

#### `list_wanted`

What the household wants, each with where it stands: searching, downloading, waiting, needs attention (and why), held.

- read-only
- arguments: `limit`? (integer), `cursor`? (string)

#### `pick_release`

Hand a release from search_releases to the download client. A release the library rejected is refused with its reason; an agent cannot override the rules.

- changes the library (read-write key)
- arguments: `media_id` (integer), `release_id` (integer)

#### `request_title`

Ask for a work as `book`, `audiobook` or both (formats). Search first with search_works and pass the result's own fields (title, authors, work, isbn, asin, series, series_position, series_key). Each format becomes its own media on the same work and is marked wanted; one the library holds is never wanted again. The library then searches for it by itself.

- changes the library (read-write key)
- arguments: `title` (string), `formats` (list of string), `authors`? (array), `work`? (string), `isbn`? (string), `asin`? (string), `series`? (string), `series_position`? (number), `series_key`? (string)

#### `resolve_review_item`

Decide one item in review. `action` is confirm (give the `candidate` token from get_review_item), pick (give `media_id` of a book the library has), replace (for an item that matched a book the library holds: the held copy goes to the recycle area), enter (give `title` and `authors`) or leave (leave it unidentified; with `block_release` a download that was the wrong book is blocked). A stale item is refused and nothing changes. It cannot be bulk-confirmed.

- changes the library (read-write key)
- arguments: `item_id` (integer), `action` (string), `candidate`? (string), `media_id`? (integer), `title`? (string), `authors`? (array), `block_release`? (boolean)

#### `search_library`

Search the library's books and audiobooks by title, author or series (every word has to match). `kind` is book or audiobook; leave it out for books. Twenty-five to a page.

- read-only
- arguments: `query`? (string), `kind`? (string), `page`? (integer)

#### `search_releases`

Interactive search for a media (slow: it waits for the indexers). Accepted releases come first, best first; each rejected one carries the reason the library turned it down.

- changes the library (read-write key)
- arguments: `media_id` (integer)

#### `search_works`

The Add page's search: a title, author, series, ISBN or ASIN. Works in a series come grouped in reading order, then single works, then collections; each says what the library has of it as an ebook and as an audiobook. Use it before request_title to find the right edition.

- read-only
- arguments: `query` (string), `refresh`? (boolean)

### Resources

- `library://summary`
- `library://health`

There are no prompts.

The tool names hold none of these words, and a test keeps it so: replace, remove, delete, merge, undo, restore, adopt, adoption, setting, connection, force, password, member, key.

## The JSON API

The versioned JSON API of a household's LibraryAssembler (ADR 0009).

The full document is served, without a key, at `/api/v1/openapi.json`. Its operations:

| Method | Path | What it does |
|---|---|---|
| GET | `/api/v1/arrivals` | List arrivals, newest first, each with its items, their state and the reason one waits or failed. |
| POST | `/api/v1/arrivals` | Upload files (a read-write key). |
| GET | `/api/v1/arrivals/{arrival_id}` | One arrival with its items and their files and hashes. |
| POST | `/api/v1/arrivals/{arrival_id}/undo` | Take back every copy an arrival placed (a read-write key). |
| GET | `/api/v1/authors` | Everything the library has by one author, found by name. |
| GET | `/api/v1/blocklist` | Releases that will not be picked again, newest first; a removed block stays, marked removed. |
| DELETE | `/api/v1/blocklist/{entry_id}` | Take a release off the blocklist (a read-write key). |
| DELETE | `/api/v1/copies/{copy_id}` | Move a held copy to the recycle area (a read-write key; an admin's, or the key of the member who brought it in). |
| POST | `/api/v1/copies/{copy_id}/restore` | Bring a recycled copy back (a read-write key). |
| POST | `/api/v1/copies/{copy_id}/undo` | Take a placed copy back out of the library (a read-write key); its files go back where they arrived. |
| GET | `/api/v1/follows` | Every follow that is not ended, with where it stands and how many suggestions wait. |
| POST | `/api/v1/follows` | Follow a series or an author (a read-write key). |
| GET | `/api/v1/follows/authors` | The authors a provider knows by a name, for a follow to be made from one (several people share a name). |
| POST | `/api/v1/follows/entries/{entry_id}/accept` | Get a suggested entry in the formats chosen (a read-write key). |
| POST | `/api/v1/follows/entries/{entry_id}/dismiss` | Dismiss a suggestion (a read-write key): this follow does not suggest it again. |
| GET | `/api/v1/follows/suggestions` | Every suggestion waiting for an answer, of every follow. |
| GET | `/api/v1/follows/{follow_id}` | One follow with its entries and what became of each. |
| PATCH | `/api/v1/follows/{follow_id}` | Change a follow's mode or formats (a read-write key). |
| GET | `/api/v1/follows/{follow_id}/backfill` | What a backfill would want in each format: the back catalogue not yet held or wanted. |
| POST | `/api/v1/follows/{follow_id}/backfill` | Want the back catalogue (a read-write key): one want list per format, wanted five a round in reading order. |
| POST | `/api/v1/follows/{follow_id}/pause` | Pause a follow (a read-write key): nothing is checked or wanted until it is resumed. |
| POST | `/api/v1/follows/{follow_id}/resume` | Resume a paused follow (a read-write key). |
| POST | `/api/v1/follows/{follow_id}/sync` | Check now (a read-write key). |
| POST | `/api/v1/follows/{follow_id}/unfollow` | End a follow (a read-write key). |
| GET | `/api/v1/grabs` | Every attempt to get a release, newest first, with where it stands and why it failed or waits. |
| GET | `/api/v1/grabs/{grab_id}` | One grab. |
| POST | `/api/v1/grabs/{grab_id}/cancel` | Stop a grab (a read-write key): the job leaves the client; nothing is blocklisted or counted. |
| POST | `/api/v1/grabs/{grab_id}/fail` | Say a download is bad (a read-write key): the job is removed from the client (with its data unless it was already filed), the release is blocklisted with a note and counts toward the retry cap, and the media is searched again at once, skipping that release. |
| GET | `/api/v1/health` | Say whether the library and its database answer. |
| GET | `/api/v1/health/connections` | Every indexer, download client, Prowlarr and metadata provider with its state and the reason it is not well. |
| GET | `/api/v1/history` | Everything that happened, newest first, filtered by member, kind of event and date (an admin's key only). |
| GET | `/api/v1/lookup` | Ask the metadata services about an ISBN, or a title and authors. |
| GET | `/api/v1/me` | Say who the call is made as: the member, with the role they have now, and the key it came through. |
| GET | `/api/v1/media` | List the library's media, in the order they were made, one page at a time. |
| POST | `/api/v1/media` | Add a media by hand. |
| GET | `/api/v1/media/{media_id}` | One media with its identifiers and copies. |
| PATCH | `/api/v1/media/{media_id}` | Change a media's title, authors, description or wanted flag (a read-write key). |
| DELETE | `/api/v1/media/{media_id}` | Delete a book or audiobook for good (an admin's read-write key): it leaves the library and the Wanted list, with its identifiers, series places, copies, recycled copies and grabs; History keeps that it happened. |
| GET | `/api/v1/media/{media_id}/cover` | The cover picture (a JPEG) of a media. |
| POST | `/api/v1/media/{media_id}/cover` | Choose the cover from the file itself or from Open Library (a read-write key). |
| PUT | `/api/v1/media/{media_id}/cover` | Use a picture of your own as the cover (a read-write key): send the picture as the request body. |
| GET | `/api/v1/media/{media_id}/cover/choices` | Which covers can be chosen for a media, and which one a member chose. |
| POST | `/api/v1/media/{media_id}/fields/{field}/revert` | Take one field back to the value before its current one (a read-write key). |
| POST | `/api/v1/media/{media_id}/grabs` | Grab a release from a search (a read-write key). |
| POST | `/api/v1/media/{media_id}/merge` | Merge this media into another of the same kind (an admin's read-write key). |
| POST | `/api/v1/media/{media_id}/merge/undo` | Split a merged media from its survivor (an admin's read-write key): every row the merge moved goes back where it was. |
| POST | `/api/v1/media/{media_id}/refresh` | Check a media against what a service says about its ISBN (a read-write key). |
| POST | `/api/v1/media/{media_id}/search` | Interactive search (a read-write key): ask every indexer that is offered to a person's search and judge every candidate. |
| POST | `/api/v1/media/{media_id}/series` | Put a media in a series (a read-write key). |
| POST | `/api/v1/media/{media_id}/series/revert` | Take a media's places in series back to what they were before the last change (a read-write key). |
| DELETE | `/api/v1/media/{media_id}/series/{series_id}` | Take a media out of one series (a read-write key). |
| POST | `/api/v1/media/{media_id}/unwant` | Stop wanting a media (a read-write key). |
| POST | `/api/v1/media/{media_id}/want` | Mark a media wanted (a read-write key). |
| GET | `/api/v1/recycle` | The recycle area: every removed copy, newest first, with its files and what became of it. |
| POST | `/api/v1/requests` | Ask for a book or audiobook (a read-write key): the media an ISBN or ASIN already names, or a new one, marked wanted so the library searches for it. |
| GET | `/api/v1/review` | The items waiting for a decision, oldest first, each with why it waits and what its files say. |
| GET | `/api/v1/review/{item_id}` | One item with its evidence and up to three candidates, each cell judged against the file. |
| POST | `/api/v1/review/{item_id}/confirm` | Confirm one candidate by its `token` (a read-write key). |
| POST | `/api/v1/review/{item_id}/enter` | File the item as a book entered by hand (a read-write key): found in the library if it is there, else made. |
| POST | `/api/v1/review/{item_id}/leave` | Leave the item unidentified (a read-write key): it stays in staging and leaves the queue. |
| POST | `/api/v1/review/{item_id}/pick` | File the item under a book the library already has (a read-write key); `review_wrong_kind` if it is the other kind. |
| POST | `/api/v1/review/{item_id}/replace` | For an item that matched a book the library already holds (`review_held_media`): file it as that book and, once it is organized, move the held copies to the recycle area (a read-write key; only a member who may remove them). |
| POST | `/api/v1/review/{item_id}/undo` | Take a decision back (a read-write key): a placed copy leaves the library as any placement is taken back, and an item left unidentified returns to review. |
| GET | `/api/v1/series` | List the series in the order they were made, one page at a time, each with its entries in reading order. |
| GET | `/api/v1/series/{series_id}` | One series with its entries in reading order. |
| POST | `/api/v1/series/{series_key}/get` | Want every book of a series (Open Library's key, such as OL334747L) as ebooks, audiobooks or both (a read-write key). |
| POST | `/api/v1/truth-discovery/run` | Recompute every source's trust and choose every media's fields again, now (an admin's read-write key). |
| GET | `/api/v1/truth-discovery/trust` | How far each source is trusted for each field: the nightly run's score, or the seed until one is computed. |
| GET | `/api/v1/wanted` | What the household wants, each with where it stands: searching, downloading, waiting, needs attention. |
| GET | `/api/v1/wantlists` | Every want list, newest first, with its bucket counts and how far it has got. |
| POST | `/api/v1/wantlists` | Make a want list from pasted lines (`text`) or a CSV (`csv`, with `roles` for its columns; guessed from the headers when left out). |
| GET | `/api/v1/wantlists/{list_id}` | One want list with its counts: `pending` is what has not been looked at yet. |
| POST | `/api/v1/wantlists/{list_id}/confirm` | Confirm (a read-write key): the entries that are matched now are queued and wanted a few at a time, in list order. |
| POST | `/api/v1/wantlists/{list_id}/discard` | Throw the whole list away (a read-write key). |
| GET | `/api/v1/wantlists/{list_id}/entries` | A list's entries in list order, optionally only one bucket (matched, held, wanted, ambiguous, unmatched, unverifiable, unparseable, pending), each with what was read, what was found and why. |
| POST | `/api/v1/wantlists/{list_id}/entries/{entry_id}/add-anyway` | Make an unverified media from the entry and want it now (a read-write key). |
| POST | `/api/v1/wantlists/{list_id}/entries/{entry_id}/choose` | Take one of an ambiguous or unmatched entry's candidates (a read-write key); it joins the next confirm. |
| POST | `/api/v1/wantlists/{list_id}/entries/{entry_id}/discard` | Leave one entry out (a read-write key). |
| POST | `/api/v1/wantlists/{list_id}/entries/{entry_id}/rematch` | Read an entry again from a corrected line and match it again (a read-write key). |
| GET | `/api/v1/works` | The Add page's search: a title, an author, a series, an ISBN or an ASIN. |

See [api.md](api.md) for the decided values (paging, limits, errors).
