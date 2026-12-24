# Running LibraryAssembler in a container

The image holds the web pages, the API and the MCP path on port 8000, in one process (ADR 0004).

    docker build -t libraryassembler \
      --build-arg COMMIT="$(git rev-parse HEAD)" --build-arg COMMIT_DATE="$(git log -1 --format=%cs)" .
    docker run -d --name libraryassembler -p 8000:8000 -v libraryassembler-data:/data libraryassembler
    curl http://127.0.0.1:8000/api/v1/health

- **Data.** Everything the library keeps lives in /data: the SQLite database, config.toml and the session key.
  Mount a volume there. Startup settings are edited in config.toml, not set through environment variables (ADR 0006).
- **Not root.** The process runs as uid 10001; a bind mount at /data has to be writable by that user.
- **Start-up.** The container brings the database schema up to date, then starts the server, so an upgrade is a new
  image on the same volume.
- **Start command.** The container runs `libraryassembler serve` like any install. The first time a volume starts,
  the entrypoint (docker-entrypoint.sh) sets `host = "0.0.0.0"` in /data/config.toml so the port can be reached from
  outside, and leaves a marker file; after that config.toml is yours to edit and is never touched again. Nothing
  overrides it, as ADR 0006 says, so the host, port, base URL and trusted proxies are changed in that file and the
  container restarted.
- **Version.** The image has no git, so the build is given the commit (`COMMIT`, `COMMIT_DATE`); CI passes them and
  checks the health answer names the commit. Built without them the image reports "unknown".
- **PostgreSQL.** The driver is installed. Set `database_url` in config.toml to the server; ADR 0004 says PostgreSQL is not yet
  advertised as supported.

## Dependencies

requirements.lock pins every dependency with its hash, and the image installs it with --require-hashes. It is
compiled from pyproject.toml on Python 3.11, the version the image and CI use:

    docker run --rm -v "$PWD:/w" -w /w python:3.11-slim sh -c \
      "pip install pip-tools && pip-compile --generate-hashes --extra postgres --strip-extras -o requirements.lock pyproject.toml"

Renovate proposes updates to it. Recompile it by hand whenever pyproject.toml's dependencies change (delete the old
file first, or pip-compile holds the old pins and may find no solution); nothing in CI checks that the two agree yet.
