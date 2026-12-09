# Metadata sources for ebooks and audiobooks

Research for issue #16 (part of #15). Facts only; no recommendation is made here. A later decision ticket chooses.

- Retrieved: 2026-12-02. Every claim below cites the page it came from. "Fetching" means metadata, per `CONTEXT.md`.
- Scope: household scale (1k to 100k media files, self-hosted). That means bursty initial scans of a large library, then a trickle of new media.
- Method note: the sandbox sometimes blocks a documentation host. Where it did, the content was read from the owner's own published source instead (named in each case) or recorded as a gap. Nothing is filled in from memory.

## What the existing code does (context)

- `src/services/metadata.py` queries Open Library's legacy `api/books?bibkeys=ISBN:...&jscmd=data` endpoint first, then Google Books `volumes?q=isbn:...`. It sends no API key and no custom `User-Agent` (plain `requests.get(url, timeout=10)`). It maps title, author, publisher, published date, description, and cover only. It does not map series, narrator, or duration.
- `docs/METADATA_STRATEGY.md` names Open Library as primary source and lists the same fields.
- Both of those facts matter below: Open Library calls the endpoint legacy, and Google Books documents that keyless requests are not the supported path.

## Summary comparison

| | Open Library | Google Books | Hardcover | Audnexus (Audible) | MusicBrainz |
|---|---|---|---|---|---|
| Lookup keys documented | ISBN-10/13, OCLC, LCCN, OLID, search | Volume ID; search with `isbn:`, `lccn:`, `oclc:` | Hardcover IDs; filter by `isbn_13`/`isbn_10`; text search incl. ISBNs; `asin` field on editions | Audible ASIN only (plus author-name search) | MBID; search; no ISBN/ASIN lookup documented in pages read |
| Ebook records | Yes (editions, `physical_format` free text) | Yes (`saleInfo.isEbook`, epub/pdf availability) | Yes (`reading_format`, `edition_format`) | No | Not applicable |
| Audiobook records | Not documented | Not in documented resource (`printType` is BOOK or MAGAZINE) | Yes (`audio_seconds`, ASIN, Narrator role) | Yes (only audiobooks and podcasts) | Release-group secondary type "audiobook" exists; coverage unverified |
| Series | Edition `series` free-text field; no series entity | `seriesInfo` in the API discovery document; absent from the published reference page | Yes: series entity, book-series link, position | Yes: `seriesPrimary`/`seriesSecondary` with `position` | Not assessed |
| Narrator | Only via free-text `contributions` | No | Yes (Narrator contribution role) | Yes (`narrators`) | Not assessed |
| Duration | No | No | Yes (`audio_seconds`) | Yes (`runtimeLengthMin`; chapters endpoint has more) | Track lengths exist for music; not assessed for audiobooks |
| Cover | Yes (S/M/L via covers API) | Yes (six sizes in `imageLinks`) | Yes (cached image; user-uploaded) | Yes (`image` URL) | Cover Art Archive (not assessed) |
| Auth | None | API key or OAuth (docs); keyless seen failing | Per-user Bearer API token | None documented for public instance | None (needs meaningful User-Agent) |
| Rate limit | 1 req/s anonymous, 3 req/s identified | Not stated in docs read; per-project daily quota | Free: 60/min, burst 10, 5,000/day | Not documented for public instance; server default 100/min/source if self-hosted | 1 req/s per IP |
| Self-hostable / bulk data | Monthly dumps (editions ~9.2 GB) | No | No | Yes (GPL v3 code; needs MongoDB, Redis) | Not assessed |
| Stability signals | Legacy endpoint called legacy; developer docs page edited Nov 2026 | Terms restrict charging fees | API "in beta", may change and reset tokens | Project README names a successor (AudiobookDB) | Rate-limit rules documented; breaking changes announced on its blog |

## Open Library

