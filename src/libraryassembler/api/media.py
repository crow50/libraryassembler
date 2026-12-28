"""The media endpoints' answers: a service's media rendered as the API's models (#134)."""
from __future__ import annotations

from flask import Response, make_response
from sqlalchemy.orm import Session

from ..finding import getting
from ..library import authors, covers, fields
from ..library import media as service
from ..library import delete as delete_service
from ..library import merge as merge_service
from ..library.models import Media
from ..members.service import Acting
from ..truth import chosen as chosen_values
from .schemas import (AlternativeOut, AuthorOut, ChosenOut, CopyOut, CoverChoicesOut, DeletedOut, DeleteOut,
                      DeleteQuery, IdentifierOut, MediaIn, MediaListQuery, MediaOut, MediaPage, MediaPatch,
                      MediaSeriesOut)


def render(media: Media, session: Session | None = None) -> MediaOut:
    """A media as the API says it. With a session the answer also says what truth discovery chose (one media only)."""
    out = MediaOut(
        id=media.id, kind=media.kind, title=media.title, authors=media.author_names, description=media.description,
        wanted=media.wanted, unverified=media.unverified, held=bool(media.copies),
        identifiers=[IdentifierOut(scheme=item.scheme, value=item.value) for item in media.identifiers],
        copies=[CopyOut(id=copy.id, format=copy.format, state=copy.state) for copy in media.copies],
        merged_into=media.merged_into_id, work=media.work,
        series=[MediaSeriesOut(series_id=entry.series_id, name=entry.series.name, position=entry.position,
                               position_end=entry.position_end, primary=entry.is_primary)
                for entry in media.series_memberships])
    if session is not None:
        out.narrators = fields.value_of(session, media, "narrators")
        out.publisher = fields.value_of(session, media, "publisher")
        out.year = fields.value_of(session, media, "year")
        out.language = fields.value_of(session, media, "language")
        out.same_work = [other.id for other in getting.siblings(session, media)]
        out.chosen = [ChosenOut(field=item.field, value=item.value, sources=list(item.sources),
                                supported_by=list(item.supported_by), disputed=item.disputed,
                                runner_up=_alternative(item.runner_up), waiting=_alternative(item.waiting))
                      for item in chosen_values.all_of(session, media.id)]
    return out


def _alternative(found) -> AlternativeOut | None:
    return AlternativeOut(value=found.value, sources=list(found.sources)) if found else None


def listing(session: Session, query: MediaListQuery) -> MediaPage:
    page = service.list_media(session, kind=query.kind, params=query)
    return MediaPage(items=[render(media) for media in page.items], next_cursor=page.next_cursor)


def one(session: Session, media_id: int) -> MediaOut:
    """One media with what truth discovery chose for its fields."""
    return render(service.get(session, media_id), session)


def create(session: Session, acting: Acting, body: MediaIn) -> MediaOut:
    media = service.create_media(
        session, acting, kind=body.kind, title=body.title, authors=body.authors, description=body.description,
        identifier_pairs=[(item.scheme, item.value) for item in body.identifiers], wanted=body.wanted)
    return render(media, session)


def merge(session: Session, acting: Acting, media_id: int, into: int) -> MediaOut:
    """Merge a media into another; the answer is the survivor."""
    return render(merge_service.merge(session, acting, media_id, into), session)


def delete(session: Session, acting: Acting, media_id: int, query: DeleteQuery) -> DeleteOut:
    """Delete a media for good, and its files only when asked."""
    done = delete_service.delete_media(session, acting, media_id, delete_files=query.delete_files,
                                       also_other_format=query.also_other_format)
    return DeleteOut(deleted=[DeletedOut(id=one.media_id, title=one.title, kind=one.kind, copies=one.copies,
                                         files_deleted=one.files_deleted, files_kept=one.files_kept) for one in done])


def undo_merge(session: Session, acting: Acting, media_id: int) -> MediaOut:
    """Split a merged media from its survivor; the answer is the media that is back."""
    return render(merge_service.undo_merge(session, acting, media_id), session)


def author(session: Session, name: str) -> AuthorOut:
    page = authors.works_of(session, name)
    return AuthorOut(name=page.name, media=[render(media) for media in page.works])


def patch(session: Session, acting: Acting, media_id: int, body: MediaPatch) -> MediaOut:
    """Change the fields the body names. A field the body leaves out is not touched, and null is a value."""
    return render(fields.edit(session, acting, media_id, body.model_dump(exclude_unset=True)), session)


def revert(session: Session, acting: Acting, media_id: int, field: str) -> MediaOut:
    return render(fields.revert(session, acting, media_id, field), session)


__all__ = ["author", "create", "merge", "patch", "revert", "listing", "one", "render", "undo_merge"]


def cover(session: Session, media_id: int):
    """A media's cover picture, or a plain 404 when it has none. The media must exist, so an unknown id is a refusal."""
    service.get(session, media_id)
    path = covers.cover_path(session, media_id)
    if path is None:
        return make_response("", 404)
    # The bytes, not send_file: the API layer reads a response body to check it, which a streamed file does not allow.
    kinds = {".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
    return Response(path.read_bytes(), mimetype=kinds.get(path.suffix, "image/jpeg"),
                    headers={"Cache-Control": "private, max-age=604800"})


def cover_choices(session: Session, media_id: int) -> CoverChoicesOut:
    media = service.get(session, media_id)
    return CoverChoicesOut(chosen=covers.chosen(session, media_id), **covers.candidates(session, media))


def choose_cover(session: Session, acting: Acting, media_id: int, source: str) -> CoverChoicesOut:
    covers.choose(session, acting, media_id, source)
    return cover_choices(session, media_id)


def upload_cover(session: Session, acting: Acting, media_id: int, data: bytes) -> CoverChoicesOut:
    covers.upload(session, acting, media_id, data)
    return cover_choices(session, media_id)
