---
status: accepted
---

# SQLite by default, portable by construction, one process

LibraryAssembler is built new on the decided model; the prototype's tables and API are replaced, not migrated. Its state lives in a SQLite database by default, written so it also runs on PostgreSQL, and all background work runs in one process.

## Decisions

- **SQLite is the supported default and ships with no extra service.** The schema, queries and Alembic migrations are written to run on PostgreSQL too: no SQLite-only SQL, portable key and type choices, migrations tested on both engines. PostgreSQL is advertised as supported only once a test run against it exists; it is not designed first, and it is not a v1 requirement. The test suite runs on both engines in CI from the first implementation slice (decided Dec 21, 2026, spec #69).
- **Alembic owns the schema from the first release.** The new schema is the baseline. `Base.metadata.create_all` and `migrations/scripts/` are retired. The journal and provenance history are kept forever, so the database is never dropped and recreated.
- **One data directory** (the existing `LIBRARYASSEMBLER_HOME`, defaulting to a per-user location, not the package directory) holds the database, the metadata cache and logs. It is documented as local disk only, with a startup warning when it looks like a network mount. Library roots, staging and the recycle area stay with the library filesystem.
- **One process.** Flask serves the web and in-process worker threads run the loops (drop-folder poller, grab poller, scheduler, one move worker per filesystem, metadata lookup queue, adoption scans). All work state lives in the database, so a restart loses nothing. The loops are plain functions independent of the web layer, so a separate worker process is a deployment change later. Serve with a single worker process: more would duplicate the pollers.
- **The prototype is replaced wholesale.** `Book`, `MediaItem`, `IngestionJob`, the unused `User` and `LibraryItem` in `src/models.py`, `/api/books`, `/api/media`, `services/metadata.py` (nothing ported: providers are written fresh against the provider interface) and their tests are deleted. Kept: the Flask app factory, `AppConfig`, the session helpers, the CLI pattern and the health route.
- **Code is organized by glossary component** in one installable package: media and copy, provenance, metadata providers, retrieval, ingestion, organization. Provenance and the media model sit at the bottom; adapters sit behind interfaces. The stray top-level `services/` package goes away. Module interfaces are left to the spec.

## Considered Options

- **PostgreSQL required.** Rejected: a household would have to run a second service, and a library of 1k to 100k files fits SQLite.
- **SQLite only, no portability work.** Rejected: the arr apps now offer PostgreSQL as an upgrade because SQLite allows one writer at a time, and moving an existing install to it later is a manual, error-prone job. Keeping the schema portable from the start is cheap now and expensive later.
- **Both engines tested from v1.** First rejected for v1 (roughly doubles database testing before there is demand); superseded on Dec 21, 2026: the test suite runs on both engines in CI from the first implementation slice (spec #69).
- **A separate worker process or an external queue (Celery, Redis).** Rejected for v1: the arr apps run as one process, and SQLite's single writer fits it; durable state in the database keeps the split open.
- **Evolving the prototype tables in place.** Rejected: the decided model (media, copy, part, grab, release, journal, provenance) shares almost nothing with `Book` and `MediaItem`, there is no real data, and nothing outside the repo consumes the old API.

## Consequences

- No data migration is needed: the prototype holds only seed data. A household with real files brings them in through adoption.
- SQLite's single writer makes short transactions a rule for every worker.
- The portability rule is a standing constraint on every migration and query, not a one-time task.
- `docs/ARCHITECTURE.md` (PostgreSQL, React) and `docs/METADATA_STRATEGY.md` contradict the decisions and are removed or rewritten by the first implementation tickets.
