# LibraryAssembler

A household's digital media library that both **organizes the files it holds** and **automatically retrieves the ones it is missing**, in the manner of the Sonarr and Radarr ("arr") family of tools. It manages ebooks and audiobooks, each audiobook as its own media.

> **Status: working, and still being built.** The parts of v1 listed below run today. The parts listed under "Not built yet" do not. Retrieval needs services you set up yourself (an indexer source and a download client), and it has not been tested against every indexer, so expect rough edges there.

## What it does today

- **Keeps a library of ebooks and audiobooks**, each audiobook as its own media. Metadata comes from Open Library (ebooks) and Audnexus (audiobooks), and covers are fetched by the server once and served from the library, so the browser never contacts another host.
- **Takes files in.** Upload them in the browser or through a drop folder. Each file is identified, placed in a canonical folder layout, and every move is written to a journal, so a move, a whole arrival or a metadata edit can be undone. A removed copy goes to a recycle area and can be restored. An admin can also delete a book for good, with a box to delete its files from disk too (off by default).
- **Asks you when it is not sure.** The Review page shows what the library could not place with the evidence side by side: confirm, search again, pick, enter by hand, replace a held copy, or leave it. Every decision has an undo line.
- **Lets you correct it.** Titles, authors, narrators, publisher, year, language, series and covers can be set by hand (a value you set is kept against a later refresh and can be taken back); Refresh asks Open Library by ISBN and Audnexus by ASIN.
- **Finds what is missing.** Mark a book wanted, or add it from the Add page. The library searches your indexers through Prowlarr (or Newznab and Torznab indexers added by hand), hands the release to SABnzbd or qBittorrent, and files the finished download. A download that went wrong can be marked failed, which blocks that release and searches again. A better release can replace a held copy, and an optional setting (off to begin with) upgrades automatically until a format you choose. [docs/retrieval-setup.md](docs/retrieval-setup.md) lists what to run.
- **Asks for many at once.** Paste or upload a want list; nothing is wanted until you confirm the matches.
- **Follows authors and series.** New entries become wanted automatically or are offered as suggestions, and the back catalogue is taken only when you confirm a backfill. A series pack is matched to a wanted series and split on import.
- **Previews bulk changes.** Renaming held copies to a new folder layout goes through a bulk preview: it lists what would move, lets you leave groups out, moves with a journal and can be undone as a whole.
- **Serves your ebooks to reader apps** over OPDS 1.2 at `/opds/`, signed in with your member name and a read-only API key ([docs/opds.md](docs/opds.md)).
- **Backs itself up.** Settings > System has Back up now, a schedule (off, daily or weekly) and how many to keep; a failed scheduled backup is shown and sent to your notification targets.
- **Sends notifications** to the places an admin sets up, through Apprise.
- **Records who did what.** Every consequential event, from a metadata edit to a placed file, is shown in History with the member or API key behind it.
- **Has a JSON API and an MCP server** at `/api/v1` and `/mcp`, with API keys scoped read-only or read-write ([docs/for-agents.md](docs/for-agents.md)).
- **Runs in a container at home.** The image is published to `ghcr.io/crow50/libraryassembler` on every change to its inputs. See [docs/docker.md](docs/docker.md) and `compose.yaml`; CI builds the image, starts it and checks it answers.

## Not built yet

- Adopting an existing library, such as a Calibre library, in bulk, and relocating a library to a new root. The bulk preview exists but only renames. The decision is in [ADR 0002](docs/adr/0002-adoption-moves-files-by-default.md).
- Hardcover as a metadata source (it needs a token).
- Proof against real use. Retrieval has not been run end to end against a real indexer by the household, OPDS has not been tried in a reader app and notifications have not been tried against a real phone or chat service.
- Comics and magazines, which are outside v1.
- PostgreSQL as a supported target. The test suite runs on both engines in CI, but SQLite is the only one advertised.

## How it is kept safe

- Passwords are hashed with Argon2, forms are CSRF protected, and there is no default login: the first admin is created with a one-time setup code printed to the console.
- The data directory is created owner-only, and every start warns if the database, `config.toml` or the key file can be read by others.
- API keys are shown once and stored only as a hash. The OPDS catalogue takes a read-only key only: a read-write key or a member password is refused. A wrong, revoked or expired key slows the client address that sent it, and a key is limited to 120 calls a minute ([docs/api.md](docs/api.md)).
- An agent cannot replace or remove a copy, merge, undo, adopt a library or change settings through the API or MCP server; those stay in the pages.
- CI runs the tests on SQLite and PostgreSQL, Semgrep, Gitleaks (with a rule for the `la_` key prefix) and a Dockerfile lint, image build and SBOM ([docs/ci.md](docs/ci.md)).

## Where the decisions are

Read these before changing anything. They are the source of truth, and where another file disagrees, they win.

