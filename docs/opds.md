# Reading ebooks in an app: the OPDS catalogue

LibraryAssembler serves its ebooks as an **OPDS 1.2** catalogue, so a reader app (KOReader, Thorium, Moon+ Reader,
Librera, Foliate and others) can browse the library and download a book to the phone. Audiobooks are not in it: they
belong to Audiobookshelf.

## Set it up

1. On **Account**, make an API key with the scope **read-only**. Copy it; it is shown once.
2. In the reader app, add an OPDS catalogue:
   - **Address:** `https://<your library>/opds/` (the same address you open the library at, plus `/opds/`).
   - **User name:** your member name (case does not matter).
   - **Password:** the key you copied.

The key must be read-only. A **read-write key is refused**, and so is your own sign-in password: a reader app keeps its
password in plain text on the phone, so what it holds can only read. If the phone is lost, revoke the key on Account and
the app stops working at once; nothing else changes.

The catalogue follows the household's API switch (Settings > System): with the API off, it is off too.

## What is in it

| Address | What it lists |
| --- | --- |
| `/opds/` | Where to go: Recently added, Authors, Series, Titles, and Search |
| `/opds/new` | The newest ebooks first |
| `/opds/authors`, `/opds/author?name=` | Authors with a count, and one author's books |
| `/opds/series`, `/opds/series/<id>` | Series, and a series' books in order |
| `/opds/titles` | Every ebook, A to Z |
| `/opds/search?q=` | Title or author; `/opds/opensearch.xml` tells an app where to send what a person types |
| `/opds/files/<copy>/<part>` | One file of a held copy (the acquisition link) |
| `/opds/cover/<media>` | The cover picture |

Feeds hold 50 entries and link to the next page. Only ebooks that have a copy in the library are listed. The book's
file type is given as its media type (`application/epub+zip` for EPUB).

## Who and what is recorded

Each download is recorded in History as **Copy downloaded**: the member, the key's label and the copy. Browsing is not
recorded. A wrong key, a read-write key or a name that is not the key's member counts as a failed sign-in, and after a
few the address is slowed, as for a failed API key.

## What was checked and what was not

The feeds are checked by the tests for the structure OPDS 1.2 asks for: Atom feed and entry elements, the link
relations (`self`, `start`, `search`, `next`, `subsection`, `http://opds-spec.org/acquisition`, `/image`,
`/image/thumbnail`) and the media types. The official RELAX NG schema was not available offline, so the feeds have **not**
been validated against it. **No reader app has been tried against it yet.** Try one and report what it shows.