**Identifiers.** The legacy Books API accepts `bibkeys` of ISBN (10 or 13), OCLC, LCCN, and OLID ([Books API](https://openlibrary.org/dev/docs/api/books)). Work IDs (`OL...W`) and edition IDs (`OL...M`) are native; the `/isbn/{isbn}` path redirects to the edition and takes `.json` ([same page](https://openlibrary.org/dev/docs/api/books)). A Work is a logical collection of Editions; the Edition carries publisher, ISBN, and cover ([same page](https://openlibrary.org/dev/docs/api/books)). The documented `identifiers` block lists isbn_10, isbn_13, lccn, oclc, goodreads, and the sample response also shows google, amazon, librarything, project_gutenberg ([same page](https://openlibrary.org/dev/docs/api/books)). A live `/isbn/9780140328721.json` response returned an edition with `identifiers` limited to goodreads and librarything, `number_of_pages`, `covers`, and `contributions` ("Tony Ross (Illustrator)"), and no `series` key ([live response](https://openlibrary.org/isbn/9780140328721.json)). So Amazon ASIN is carried only when a record has it.

**Fields.** The legacy `jscmd=data` response includes title, subtitle, authors, identifiers, classifications (LC, Dewey), subjects, publishers, publish_places, publish_date (string), excerpts, links, cover (small/medium/large URLs), ebooks (archive.org preview), number_of_pages, weight ([Books API](https://openlibrary.org/dev/docs/api/books)). Edition schema (Internet Archive's `openlibrary-client`) additionally has `series` (string array), `contributions` (string array), `physical_format` (free-text examples "Paperback", "Hardcover"), `description`, `languages`, `ocaid`, and `publish_date` documented as EDTF ([edition schema](https://raw.githubusercontent.com/internetarchive/openlibrary-client/master/olclient/schemata/edition.schema.json)). Work schema has no series field, only title, subtitle, authors, covers, subjects, description ([work schema](https://raw.githubusercontent.com/internetarchive/openlibrary-client/master/olclient/schemata/work.schema.json)). The Search API (preferred) returns work-level and, via `fields=editions`, edition-level data in batch ([Search API](https://openlibrary.org/dev/docs/api/search)); its Solr schema "is not guaranteed to be stable" ([same page](https://openlibrary.org/dev/docs/api/search)).

- Series: free-text edition field only; no series entity or position number found in the schemas read.
- Narrator: no dedicated field; credit would appear only as free text in `contributions`.
- Duration: no field in the edition schema read.
- Audiobook as a type: `physical_format` is free text; no audiobook-specific guidance was found in the pages read.
- Cover: `https://covers.openlibrary.org/b/$key/$value-$size.jpg` with key one of ISBN, OCLC, LCCN, OLID, ID and size S/M/L; returns a blank image unless `?default=false` ([Covers API](https://openlibrary.org/dev/docs/api/covers)).

**Auth.** None. The docs ask apps to register their use-case ([Developer Center](https://openlibrary.org/developers/api)).

**Rate limits.** Anonymous 1 request/second; identified requests (User-Agent naming the app plus contact email) 3 requests/second ([Developer Center](https://openlibrary.org/developers/api)). Cover lookups by keys other than cover ID and OLID (so including ISBN) are limited to 100 requests per IP per 5 minutes, beyond which the service returns 403 ([Covers API](https://openlibrary.org/dev/docs/api/covers)).

**Terms of use.** APIs "are not intended to serve as a bulk data backend or high-traffic commercial infrastructure". The page asks callers to cache responses, identify with a User-Agent, avoid HTML scraping, avoid "hundreds of single-book requests (use search.json for batch results)", and says violations "may result in aggressive rate limiting or blocking" ([Developer Center](https://openlibrary.org/developers/api)). The covers API "is intended for displaying covers on public facing websites and not for bulk download" and asks callers not to crawl it ([Covers API](https://openlibrary.org/dev/docs/api/covers)). A licensing page is linked from the Developer Center, but it could not be fetched; the data licence is therefore a gap (see Gaps).

**Bulk alternative.** Monthly dumps of editions (~9.2 GB), works (~2.9 GB), authors (~0.5 GB), all types (~12.4 GB) as tab-separated files with JSON records ([Data Dumps](https://openlibrary.org/developers/dumps)). The docs steer "bulk access" there rather than the API ([Developer Center](https://openlibrary.org/developers/api)). No rolling monthly cover dump exists ([same dumps page](https://openlibrary.org/developers/dumps)).

**Reliability and gaps.** The legacy Books API (the one in `src/services/metadata.py`) is described as a legacy endpoint that "may be phased out in the future" and the Developer Center says the legacy JSON API "is deprecated and preserved for backward compatibility" ([Books API](https://openlibrary.org/dev/docs/api/books), [Developer Center](https://openlibrary.org/developers/api)). Coverage of audiobook editions was not tested.

## Google Books API

**Identifiers.** Volume ID is the native key. `q=` supports `intitle:`, `inauthor:`, `inpublisher:`, `subject:`, `isbn:`, `lccn:`, `oclc:` ([Using the API](https://developers.google.com/books/docs/v1/using)). `industryIdentifiers[]` types are ISBN_10, ISBN_13, ISSN, OTHER ([Volumes reference](https://developers.google.com/books/docs/v1/reference/volumes)).

**Fields.** `volumeInfo`: title, subtitle, authors[], publisher, publishedDate, description (HTML), industryIdentifiers, pageCount, dimensions, printType (BOOK or MAGAZINE), categories, averageRating, ratingsCount, language (ISO 639-1), imageLinks (smallThumbnail ~80 px, thumbnail ~128, small ~300, medium ~575, large ~800, extraLarge ~1280). `saleInfo.isEbook`, `accessInfo.epub/pdf` availability and viewability ([Volumes reference](https://developers.google.com/books/docs/v1/reference/volumes)). The published reference page does not list series, narrator, or duration. The machine-readable discovery document (revision 20261119) does define `volumeInfo.seriesInfo` (`bookDisplayNumber`, `volumeSeries[]` with `seriesId`, `orderNumber`, `seriesBookType`) and a `Series` resource, but no narrator or duration properties ([discovery document](https://www.googleapis.com/discovery/v1/apis/books/v1/rest)). Whether `seriesInfo` is populated in practice was not verified (live calls were refused, below).

**Auth.** Every request must identify the app: an API key for public data, or OAuth 2.0 for private data ([Using the API](https://developers.google.com/books/docs/v1/using)). Observed 2026-12-02: a keyless `volumes?q=isbn:...` request returned HTTP 429 `RESOURCE_EXHAUSTED`, quota metric `books.googleapis.com/default`, limit `defaultPerDayPerProject`, `quota_limit_value: 0`, consumer a shared project number ([live response](https://www.googleapis.com/books/v1/volumes?q=isbn:9780140328721&maxResults=1)). This came from the sandbox's egress, so it may not reproduce elsewhere. It suggests keyless calls fall under a shared project quota, but the docs do not say so. The existing code sends no key.

**Rate limits.** Quota is tied to the key's project ([Using the API](https://developers.google.com/books/docs/v1/using)); the numeric default quota was not stated on the pages read, so it is a gap.

**Terms of use.** "You may not charge users any fee for the use of your application, unless you have entered into a separate agreement with Google or obtained Google's written permission." Callers must remove infringing content on request and publish contact info for rights holders, plus the Google APIs Terms of Service ([Terms of Service](https://developers.google.com/books/terms)). Results are location-dependent: content "is restricted based on your server or client application's IP address" ([Using the API](https://developers.google.com/books/docs/v1/using)).

**Gaps.** No audiobook modelling in the documented resource; no narrator or duration anywhere in the schema.

## Hardcover

Primary-source note: `docs.hardcover.app` returned a Cloudflare challenge to the sandbox (HTTP 403), so page text was read from Hardcover's own docs source repository ([hardcover-docs](https://github.com/hardcoverapp/hardcover-docs)), files named below. The rendered pages are at the matching `docs.hardcover.app` URLs.

**Identifiers.** GraphQL API at `https://api.hardcover.app/v1/graphql`. The same API powers the website and mobile apps ([Getting Started](https://docs.hardcover.app/api/getting-started/); source [Getting-Started.mdx](https://raw.githubusercontent.com/hardcoverapp/hardcover-docs/main/src/content/docs/api/Getting-Started.mdx)). Editions expose `isbn_10`, `isbn_13`, `asin` ("Amazon ID (ASIN)"), `id`, `book_id`, and the docs' own example queries editions `where: {isbn_13: {_eq: "..."}}` ([Editions schema](https://docs.hardcover.app/api/graphql/schemas/editions); source [Editions.mdx](https://raw.githubusercontent.com/hardcoverapp/hardcover-docs/main/src/content/docs/api/GraphQL/Schemas/Editions.mdx)). A Book is the conceptual work, an Edition a specific published version ([same page](https://docs.hardcover.app/api/graphql/schemas/editions)). Text search (Typesense) covers books, authors, series and more; book search defaults to fields `title,isbns,series_names,author_names,alternative_titles` ([Searching guide](https://docs.hardcover.app/api/guides/searching); source [Searching.mdx](https://raw.githubusercontent.com/hardcoverapp/hardcover-docs/main/src/content/docs/api/guides/Searching.mdx)). Querying by ASIN is not shown in the examples read, though `asin` is a documented edition field.

**Fields (ebook and audiobook).**
- Edition: `title`, `subtitle`, `pages`, `release_date`, `publisher`, `language`, `edition_format` ("hardcover, paperback, ebook, audiobook"), `reading_format_id` (1 Physical, 2 Audio, 3 Both, 4 Ebook), `audio_seconds` ("Audiobook duration in seconds"), `cached_contributors`, `cached_image`, `images`, `book_mappings` (external platform mappings) ([Editions schema](https://docs.hardcover.app/api/graphql/schemas/editions)).
- Book: `audio_seconds`, `default_audio_edition`, `default_cover_edition`, `book_series`, `featured_book_series`, `cached_featured_series`, `contributions`, `cached_image`; book search also exposes `featured_series_position`, `has_audiobook`, `has_ebook`, `isbns` ([Books schema](https://docs.hardcover.app/api/graphql/schemas/books); [Searching guide](https://docs.hardcover.app/api/guides/searching)).
- Narrator: contributions carry a role; the documented contribution types include Author, Illustrator, Translator, Editor, Narrator ("Narrated the audiobook version") ([Contributions schema](https://docs.hardcover.app/api/graphql/schemas/contributions); source [Contributions.mdx](https://raw.githubusercontent.com/hardcoverapp/hardcover-docs/main/src/content/docs/api/GraphQL/Schemas/Contributions.mdx)).
- Series: its own entity with `name`, `books_count`, `primary_books_count`, `is_completed`, `identifiers`, `author`, linked through `book_series` ([Series schema](https://docs.hardcover.app/api/graphql/schemas/series); source [Series.mdx](https://raw.githubusercontent.com/hardcoverapp/hardcover-docs/main/src/content/docs/api/GraphQL/Schemas/Series.mdx)). The position field inside `book_series` was not read (that page returned 404), so the shape of series position is a gap beyond search's `featured_series_position`.
- Cover: image objects with URLs; images "are uploaded by users on the internet" ([Getting Started](https://docs.hardcover.app/api/getting-started/)).

**Auth.** Required: a Personal Access Token created in account settings, sent as a Bearer token (an unauthenticated POST to the endpoint returned `No Authorization header`, live). Tokens have an expiration and scopes; tokens issued before August 2026 behave like `all`. Docs recommend OAuth for apps whose users sign in, and say never to ask a user to paste a PAT into an app ([Getting Started](https://docs.hardcover.app/api/getting-started/)). Implication for a self-hosted household app: each household must create and store its own token. The API root also says to create a token in settings ([api.hardcover.app](https://api.hardcover.app/)).

**Rate limits.** Free plan: 5,000 requests/day, burst 10, 60 per minute. Supporter plan: 50,000/day, burst 15, 60/min. Each top-level GraphQL field counts as one request; aliases count separately. Queries time out at 30 s, search queries at 2 s. Responses carry `RateLimit` headers and `Retry-After` on 429. Increases are available on request for public-good projects; commercial limits are "being built out" ([Getting Started](https://docs.hardcover.app/api/getting-started/)). Several filters (`_like`, `_ilike`, `_regex`, and others) are disabled ([same page](https://docs.hardcover.app/api/getting-started/)).

**Terms of use.** API is "currently in beta", "heavily in flux", and Hardcover "may reset tokens without notice". Users own their data; the API may not be used to access someone else's data. Commercial or publicly accessible products "may not use data owned by users" (libraries, reviews, lists and so on). "By using the API, you agree not to use to train large language models that are made publicly available or used commercially." A user-agent describing the script is recommended. Public use of images needs a DMCA takedown policy ([Getting Started](https://docs.hardcover.app/api/getting-started/)). The Hardcover policies page it links to was not reachable, so the data licence text is a gap; the docs state Hardcover makes "no copyright or proprietary rights over this data" and it is used "at your own risk" ([same page](https://docs.hardcover.app/api/getting-started/)).

**Reliability.** Beta status and the roadmap note on API changes (OAuth, max query depth 3, client-side use) are the stated stability risks ([Getting Started](https://docs.hardcover.app/api/getting-started/)). An edition's `source` field is documented as "Data source (OpenLibrary, manual, etc.)", so some records originate from Open Library or manual entry ([Editions schema](https://docs.hardcover.app/api/graphql/schemas/editions)).

## Audnexus (Audible metadata)

**Identifiers.** Keyed by Audible ASIN: `GET https://api.audnex.us/books/{ASIN}?region=us` with regions au, ca, de, es, fr, in, it, jp, us, uk (default us). Also `/books/{ASIN}/chapters`, `/authors?name=...`, `/authors/{ASIN}`, `/books/{ASIN}/history`, `/books/{ASIN}/artwork`. There is no endpoint documented for ISBN lookup or title search ([OpenAPI spec embedded in the project's pre-rendered docs](https://raw.githubusercontent.com/laxamentumtech/audnexus/main/docs/index.html), spec version 1.11.0). Responses distinguish books from podcasts (`CONTENT_TYPE_MISMATCH`, `REGION_UNAVAILABLE`, `NOT_FOUND`) ([README](https://raw.githubusercontent.com/laxamentumtech/audnexus/main/README.md)).

**Fields.** Book object: `asin`, `title`, `subtitle`, `authors[]`, `narrators[]`, `description`, `summary`, `publisherName`, `releaseDate`, `copyright`, `language`, `region`, `isbn`, `formatType`, `literatureType` (fiction/nonfiction), `genres[]`, `image` (URI), `rating`, `ratings` (counts and star distribution), `runtimeLengthMin`, `seriesPrimary` and `seriesSecondary` (each with `asin`, `name`, `position`, `position` is a string), `isAdult`. Required properties: asin, authors, description, formatType, language, publisherName, rating, region, releaseDate, runtimeLengthMin, summary, title. Chapters object adds `chapters[]`, `runtimeLengthMs/Sec`, brand intro/outro durations; its endpoint needs Audible device credentials on the server operator's side ([spec](https://raw.githubusercontent.com/laxamentumtech/audnexus/main/docs/index.html); [README](https://raw.githubusercontent.com/laxamentumtech/audnexus/main/README.md)). `isbn` is optional and not a lookup key.

**Auth.** None is described for the public API in the spec (`servers: https://api.audnex.us, Public API`). Admin and metrics endpoints use tokens ([spec](https://raw.githubusercontent.com/laxamentumtech/audnexus/main/docs/index.html)).

**Rate limits and terms.** The README defines `RATE_LIMIT_EXCEEDED` (429) and, for self-hosted deployments, `MAX_REQUESTS` default 100 per minute per source ([README](https://raw.githubusercontent.com/laxamentumtech/audnexus/main/README.md)). Limits and terms of use of the public instance `api.audnex.us` are not stated in the sources read: gap. The code is licensed GPL v3 (spec info and [LICENSE](https://raw.githubusercontent.com/laxamentumtech/audnexus/main/LICENSE)); that licence covers the software, not Audible-derived data.

**Self-hosting option.** The project can be run privately: it needs MongoDB 6.0+ and Redis (and Bun), with optional Audible device keys for chapters ([README](https://raw.githubusercontent.com/laxamentumtech/audnexus/main/README.md)). For a household that is heavier infrastructure than the app itself.

**Reliability.** `GET https://api.audnex.us/health` returned `{"status":"healthy",...,"database":true,"redis":true}` on 2026-12-02 ([live response](https://api.audnex.us/health)); the README links a status page (`status.audnex.us`, not fetched). The README states: "Looking for audiobook metadata? Check out AudiobookDB ... the successor to this API ... New projects should start there; audnexus remains online and maintained." AudiobookDB (`audiobookdb.org`) is outside the permitted hosts and was not assessed ([README](https://raw.githubusercontent.com/laxamentumtech/audnexus/main/README.md)). The project is an aggregator of Audible data rather than a first-party Audible API.

## MusicBrainz

Relevance: a music-oriented database. Its documented release-group secondary types include "audiobook" and "spokenword" ([MusicBrainz API](https://musicbrainz.org/doc/MusicBrainz_API)).

- Identifiers: MBIDs; non-MBID lookups documented on the API page are disc ID, ISRC, ISWC; no ISBN or ASIN lookup appears in that list ([MusicBrainz API](https://musicbrainz.org/doc/MusicBrainz_API)).
- Auth: none for reads; "you must have a meaningful user-agent string" ([same](https://musicbrainz.org/doc/MusicBrainz_API)).
- Rate limit: no more than one call per second per client application; IP may be blocked otherwise; global cap 300 requests/second; blocked requests get HTTP 503 ([API](https://musicbrainz.org/doc/MusicBrainz_API), [Rate Limiting](https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting)).
- Terms: "Non-commercial use of this web service is free"; commercial use needs a plan ([API](https://musicbrainz.org/doc/MusicBrainz_API)). Polling for changes is discouraged ([Rate Limiting](https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting)).
- Not verified: whether audiobook release data includes narrator, series, or duration, how well audiobooks are covered, and search by ASIN or barcode. Follow-up pages (Search, Release, Release Group Type, Data License, Amazon ASIN) returned a browser challenge to the sandbox. Treat MusicBrainz as a possible secondary source for audio, with coverage unknown.

## Other candidates considered

No other primary source was in the permitted host list, so none was assessed. Candidates seen referenced but not read: Audible's own API (no official public API doc was found), Goodreads, Library of Congress, WorldCat/OCLC, ISBNdb, Wikidata, AudiobookDB. Hardcover, Google Books and Open Library each cross-list some of these (Open Library `identifiers` list goodreads/LCCN/OCLC; Hardcover `book_mappings`), which can be used for cross-referencing but is not a lookup by itself.

## Gaps

1. Open Library data licence and Terms of Use page (`openlibrary.org/developers/licensing`): not fetchable (no HTTP response). Statements about reuse rights are left out.
2. Google Books numeric default quota and per-second limits: not on the pages read. Series population in real data: not verified (live calls returned 429).
3. Hardcover: `docs.hardcover.app` blocked by a Cloudflare challenge; read from the docs repo source instead. The `book_series` schema page (series position field) returned 404 at the path tried. Policies page `hardcover.app/policies` unreachable. ASIN filter query not shown in examples.
4. Audnexus: public-instance rate limits and data terms undocumented in sources read; `audnex.us` (rendered docs site) and `audiobookdb.org` blocked; no live ASIN sample fetched.
5. MusicBrainz: search, release, release-group-type, licence and ASIN pages blocked by a browser challenge; audiobook coverage, narrator/series modelling, and ISBN/ASIN lookup unverified.
6. Open Library audiobook coverage: not verified beyond one probe; no field for narrator or duration found.
7. No cross-source coverage test (same set of real ISBNs/ASINs against each source) was done; the claims above are from documentation and schemas, not measured hit rates.