- **[The v1 spec, issue #69](https://github.com/crow50/libraryassembler/issues/69):** scope, standing rules, behaviour by component, screens, settings and the implementation slices.
- **[CONTEXT.md](CONTEXT.md):** the glossary. Words such as *media*, *copy*, *source*, *provider*, *review* and *needs attention* mean one thing each.
- **[docs/adr/](docs/adr):** the architecture decisions, numbered 0001 to 0009.
- **[docs/api.md](docs/api.md):** the decided values for the JSON API, API keys and the MCP server.
- **[docs/opds.md](docs/opds.md):** reading ebooks in an app over OPDS.
- **[docs/daily-testing.md](docs/daily-testing.md):** what to try day to day and how to report it.
- **[docs/opds.md](docs/opds.md):** reading ebooks in a reader app over OPDS 1.2, signing in with a read-only key.
- **[docs/research/](docs/research):** the research behind the decisions (indexers and clients, metadata sources, layout conventions, other apps).
- **[AGENTS.md](AGENTS.md):** how agents work in this repository, including the provenance (W3C PROV-DM) and truth discovery rules.

## What it is built on

- **One process, one package.** Flask serves the web and in-process worker threads run the loops. All work state is in the database, so a restart loses nothing ([ADR 0004](docs/adr/0004-sqlite-default-portable-by-construction.md)).
- **SQLite by default, portable by construction.** The schema and queries avoid SQLite-only SQL so PostgreSQL stays possible, and ADR 0004 has the test suite run on both engines in CI (ticket #80). PostgreSQL is not yet advertised as a supported target. Alembic owns the schema.
- **Server-rendered pages.** Jinja templates, form posts and redirects, with htmx vendored in the package and no CDN ([ADR 0005](docs/adr/0005-server-rendered-ui.md)). There is no React app and no Node build.
- **A versioned JSON API and an MCP server in the same process**, both thin fronts over one service layer ([ADR 0009](docs/adr/0009-api-mcp-and-agent-integration.md)).
- **Provenance and truth discovery.** Every consequential event is an activity on one shared spine modelled on W3C PROV-DM ([ADR 0003](docs/adr/0003-one-shared-provenance-spine.md)), and conflicting metadata is resolved by truth discovery ([ADR 0008](docs/adr/0008-truth-discovery-for-conflicting-metadata.md)).

Comics and magazines are not part of v1; the model is kept so that they could be added as further kinds later ([ADR 0001](docs/adr/0001-audiobook-is-its-own-media.md)).

## Quick start (development)

You need Python 3.11 or newer.

```bash
git clone https://github.com/crow50/libraryassembler.git
cd libraryassembler
python3 -m venv venv
source venv/bin/activate
pip install -e ".[dev]"
```

Create the database and start the server:

```bash
libraryassembler init-db
libraryassembler serve
```

The first time, the library has no admin, and each start prints a one-time **setup code** to the console (standard output, never the log file; under Docker it is in the container's logs). Open `/setup`, enter the code and choose a name and password for the first admin. The page is gone once an admin exists. Restoring from a backup instead? Read [docs/restore.md](docs/restore.md) first.

Then check it: `curl http://127.0.0.1:8000/api/v1/health` answers `{"status":"ok"}`; every page asks for a sign-in. `serve` runs the whole app, the web pages, the API and the MCP server, as one process on one port, with a single worker ([ADR 0004](docs/adr/0004-sqlite-default-portable-by-construction.md)); it refuses to start with more. The host, port and base URL are in `config.toml` (see below). The Flask development server (`flask --app libraryassembler.app run`) is for development and tests only.

### The data directory and configuration

The app keeps its state in one **data directory**: `$LIBRARYASSEMBLER_HOME` (or `libraryassembler --home DIR ...`) if set, otherwise `~/.local/share/libraryassembler` (or `$XDG_DATA_HOME/libraryassembler`). It is created for its owner alone (the directory, the database, `config.toml` and the key file are 0700 or 0600), and every start warns if any of them can be read by others, because the directory holds secrets in plain text (ADR 0006). It holds the SQLite database `libraryassembler.db`, `config.toml` and `session.key`, and should be on local disk, not a network mount. `session.key` is the session signing key, made once on the first start, so a restart does not sign everyone out; `SECRET_KEY` in the environment overrides it, and only it.

Startup configuration is `config.toml` in that directory ([ADR 0006](docs/adr/0006-settings-in-one-place-secrets-in-the-database.md)). The first start writes it with every key spelled out and a line saying what each is, and the library never rewrites it: you edit it by hand and restart. A file that is not TOML, a key it does not know, or a value that will not do stops startup and names the problem. The keys are `database_url`, `host`, `port`, `log_level`, `base_url`, `trusted_proxies` and `proxy_header`. A `database_url` for SQLite that is not an absolute path is inside the data directory, so a restored backup finds its database wherever it is put. Nothing overrides the file: an environment variable does not (only `SECRET_KEY` overrides the session signing key, and nothing else). Household settings (roots, formats, the API switch) are in the database, in the Settings pages, not here.

### Backup and restore

`libraryassembler backup /path/to/backups`, the Back up now button on Settings > System and the schedule there all make a consistent copy of the database (while the library runs), `config.toml` and the session key in a new owner-only folder. A backup is never offered for download, and it holds every secret in plain text. Restoring is a command-line step before the first start; the steps are in [docs/restore.md](docs/restore.md).

### Signing in through a proxy (optional)

If the household runs Authelia or Authentik in front of the library, the proxy can sign members in: it names the username in a header (`Remote-User` by default), and the library signs in the member of that name. It is off until proxy addresses are listed (`trusted_proxies`, with `proxy_header` for another header name), it believes the header only from those addresses, it never creates a member, and it never signs in an API call. Every member keeps a password too. Signing out of the library does not sign you out of the proxy: you are signed in again on the next page. Both are keys of `config.toml` (`trusted_proxies`, `proxy_header`).

### Tests and lint

```bash
pytest
flake8 src tests
```

## Contributing

Work is cut into tickets from the spec; see [CONTRIBUTING.md](CONTRIBUTING.md) and [AGENTS.md](AGENTS.md). Open an [issue](https://github.com/crow50/libraryassembler/issues) to propose a change, and a pull request per ticket.

## License

GNU General Public License v3.0 (GPL-3.0). See [LICENSE](LICENSE). Vendored browser assets keep their own licences, stored beside them.
