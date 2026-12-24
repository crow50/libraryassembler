# Running LibraryAssembler in a container

The image holds the web pages, the API and the MCP path on port 8000, in one process (ADR 0004).

    docker build -t libraryassembler .
    docker run -d --name libraryassembler -p 8000:8000 -v libraryassembler-data:/data libraryassembler
    curl http://127.0.0.1:8000/api/health

- **Data.** Everything the library keeps lives in /data: the SQLite database today and, from slice 2, config.toml.
  Mount a volume there. Settings are edited in that file, not set through environment variables (ADR 0006).
- **Not root.** The process runs as uid 10001; a bind mount at /data has to be writable by that user.
- **Start-up.** The container brings the database schema up to date, then starts the server, so an upgrade is a new
  image on the same volume.
- **Temporary start command.** The server is meant to start with "libraryassembler serve", which today listens only on
  127.0.0.1, and ADR 0006 gives host and port no environment override, only config.toml, which does not exist yet.
  Until it does, the image starts the same ASGI app with uvicorn on every interface, one worker, no proxy headers,
  as serve() does. The Dockerfile says where to switch back.
- **PostgreSQL.** The driver is installed. Point DATABASE_URL at the server; ADR 0004 says PostgreSQL is not yet
  advertised as supported.

## Dependencies

requirements.lock pins every dependency with its hash, and the image installs it with --require-hashes. It is
compiled from pyproject.toml on Python 3.11, the version the image and CI use:

    docker run --rm -v "$PWD:/w" -w /w python:3.11-slim sh -c \
      "pip install pip-tools && pip-compile --generate-hashes --extra postgres --strip-extras -o requirements.lock pyproject.toml"

Renovate proposes updates to it. Recompile it by hand whenever pyproject.toml's dependencies change; nothing in CI
checks that the two agree yet.
