# Trying LibraryAssembler day to day

For the household's own copy (blue, `https://blue.tailefbcd2.ts.net:8800`). What to try, what is not built yet, and how
to say what you found. Updated 27 December 2026.

## Before anything else

1. Sign in. As an admin, open **Settings, Library** and set the **Books** and **Audiobooks** roots: full paths to
   folders that exist and that the library may write to (they must be on a filesystem that accepts hardlinks). Until a
   kind has a root, uploading it is refused with that reason.
2. Optional: set a **Drop folder** (same page). Anything put there is noticed after 60 seconds of not changing, copied
   in, checked and removed from it.

## What to try

- **Upload.** Upload, choose the kind, choose files. An EPUB with its own title and author, or an audiobook's m4b or
  mp3 parts with tags, should be identified and filed under `Author/Title/` in the root, with `metadata.opf` beside
  it. Look at Activity, then at the media page: the copy, its folder, its files (each can be downloaded).
- **A file that says nothing about itself** (no metadata) is not filed: it waits on Activity, in review, with the
  reason. There is no review screen yet, so it stays where it arrived.
- **Take it back.** On a copy, "Take it back out of the library" puts the files back where they arrived.
- **Remove a copy and restore it.** On a copy, "Remove this copy" (leave "Get it again" unticked) moves its files to
  the recycle area. The media is then "not held" and the copy is on the **Recycle area** page (linked from Activity),
  with the day it will be deleted. "Restore it" puts the same files back in the same folder as a new copy. Try
  putting a different file at the old place first: restoring refuses, says why and moves nothing. Only an admin and
  the member who brought the copy in may remove or restore it.
- **Merge two media (admins).** Add the same book twice by hand (or upload a file that made a second entry), open
  the one you want gone and choose "Merge into another book...", search for the one to keep. The confirmation lists
  what moves (copies, identifiers, series places, the wanted flag) and where the two disagree; what you set on the one
  you keep stays. Afterwards the loser is out of the library and its page says where it went; the kept one lists
  "Merged into this one". "Undo the merge" on the loser's page splits them with every copy, identifier and series
  place back where it was. Nothing is deleted and no file moves. A book and an audiobook cannot be merged.
- **Connections (admins).** Settings, Downloading: add an indexer by hand (Newznab or Torznab address and key), a
  download client (SABnzbd with its API key, qBittorrent with a user name and password) and a path mapping for the
  client's finished folder. Keys and passwords show only as "Set" and are never filled in again. Each connection says
  "not tried yet": nothing searches or downloads until the next tickets of retrieval. Switch one off and on, change
  it, remove it, and look at each change on the History page.
