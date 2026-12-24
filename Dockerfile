# syntax=docker/dockerfile:1

# LibraryAssembler as one container: the web pages, the API and the MCP path on one port, one process (ADR 0004).
# Python 3.11 is the version CI tests (.github/workflows/ci.yml).

# Build stage: install the locked dependencies, each checked against its hash, then the package itself.
# requirements.lock is compiled from pyproject.toml (docs/docker.md says how); Renovate keeps it current.
FROM python:3.11-slim@sha256:d53230baf257e695b3d3096b8bfe47bb24ebde171eb74b9d3c5164cf017849cf AS build
WORKDIR /build
COPY requirements.lock ./
RUN pip install --no-cache-dir --require-hashes --prefix=/install -r requirements.lock
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir --no-deps --prefix=/install .

# Runtime stage: no build tools, no pip cache, not root.
FROM python:3.11-slim@sha256:d53230baf257e695b3d3096b8bfe47bb24ebde171eb74b9d3c5164cf017849cf
COPY --from=build /install /usr/local

# The data directory (ADR 0004): the SQLite database and, from slice 2, config.toml (ADR 0006). Mount a volume here.
ENV LIBRARYASSEMBLER_HOME=/data \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin librarian \
    && mkdir /data && chown librarian /data
USER 10001
VOLUME /data
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)"]

# TEMPORARY, until slice 2. "libraryassembler serve" is the supported way to start the server (ADR 0004), but it
# binds 127.0.0.1 and ADR 0006 gives host and port no environment override, only config.toml, which does not exist
# yet. A container is reachable only if the server listens on every interface, so this starts the same ASGI app
# with uvicorn directly. It mirrors serve(): one worker, and no proxy headers (the app trusts a forwarded address
# only from the proxies config.toml lists). When config.toml sets host and port, this becomes "libraryassembler serve".
CMD ["sh", "-c", "libraryassembler init-db && exec uvicorn --factory libraryassembler.asgi:create_asgi_app --host 0.0.0.0 --port 8000 --workers 1 --no-proxy-headers"]
