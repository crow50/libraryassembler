"""The media endpoints' answers: a service's media rendered as the API's models (#134)."""
from __future__ import annotations

from sqlalchemy.orm import Session

from ..library import media as service
from ..library.models import Media
from ..members.service import Acting
from .schemas import CopyOut, IdentifierOut, MediaIn, MediaListQuery, MediaOut, MediaPage


def render(media: Media) -> MediaOut:
    return MediaOut(
        id=media.id, kind=media.kind, title=media.title, authors=media.author_names, description=media.description,
        wanted=media.wanted, unverified=media.unverified, held=bool(media.copies),
        identifiers=[IdentifierOut(scheme=item.scheme, value=item.value) for item in media.identifiers],
        copies=[CopyOut(id=copy.id, format=copy.format, state=copy.state) for copy in media.copies])


def listing(session: Session, query: MediaListQuery) -> MediaPage:
    page = service.list_media(session, kind=query.kind, params=query)
    return MediaPage(items=[render(media) for media in page.items], next_cursor=page.next_cursor)


def one(session: Session, media_id: int) -> MediaOut:
    return render(service.get(session, media_id))


def create(session: Session, acting: Acting, body: MediaIn) -> MediaOut:
    media = service.create_media(
        session, acting, kind=body.kind, title=body.title, authors=body.authors, description=body.description,
        identifier_pairs=[(item.scheme, item.value) for item in body.identifiers], wanted=body.wanted)
    return render(media)


__all__ = ["create", "listing", "one", "render"]
