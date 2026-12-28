"""A made-up library for the review screenshots: books, series, wants, a download, an arrival. Run by capture.py.

    python e2e/screenshots/seed.py <data dir> <ISO moment that is "now">

It writes straight into the data directory's database before the server starts, so no page has to be driven to get a
shelf of books, and it touches nothing outside it. Every name, title and number is made up. Open Library is switched off
in the data (the run never reaches out) and the covers are pictures the capture script drew into the covers folder, kept
under the ISBNs below, so a cover shows without a network.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

# (kind, title, authors, isbn or None, series, place, standing). standing: held, wanted or none.
BOOKS = [
    ("book", "The Lantern Road", "Ines Calderón", "9780000000019", "The Salt Coast", 1, "held"),
    ("audiobook", "The Lantern Road", "Ines Calderón", None, "The Salt Coast", 1, "wanted"),
    ("book", "Harbour of Glass", "Ines Calderón", "9780000000026", "The Salt Coast", 2, "wanted"),
    ("book", "A Winter for Foxes", "Tomas Wren", "9780000000033", None, None, "held"),
    ("audiobook", "A Winter for Foxes", "Tomas Wren", None, None, None, "held"),
    ("book", "Small Hours", "Priya Nandakumar", "9780000000040", None, None, "wanted"),
    ("book", "The Cartographer's Daughter", "Mirela Costa", "9780000000057", "Nine Rivers", 1, "wanted"),
    ("book", "Notes from a Quiet Garden", "Hana Ibsen", "9780000000064", None, None, "held"),
    ("book", "An Atlas of Borrowed Weather", "Gideon Park", None, None, None, "none"),
]
# An ebook and an audiobook of one work share it, which is how the audiobook gets the ebook's cover.
WORKS = {"The Lantern Road": "openlibrary:OL1W", "A Winter for Foxes": "openlibrary:OL2W"}
COVER_ISBNS = [row[3] for row in BOOKS if row[3] and row[0] == "book" and row[6] != "none"]


def main(home: str, now_text: str) -> None:
    os.environ["LIBRARYASSEMBLER_HOME"] = home
    from libraryassembler import AppConfig, create_app, reasons
    from libraryassembler.database import session_scope
    from libraryassembler.ingestion.models import Arrival, Item, ItemFile
    from libraryassembler.library import media as media_service
    from libraryassembler.library import series as series_service
    from libraryassembler.library.models import Copy
    from libraryassembler.members import Acting
    from libraryassembler.retrieval.models import DownloadClient, Grab, Indexer, Release, SearchStatus, State
    from libraryassembler.provenance.models import Activity, Entity
    from libraryassembler.settings.models import SettingRow
    from sqlalchemy import select

    now = datetime.fromisoformat(now_text)
    app = create_app(AppConfig())
    ids: dict[tuple[str, str], int] = {}
    with app.app_context(), session_scope(app) as session:
        acting = Acting.command_line()
        for kind, title, authors, isbn, series, place, standing in BOOKS:
            pairs = [("isbn", isbn)] if isbn else []
            made = media_service.create_media(session, acting, kind=kind, title=title, authors=authors,
                                              identifier_pairs=pairs, wanted=(standing == "wanted"),
                                              work=WORKS.get(title))
            session.flush()
            ids[(kind, title)] = made.id
            if series:
                series_service.link(session, acting, made.id, series, position=place)
            if standing == "held":
                session.add(Copy(media_id=made.id, format="epub" if kind == "book" else "m4b", state="organized",
                                 added_at=now - timedelta(days=9)))
        indexer = Indexer(name="Home indexer", protocol="usenet", url="https://indexer.invalid",
                          state=State.ACTIVE.value,
                          categories={"book": [7020], "audiobook": [3030]}, created_at=now, updated_at=now)
        client = DownloadClient(name="Downloader", type="sabnzbd", url="http://downloader.invalid",
                                state=State.ACTIVE.value, created_at=now, updated_at=now)
        session.add_all([indexer, client])
        session.flush()
        release = Release(indexer_id=indexer.id, guid="seed-1", title="Ines Calderon - Harbour of Glass [epub]",
                          link="https://indexer.invalid/1", protocol="usenet", categories=[7020], first_seen_at=now,
                          last_seen_at=now)
        session.add(release)
        session.flush()
        session.add(Grab(media_id=ids[("book", "Harbour of Glass")], release_id=release.id, client_id=client.id,
                         state="downloading", requested_by="Avery", last_progress=0.42, created_at=now, updated_at=now))
        # Every wanted book with no download has a fixed "last searched" and "next search". They are all after the real
        # clock (capture.py pins "now" years ahead), so the background searcher never stamps a real time on a page.
        for title in ("Small Hours", "The Cartographer's Daughter"):
            session.add(SearchStatus(media_id=ids[("book", title)], last_searched_at=now - timedelta(hours=3),
                                     next_search_at=now + timedelta(hours=5), updated_at=now))
        session.add(SearchStatus(media_id=ids[("audiobook", "The Lantern Road")],
                                 last_searched_at=now - timedelta(hours=1), next_search_at=now + timedelta(hours=7),
                                 updated_at=now))
        arrival = Arrival(kind="book", source="upload", origin="/uploads/1", created_at=now - timedelta(hours=26))
        session.add(arrival)
        session.flush()
        garden = ("book", "Notes from a Quiet Garden")
        for label, state, media in (("Notes from a Quiet Garden.epub", "organized", garden),
                                    ("scan0042.epub", "in_review", None)):
            item = Item(arrival_id=arrival.id, kind="book", state=state, label=label, format="epub",
                        media_id=ids[media] if media else None, created_at=now, updated_at=now,
                        reason_code="review_ambiguous_split" if state == "in_review" else None,
                        reason_details=(reasons.record("review_ambiguous_split", reasons.Outcome.IN_REVIEW,
                                                       {"label": label, "problem": "it could be two books in one file"})
                                        if state == "in_review" else None))
            session.add(item)
            session.flush()
            session.add(ItemFile(item_id=item.id, position=0, role="part", path=label, size=412_000,
                                 content_hash="0" * 64))
        # The spine's own moments (when each thing was made) are the real clock's; put them in the run's pinned time.
        for number, activity in enumerate(session.scalars(select(Activity).order_by(Activity.id))):
            activity.started_at = now - timedelta(days=3) + timedelta(minutes=number)
            activity.ended_at = activity.started_at if activity.ended_at is not None else None
        for entity in session.scalars(select(Entity)):
            entity.created_at = now - timedelta(days=3)
        for key, value in (("open_library_enabled", False), ("audnexus_enabled", False)):
            session.add(SettingRow(key=key, value=json.dumps(value), updated_at=now))
        for key in ("books_root", "audiobooks_root"):
            folder = Path(home) / key.removesuffix("_root")
            folder.mkdir(parents=True, exist_ok=True)
            session.add(SettingRow(key=key, value=json.dumps(str(folder.resolve())), updated_at=now))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
