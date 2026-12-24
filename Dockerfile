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
# The running version is the commit being built, stamped at build time and never typed in (AGENTS.md). The image has
# no git, so the build is told: --build-arg COMMIT=<sha> --build-arg COMMIT_DATE=<YYYY-MM-DD>. Without them the image
# reports "unknown", which is a build to fix, not a version to invent.
ARG COMMIT=""
ARG COMMIT_DATE=""
RUN rm -f src/libraryassembler/_build_info.json \
    && if [ -n "$COMMIT" ] && [ -n "$COMMIT_DATE" ]; then \
        printf '{"date": "%s", "commit": "%s"}\n' "$COMMIT_DATE" "$COMMIT" > src/libraryassembler/_build_info.json; \
    fi
RUN pip install --no-cache-dir --no-deps --prefix=/install .

# Runtime stage: no build tools, no pip cache, not root.
FROM python:3.11-slim@sha256:d53230baf257e695b3d3096b8bfe47bb24ebde171eb74b9d3c5164cf017849cf
COPY --from=build /install /usr/local

# The data directory (ADR 0004): the SQLite database, config.toml (ADR 0006), the key file. Mount a volume here.
ENV LIBRARYASSEMBLER_HOME=/data \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin librarian \
    && mkdir -m 0700 /data && chown librarian /data
USER 10001
VOLUME /data
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=3)"]

# Brings the schema up to date, makes the server listen on every interface the first time this volume starts (the
# entrypoint says how), then runs "libraryassembler serve": one worker, as ADR 0004 says.
COPY --chmod=0755 docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
CMD ["/usr/local/bin/docker-entrypoint.sh"]
