# Running LibraryAssembler at home in a container

The image holds the web pages, the API and the MCP path on port 8000, in one process (ADR 0004). The household runs
it in a container on a machine at home; it is not hosted for anyone else. `compose.yaml` in the repository root is the
example to start from, and every step below is checked by CI (`docker/compose-smoke.sh`).

## First start

1. Build the image (nothing is published to a registry; the commit it is built from is what Settings > System shows):

       COMMIT="$(git rev-parse HEAD)" COMMIT_DATE="$(git log -1 --format=%cs)" docker compose build

2. Make the folders the container uses, **as the user it will run as**, before the first start. Docker makes a missing
   folder as root, and the library then cannot write to it:

       mkdir -m 0700 data
       mkdir -p media/books media/audiobooks media/downloads

3. Write a `.env` file beside `compose.yaml` (or export the variables):

       LA_UID=1000        # id -u
       LA_GID=1000        # id -g
       LA_DATA=./data
       LA_MEDIA=./media   # one folder that holds books/, audiobooks/ and downloads/ (see below)

4. Start it and read the log for the **setup code**:

       docker compose up -d
       docker compose logs library

   The log says `Setup code: K7QM-2XPD-9TVA` and where to open the setup page. The code works once, is printed only
   here (never in a log file) and is new on each start until the first admin exists. Open the page, enter the code,
   and choose a name and password for the first admin. Everything else is set up from the Setup checklist.

TLS is left to your reverse proxy. By default the container's port is published on this machine only
(`127.0.0.1:8000`); set `LA_PORT=8000` to reach it directly on your network, and say in config.toml what address the
household uses (see below).

## What is mounted, and why

- **`/data`** (`LA_DATA`): the database, config.toml and the session key, created owner-only (ADR 0006). Nothing else
  is configured by environment variables; startup settings live in config.toml. Back this folder up (below), and keep it
  where only the household can read it: it holds every secret in plain text (the statement is at the end).
- **`/media`** (`LA_MEDIA`): one folder with the library roots and the download client's completed folder in it:
  `books/`, `audiobooks/` and `downloads/`. Set the roots under Settings > Library to `/media/books` and
  `/media/audiobooks`. **Keep the roots and the completed downloads on the same filesystem**, which is what mounting one
  folder that holds all of them guarantees. A torrent is then hardlinked into the library and keeps seeding from the
  same bytes; across two mounts (even two folders of one disk) the library has to copy, and the connection test says
  so. A root that cannot make a hardlink is refused when it is saved.
- **The download client's completed folder.** Mount the same host folder in the client's container, at the path it
  likes, and add a path mapping under Settings > Downloading from the client's path (say `/downloads/complete`) to the
  library's path for the same folder (`/media/downloads/complete`). For example, with qBittorrent beside it:

      qbittorrent:
        volumes:
          - ${LA_MEDIA:-./media}/downloads:/downloads

- **A drop folder** is optional: mount it (the commented line in compose.yaml) and set it under Settings > Library.
- **File ownership.** The container runs as `LA_UID:LA_GID` (compose's `user:`), so every file the library writes in a
  root, and the data folder, belongs to that user on the host. Use the user that owns your media. The image itself
  has a non-root user (10001) for when nothing else is said; a bind mount at /data then has to be writable by it.

## Configuration

config.toml is in the data folder. The first time a volume starts, the entrypoint sets `host = "0.0.0.0"` in it so the
port can be reached from outside the container, and leaves a marker file (`.container-configured`); after that the file
is yours and is never touched again. Edit it on the host, then restart:

    $EDITOR data/config.toml
    docker compose restart library

Set `base_url` to the address the household opens (for example `https://library.home.example`): it is what messages'
links, cookies and the setup instructions use. Nothing overrides config.toml, as ADR 0006 says. Settings > System
shows it as read.

## Backup and restore

The backup command makes a folder holding the database, config.toml and the key, safe to take while the library runs.
Run it inside the container, into the data folder (so it lands on the host), then move it somewhere other than this
machine:

    docker compose exec library libraryassembler backup /data/backups
    ls data/backups

To restore, stop the library, put the backed-up files into an empty data folder (restore.md has the steps and what
each file is), start it again and read the log. The media itself is not in the backup: it is in the roots, which
you back up as you do any files.

## Upgrading

An upgrade is a new image on the same data folder. Back up first, then:

    git pull
    COMMIT="$(git rev-parse HEAD)" COMMIT_DATE="$(git log -1 --format=%cs)" docker compose build
    docker compose up -d

The container brings the database schema up to date as it starts. A schema change is never undone by an older image,
so keep the backup until the new one has run for a day.

## The image

- **Not root.** The image's own user is uid 10001; compose's `user:` replaces it.
- **One process, one port, one worker** (8000), with a health check on `/api/v1/health`.
- **Start-up.** The container brings the database schema up to date, then runs `libraryassembler serve`.
- **Version.** The image has no git, so the build is given the commit (`COMMIT`, `COMMIT_DATE`); CI passes them and
  checks the health answer names the commit. Built without them the image reports "unknown".
- **PostgreSQL.** The driver is installed and compose.yaml has a commented-out PostgreSQL service. Set `database_url`
  in config.toml to the server; ADR 0004 says PostgreSQL is not yet advertised as supported, so SQLite is the default.
- **CI** lints the Dockerfile, builds the image, starts it and asks for its health, runs `docker/compose-smoke.sh`
  against it (an empty data folder, the setup code in the log, the chosen user, a hardlink between a root and the
  downloads), and writes an SBOM. Nothing is published to a registry until the household decides where.

## Secrets are kept in plain text

The library keeps the secrets it needs (the Prowlarr and indexer keys, a download client's password, a notification
target's address, the session key) as they are, in the database and in the key file in /data, so it can use them while
no one is there to type them (ADR 0006). Pages never show them again and History never records them, but anyone who can
read the data folder can. Keep it owner-only, back it up to somewhere equally private, and treat a backup like the
passwords inside it.

## Dependencies

requirements.lock pins every dependency with its hash, and the image installs it with --require-hashes. It is
compiled from pyproject.toml on Python 3.11, the version the image and CI use:

    docker run --rm -v "$PWD:/w" -w /w python:3.11-slim sh -c \
      "pip install pip-tools && pip-compile --generate-hashes --extra postgres --strip-extras -o requirements.lock pyproject.toml"

Renovate proposes updates to it. Recompile it by hand whenever pyproject.toml's dependencies change (delete the old
file first, or pip-compile holds the old pins and may find no solution); nothing in CI checks that the two agree yet.