- **Add a book.** Add: one box for a title, an author, a series, an ISBN or an ASIN, and the works that match come
  back grouped by series (the whole series, in reading order), then single books, then boxed sets and collections
  folded away. Each row says what the library has of it as an ebook and as an audiobook. **Get it** is three buttons:
  Ebook, Audiobook or Both. Each format becomes its own wanted media on the same work (the media page says "The same
  work, as an audiobook"), the ebook with one ISBN, the audiobook with none, both in the same series at the same place.
  **Get all N** on a series block does the same for every book of the series: a confirmation page lists what will be
  wanted and what is skipped (already held or wanted), and the library then wants five at a time, in reading order. A
  book with a subtitle is searched, and its releases judged, by its main title. "Add one by hand" is under the box for
  what no search finds. The Wanted page says where each one stands: searching (and when the next search is), downloading with its progress,
  waiting (a client that is down, no indexer or client set up), needs attention (the retry cap, or a finished download
  with no path mapping), held. Within half a minute the library searches the indexers, judges the names (the title and
  an author's surname, nothing else beside the title; anything unclear is skipped), hands the best release to the
  client, follows it, copies the finished files into ingestion and clears "wanted" once the copy is placed. A failed
  download blocklists its release and the library searches again; a client that is down only waits.
- **Follows.** On a series block of the Add results (or a series page) choose **Follow**: the list Open Library gives
  now is the back catalogue (not wanted by itself), and a book that appears in a later check is wanted by itself, as
  the formats you chose. Follows (menu) lists each follow with when it was last checked and what it found; **Check
  now**, Pause, Unfollow; open one to see its entries by state, change its mode (wanted by themselves, or suggested) or
  formats, and **Want these N** for the back catalogue after reading the preview. An author is followed from the
  author's page ("Follow this author…"): you pick the person among the authors Open Library knows by that name, and the
  follow only ever suggests, because Open Library's list for an author includes translations, boxed sets, signed
  copies and the same book twice (those are left out, with the reason, on the follow's page). The **Suggestions** tab
  (and a line on the home page) holds what waits: Get it as Ebook, Audiobook or Both, or Dismiss, which sticks. More
  than ten new books in one check become suggestions, and the check says so. A provider that is down says "Can't
  sync" and changes nothing; it is tried again within hours. The worker checks the follow that has waited longest, once
  its week is up.
- **An agent through MCP.** Make a key on your account page (read-only to start with). Point an MCP client (Claude
  Code, Claude Desktop, MCP Inspector) at `https://<the library's address>/mcp` with the header
  `Authorization: Bearer <the key>`. Ask it to search the library, ask for a title, show what is wanted and what is stuck,
  and read a book's History; the History line should say "through key <label>" and `mcp`. A read-only key is refused a
  change with the reason `api_scope_too_small`. It cannot remove, merge, undo or change settings: those are not offered.
  docs/for-agents.md lists every tool.
- **Deleting a book.** An admin sees **Delete…** on a book's page (next to Merge). The page that follows says what goes
  (its copies, identifiers, series places, search, any download still running) and has a tick box, **off**, to also
  delete its files from disk, with how many files and how big. Delete it: it is gone from the library and the Wanted
  list, and with the box unticked its files are still where they were. Add the same ISBN again to check it is free. If the
  work has an ebook and an audiobook, a second box deletes the other one too. History (admin) says "Book deleted". It
  cannot be undone. A member does not see the button; a book another was merged into must have that merge undone first.
- **Mark as failed.** A download that is wrong (a different edition, junk inside) has **Mark as failed** on the Activity
  page, on the Wanted page's More list and in the media page's list of attempts. It removes the job from the client (with its
  data, unless the files were already filed), blocks that release with your name and a note, counts toward the retry cap
  and searches for the next release now. **Remove this copy** on a copy that came from a download has a box, ticked, to block
  the release it came from.
- **Editing every detail, covers and refresh.** Edit on a book's page now also sets **narrators, publisher, year
  published and language**; each is your own value that a refresh never overwrites, shows where it came from, and has
  **Take it back**. A series place is changed by putting the book in the same series again with the new place; **Take out of
  this series** leaves one (the series stays) and **Take the series back to the one before** undoes the last change.
  **Choose the cover**: with nobody having chosen, the cover inside the file (an EPUB's, an audiobook's tag, a picture
  in the folder) is shown first, then Open Library's; you can pick either, or upload a JPEG, PNG or WebP picture of
  your own (5 MB at most). Each choice is in History and can be taken back. **Refresh details** asks every metadata
  service that is switched on, by the ISBN and (for an audiobook) the ASIN, and keeps what you set. A change of title, author or series that
  would rename filed copies still leaves the files where they are: renaming them goes through the preview of the next item
  (#265).
- **Review.** Review (menu) holds copies the library would not guess: a near match, conflicting identifiers, weak
  evidence, an unknown book in a bundle, a name that is taken. Each stays where it arrived. Pick one in the rail and the page
  shows **what the file says**, then up to three records from the metadata services, each field judged **against the
  file** (agrees, differs, or the file says nothing) with "k of n fields match the file" and a warning for a record of the
  wrong kind. Nothing is preselected and there is no bulk confirm. You can **confirm** one record, **search** the services,
  pick **a book the library already has**, **enter it by hand**, or **leave it unidentified** (it stays in staging; for a
  download that was the wrong book a box, ticked, blocks its release and searches for the next). After each decision the
  page moves to the next item and an **Undo** line follows; undoing takes the copy out of the library as any placement is
  taken back. An item someone else already decided says so and changes nothing. It works at 360 px wide as one column.
- **A better copy.** On a book you hold, **Find a better copy** (next to a copy's Remove) searches with the copy in mind: the
  release list says which results are upgrades, and only a release in a **format higher on the list** (Settings, Library) is
  accepted; "not an upgrade" is the reason for the rest. Grab one and, when the new copy is filed, the old one goes to the
  recycle area (Restore brings it back). Only the format counts as better. **Upgrade until** (Settings, Library, one for each
  kind, **off** to begin with): pick a format and a held copy below it is searched for again on the usual schedule and
  replaced by a release above it; searching stops once a copy at or above that format is held. A failed upgrade is blocked
  and counted like any grab, so a bad release cannot loop. An upload or drop-folder file for a book the library already
  holds waits in Review, with **Replace the held copy**, **Keep both** and **Leave unidentified**.
- **Renaming held copies.** Changing a kind's layout (Settings, Library) no longer leaves you guessing: Save says a preview is
  being built, and **Settings > Renaming held copies** (`/bulk`) lists the jobs. A job works out where each held copy would go,
  a batch at a time, and moves nothing. Its page shows the **warnings first** (a copy whose folder is not where the library
  thinks), the counts, the **groups** (the author folder) you can leave out, and the copies a page at a time. **Move N
  copies** confirms; the files move journaled, an ebook's file is renamed for its title, empty folders are tidied. **Take the
  whole batch back** returns every copy to where it was. The same preview is behind **Rename and organize** on a book, a
  series and an author (admins). A copy that moved since the preview, or whose new folder is taken, is left alone and says so.
- **Backups from Settings.** Settings > System has **Back up now**, a **Backup folder** (empty means `backups` in the data
  directory; a folder on another disk is safer), **Back up automatically** (off to begin with, daily or weekly) and **Backups
  to keep** (7). The page lists the backups by name, date and size and says when the last good one was made. A scheduled
  backup that fails shows the reason there and sends a "needs attention" message to your notification targets, and is not
  tried again for six hours. A backup is never offered for download (it holds every secret). Restoring is still the command
  line step in docs/restore.md before the first start.
- **Notifications.** Settings > Notifications (admins). Add a target: a name and an Apprise address (`ntfy://my-topic`,
  `tgram://bot/chat`, a phone app, an email address, or `json://host/path` which posts plain JSON to a web address of your
  own, the way a script or an agent can receive events). The address can hold a password, so it is never shown again;
  a blank leaves it. It is tested when saved; a target whose test fails is still saved, switched off, with the reason.
  Choose the events: on by default are a copy organized (one message for an arrival, a series pack is one), something
  needs a look in review, something needs attention (a search that stopped, a failed item), a connection switched off or
  back (a short indexer pause says nothing; one that reaches the 24 hour step does), and a follow's suggestions (one
  message for a catch-up). Off by default: a release sent to a client, and a copy moved to the recycle area. A message
  has a short title, one sentence and, when `base_url` is set in config.toml, a link. A message that fails is tried
  again after 1 minute, 5 minutes, 15 minutes, 1 hour and 6 hours and given up after a day; the target then shows
  "dropping messages" on Health until a send succeeds. Each target keeps a 30 day delivery log. Nothing is sent about
  what already happened when the first target is added.
- **A series bundle.** After "Get all" on a series (or any time the whole series is wanted in a format), a release
  that names the series, an author of it and says it is several books ("The Expanse series", "Complete Series",
  "Books 1-9") is accepted for the books of that series and the release page says "accepted: this is the whole series
  you want". It is grabbed once, not once per book. On import each file goes to the book the library knows; a file in
  it that is none of them waits in review ("came in a bundle of ... but is none of the books the library knows")
  instead of becoming a new book. A bundle of another series, a release that is one book of this series, and a bundle
  when only one book is wanted are still skipped.
- **A want list.** Wanted > Want lists > Make a list (or Add > "paste a want list"): paste one book to a line, in any of
  the forms `Title - Author`, `Author - Title`, `Title by Author`, an ISBN, an ASIN or an Audible address, or choose a
  CSV and say which column is which. The page says how far the library has got matching (a few lines every half
  minute) and sorts the lines into Matched, Already held, Already wanted, Ambiguous (choose the one you mean), Unmatched
  (it shows near ones as suggestions, never as a match), Unverifiable (an audiobook by title needs Hardcover; paste its
  ASIN) and Unparseable (kept with why). Nothing is wanted until you press **Confirm**; then the Matched ones are
  wanted five at a time, in order. For the rest: "This one", "Add anyway", correct the line and "Match again", or
  "Leave it out". A held book is never wanted again.
- **Choose a release yourself.** On a media or on Wanted, "Choose a release" lists everything the indexers offered, the
  accepted ones first and each rejected one with its reason. Grab an accepted one, or tick "Choose it anyway" to
  override the rules (the choice is recorded as yours). "Block" keeps a release from being picked again; the Blocklist
  page lists them and removes them. "Search now" starts the search over, "Cancel the download" removes the job and
  blocklists nothing. The Activity page lists the downloads and refreshes itself every few seconds.
- **The drop folder.** Put an epub or a folder of mp3s in it, wait a minute and a half.
- **Browse.** Library tabs (Books, Audiobooks), search, sort by title, author or series, the Series list and an Author
  page (click an author's name).
- **Edit and take back.** Change a title, then "Take title back to the one before". Look at where each field came from.
- **Look a book up.** Library, "Find and add": an ISBN (Open Library) or an audiobook's ASIN (Audnexus). On a media,
  "Check against ..." fills in only what you have not set yourself.
- **Want.** Mark something wanted; it shows on the Wanted page. Nothing fetches it yet.
- **History (admins).** Everything that happened, filtered by member, event and date. Remove a member and see them
  marked (removed); restore them from Settings, Members.
- **Your phone.** All of the above at phone width.

## The new look (27 Dec)

On your phone, signed in, with the phone set to light and then to dark:

- **Menu.** At the top there is a Menu button. It opens the list (Library, Wanted, Add, Activity, Follows, and Settings
  for an admin) with your name and Sign out at the bottom. There is no Review link: that screen is not built.
- **Library.** Each book is a row with its cover, title, author and series, an Ebook or Audiobook badge and a state badge
  (Held, Wanted, Searching, Downloading). The tabs are Ebooks, Audiobooks and Series. There is no "Find and add" link: use Add.
  A cover shows when Open Library has one for the book's ISBN (the first visit fetches it, so give a new page a moment); a
  book without one shows a blank cover.
- **Wanted.** The ebook and the audiobook of one book are two rows and say which is which. "Search now" is on the row;
  "More" holds Choose a release, Cancel the download and Stop wanting this.
- **Activity.** Downloads and arrivals name the book, not "media 2". Times read in your own time zone.
- **A book's page.** Cover and badges at the top, then Want this, Edit and Merge as buttons; the fields, identifiers,
  series, Getting it, copies and History below.
- **History** (admin): the filters are labelled fields; each line says what happened in words ("Added to the library",
  "Details edited"), by whom and when.
- **Anything off.** Squeezed text, a button that does not line up, a word that sounds like code, something hard to read in
  dark or light: file it on #172 with the page and a screenshot.

The same set of pictures can be taken again with `python e2e/screenshots/capture.py` (docs/screenshots.md).

## Reading ebooks in a reader app (OPDS)

See docs/opds.md. On Account make a **read-only** key. In KOReader, Thorium or Moon+ Reader add an OPDS catalogue at
`https://<your library>/opds/` with your member name and the key as the password.

- **Browse.** Recently added, Authors, Series and Titles open and page; Search finds by title or author.
- **Download.** Pick a book and open it: it arrives as an EPUB with its cover. On the library's History page (admin) there
  is a "Copy downloaded" line with your name and the key's label.
- **Refused.** A read-write key, your sign-in password or someone else's name all give "unauthorised"; after a few wrong
  tries the app is told to wait. Revoke the key on Account and the app stops at once.
- **Untried:** no reader app has been tried against it yet. Say which one you used and what it did.

## Get all, and follow too

On a series on the Add page, choose Get all as Ebooks, Audiobooks or Both. The confirmation lists the books with their place
in the series in a column of their own, and has a box, off to begin with: **Also follow the series, so a book added to it
later is wanted by itself**. Ticking it wants the back catalogue and follows in one step. If everything is already held or
wanted, the page offers Follow on its own. On a series page and in the Add results, Get and Follow are two separate
cards, each with a title and a line saying what it does (Follow wants nothing now). Search boxes no longer show the
browser's own clear (x) button.

## Not built yet

- **Getting media** is built (indexers, download clients, want lists, follows) but has not yet been tried end to end
  on a real indexer and client by the household; tell us what the first real grab does.
- **Bringing in an existing library** (Calibre or folders) and the bulk preview (slice 11).
- **Replacing a held copy** and upgrades (slice 7; they need the review queue). Removing a copy and restoring it works; "Take it
  back" is still the way to undo an arrival.
- **Hardcover** (needs a token), covers from audio files, truth discovery between providers, notifications, MCP.
- Series gaps (a missing book shown as a hole in the list) are not drawn yet.

## Saying what you found

Open an issue on the repository with what you did, what you expected and what happened; a screenshot of the page
helps. The reasons the library gives ("The folder ... does not exist", "Every file in this is already held") are
meant to be read; if one is unclear, that is a finding too.
