# Listening and reading with Audiobookshelf

[Audiobookshelf](https://www.audiobookshelf.org) is a separate program that plays the library's audiobooks and opens its
ebooks, in a browser or in its Android and iOS apps. It only reads the library's folders. The library stays the one place
that adds, moves, renames and deletes files.

## How blue is set up

The stack is [`deploy/audiobookshelf/docker-compose.yml`](../deploy/audiobookshelf/docker-compose.yml) (on blue it is
`~/libraryassembler-blue/compose/audiobookshelf/`, next to the other stacks; keep the two the same).

- **Pinned.** The image is `ghcr.io/advplyr/audiobookshelf:<version>@sha256:<digest>`, so Renovate can open a pull request
  for a new version and its digest. It is on 2.39.0 on purpose: 3.0 (December 2026) replaced the web client and removed the
  old login tokens, and a major version is a pull request of its own (see `renovate.json`). Read the release notes and check
  the Android app still connects before merging it.
- **Read-only library.** `/media/audiobooks` and `/media/ebooks` (the roots under Settings > Library) are mounted
  `:ro`, so Audiobookshelf cannot change a file in them. Leave "Store covers with item" and "Store metadata with item"
  off (they are by default); both would try to write into the book's folder and fail.
- **Its own state.** `./config` (its database and settings) and `./metadata` (covers, cache, its backups) beside the
  compose file. Back those two folders up with the rest of blue's data; the library's own backup does not include them.
- **Loopback only.** The container publishes `127.0.0.1:13378` and nothing else. It runs as the same user as the library
  (`1000:1003`), with every capability dropped.
- **HTTPS on its own Serve port**, as for the library ([tailscale-serve.md](tailscale-serve.md)):

  ```
  tailscale serve --bg --https=8810 http://127.0.0.1:13378
  ```

  It is at `https://blue.tailefbcd2.ts.net:8810`. The library's `8800` and the other service on `443` are not touched.
  `tailscale serve status` shows all three. To remove it: `tailscale serve --https=8810 off`, then `docker compose down` in the
  stack folder.

## First login (the person who owns the household does this)

1. Open `https://blue.tailefbcd2.ts.net:8810` on a device on the tailnet. The first page asks for a root account name and
   password. Choose them there; nobody else needs to know the password, and the library never sees it.
2. **Settings > Libraries > Add library.** Make two, with the media type **Books** (Audiobookshelf calls both kinds "books"):

   | Name | Folder to choose | Notes |
   |---|---|---|
   | Audiobooks | `/audiobooks` | |
   | Ebooks | `/ebooks` | Ebooks have no audio, so they show as ebook-only items. |

   Leave "Prefer matched metadata" and "Store covers with item" off. **Watch for changes** is on by default; if a newly filed book does not appear, press Scan (the watcher was not tested
   against the library's moves).
3. For each library, **Scan**. The library's hidden `.libraryassembler` working folders are skipped by Audiobookshelf.
4. Add household members under **Settings > Users** if they should listen too (they need the same tailnet access).

## What shows up, and what does not

Checked on 2026-12-26 with Audiobookshelf 2.39.0 against the real roots (read-only) and a scratch copy of invented books:

- **Series.** The library writes each copy's `metadata.opf`, and Audiobookshelf reads `calibre:series` and
  `calibre:series_index` from it: a book with a series shows "Tester Saga #1". A book the library has no series for shows
  none (nothing is invented). Series appear under the library's **Series** tab.
- **Narrator and length** come from the audio files' own tags.
- **An ebook next to its audiobook** attaches to it: when the two files are in the same folder Audiobookshelf shows one book
  with a Play button and a Read button.
- **The library files an ebook and an audiobook in different roots** (`books_root` and `audiobooks_root`), each with its own
  layout template (`{Author}/{Title}` by default), so the two files of one book are never in the same folder. Today you get
  one item in each of the two libraries, not one item with both. Giving the audiobook root's layout a folder that also
  holds the ebook is a library decision (it would put the two formats in one root); it is not done here.
- On 2026-12-26 the audiobook root was empty, so the Audiobooks library showed nothing and Audiobookshelf logged
  "Root path has no media folders" until the first audiobook is filed. That is expected.

## Connecting the Android app

1. Install **Audiobookshelf** from Google Play. The phone must be on the tailnet (the Tailscale app signed in).
2. **Add server address:** `https://blue.tailefbcd2.ts.net:8810` (no trailing path), then sign in with the account from
   the first login. Ebooks open in the app's reader; audiobooks can be downloaded for offline listening.
3. If the server shows "not reachable", open the same address in the phone's browser first: if that fails, Tailscale is off.

## Updating

Renovate proposes the new pinned tag and digest. After merging it, on blue: `docker compose pull && docker compose up -d`
in the stack folder; Audiobookshelf migrates its own database on start. Take a copy of `config/` first (Audiobookshelf's
**Settings > Backups** also makes one, into `metadata/backups`).
