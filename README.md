# LibraryAssembler

A household's digital media library that both **organizes the files it holds** and **automatically retrieves the ones it is missing**, in the manner of the Sonarr and Radarr ("arr") family of tools. It manages ebooks and audiobooks, each audiobook as its own media.

> **Status: early.** The v1 design is settled and implementation is in its first slice (groundwork). The running app today is a landing page and a health check; there is nothing to organize a library with yet.

## Where the decisions are

Read these before changing anything. They are the source of truth, and where another file disagrees, they win.

- **[The v1 spec, issue #69](https://github.com/crow50/libraryassembler/issues/69):** scope, standing rules, behaviour by component, screens, settings and the implementation slices.
- **[CONTEXT.md](CONTEXT.md):** the glossary. Words such as *media*, *copy*, *source*, *provider*, *review* and *needs attention* mean one thing each.
- **[docs/adr/](docs/adr):** the architecture decisions, numbered 0001 to 0009.
- **[docs/api.md](docs/api.md):** the decided values for the JSON API, API keys and the MCP server.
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

Then check it: `curl http://127.0.0.1:8000/api/v1/health` answers `{"status":"ok"}`; every page asks for a sign-in. `serve` runs the whole app, the web pages, the API and the reserved MCP path, as one process on one port, with a single worker ([ADR 0004](docs/adr/0004-sqlite-default-portable-by-construction.md)); it refuses to start with more. The host, port and base URL are placeholders until `config.toml` exists (see below). The Flask development server (`flask --app libraryassembler.app run`) is for development and tests only.

### The data directory and configuration

The app keeps its state in one **data directory**: `$LIBRARYASSEMBLER_HOME` if set, otherwise `~/.local/share/libraryassembler` (or `$XDG_DATA_HOME/libraryassembler`). The SQLite database `libraryassembler.db` is created there. It should be on local disk, not a network mount.

Startup configuration is decided to live in a `config.toml` at the root of the data directory, written once and never rewritten, with household settings held in the database ([ADR 0006](docs/adr/0006-settings-in-one-place-secrets-in-the-database.md)). That file is not implemented yet (it belongs to slice 2 of the spec). Until then the app reads a few environment variables (`DATABASE_URL`, `SECRET_KEY`, `LIBRARYASSEMBLER_HOME`, and others listed in `src/libraryassembler/config.py`); they are a stopgap, not the design.

### Signing in through a proxy (optional)

If the household runs Authelia or Authentik in front of the library, the proxy can sign members in: it names the username in a header (`Remote-User` by default), and the library signs in the member of that name. It is off until proxy addresses are listed (`trusted_proxies`, with `proxy_header` for another header name), it believes the header only from those addresses, it never creates a member, and it never signs in an API call. Every member keeps a password too. Signing out of the library does not sign you out of the proxy: you are signed in again on the next page. Until `config.toml` exists (slice 2) these two settings can only be set in code, in `AppConfig`.

### Tests and lint

```bash
pytest
flake8 src tests
```

## Contributing

Work is cut into tickets from the spec; see [CONTRIBUTING.md](CONTRIBUTING.md) and [AGENTS.md](AGENTS.md). Open an [issue](https://github.com/crow50/libraryassembler/issues) to propose a change, and a pull request per ticket.

## License

GNU General Public License v3.0 (GPL-3.0). See [LICENSE](LICENSE). Vendored browser assets keep their own licences, stored beside them.
