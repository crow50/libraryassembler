"""The closed sets of the provenance spine: what kinds of things it records, as plain strings in the database.

The database holds these as text and checks none of them, so adding a kind is a code change and never a migration.
The models check each value against these sets when it is assigned. A value, once recorded, is kept forever: never
rename or reuse one (the same rule as the reason codes in ``reasons.py``).
"""
from __future__ import annotations

from enum import StrEnum


class AgentKind(StrEnum):
    """Who or what an activity is attributed to (PROV agents). ADR 0003 and ADR 0009."""

    MEMBER = "member"  # a household member; stays in history as a name after removal
    LIBRARY = "library"  # the library itself, named by component: scheduler, ingestion worker, importer, follows
    SERVICE = "service"  # an external service, named: a metadata provider, an indexer, a download client
    API_KEY = "api_key"  # a software agent named by an API key's label; acts on behalf of its member


class ActivityKind(StrEnum):
    """What happened (PROV ``prov:type`` of an activity). From spec 4.3 and the mapping in AGENTS.md."""

    METADATA_FETCH = "metadata_fetch"
    METADATA_EDIT = "metadata_edit"
    MEDIA_ADDED = "media_added"  # a media made by hand or by an API call; its first field values are generated with it
    SERIES_LINKED = "series_linked"  # a media put in a series, which was found or made for it
    IDENTIFIER_ADDED = "identifier_added"  # an ISBN, ASIN or provider id attached to a media
    TRUTH_DISCOVERY_RUN = "truth_discovery_run"  # the nightly job (ADR 0008)
    WANTLIST = "wantlist"  # a want list was made, confirmed or discarded
    FOLLOW = "follow"  # a follow was made, changed, synced, ended, or one of its suggestions answered
    PROWLARR_READ = "prowlarr_read"  # the library read Prowlarr's list of indexers (daily, or an admin's request)
    VALUE_CHOSEN = "value_chosen"  # truth discovery chose one field's value for one media, credited to the library
    RELEASE_SEEN = "release_seen"
    RELEASE_REJECTED = "release_rejected"
    RELEASE_BLOCKLISTED = "release_blocklisted"
    GRAB = "grab"
    ARRIVAL = "arrival"
    IDENTIFICATION = "identification"
    ITEM_TRANSITION = "item_transition"
    MOVE = "move"  # an organization move; its journal entry is the detail
    UNDO = "undo"
    COPY_REMOVED = "copy_removed"  # a copy moved to the recycle area; its moves are the journal's detail (#189)
    COPY_RESTORED = "copy_restored"  # a recycled copy brought back as a new copy
    MEDIA_MERGED = "media_merged"  # two media that were the same book became one; the loser stays, hidden (#190)
    BULK_JOB = "bulk_job"  # a preview of renaming held copies was asked for, confirmed or finished (#265)
    BACKUP_MADE = "backup_made"  # a backup of the database, config.toml and the key was made (#267)
    COPY_DOWNLOADED = "copy_downloaded"  # a copy was read out of the library through the OPDS catalogue (#268)
    MEDIA_DELETED = "media_deleted"  # a book taken out of the library for good: its rows are gone, History keeps this
    COPY_PURGED = "copy_purged"  # retention is over: a recycled copy's files were deleted, the record kept
    SETTINGS_CHANGE = "settings_change"
    FOLLOW_WANT = "follow_want"
    MEMBER_ADDED = "member_added"  # also the first admin, made on the setup page
    MEMBER_ROLE_CHANGED = "member_role_changed"
    MEMBER_REMOVED = "member_removed"
    MEMBER_RESTORED = "member_restored"  # a removed member brought back, with a new password
    PASSWORD_RESET = "password_reset"  # an admin, or the command line, set a member's password
    PASSWORD_CHANGED = "password_changed"  # a member changed their own
    SIGNED_OUT_EVERYWHERE = "signed_out_everywhere"  # a member ended every session of their own
    API_KEY_CREATED = "api_key_created"
    API_KEY_REVOKED = "api_key_revoked"  # by its member, by an admin, or voided with a member's removal or reset


class ActivityOutcome(StrEnum):
    """How an activity ended. The reason code, when there is one, says why."""

    PENDING = "pending"  # started and not ended: a move whose journal is written but not yet done
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    REJECTED = "rejected"  # judged and turned down, such as a release
    REFUSED = "refused"  # not done because it was not allowed, such as an undo or an API call


class Through(StrEnum):
    """How an activity was made (ADR 0009). History reads "by Sam, through key agent-laptop"."""

    WEB = "web"
    API = "api"
    MCP = "mcp"
    CLI = "cli"
    BACKGROUND = "background"  # the library on its own schedule, through none of the four


class AssociationRole(StrEnum):
    """What an agent was to an activity (PROV wasAssociatedWith)."""

    RESPONSIBLE = "responsible"  # answerable for it: the member, or the library credited with background work
    DELEGATE = "delegate"  # acted for the responsible agent: an API key's software agent
    SERVICE = "service"  # an external service that took part: the provider, indexer or client


class EntityKind(StrEnum):
    """What a recorded thing is (PROV entities), from ADR 0003.

    A provider's claim is not an entity: it is a field of a kept extracted record (ADR 0003's amendment). A trust score
    is one, and a chosen value is a ``field_value`` that names the records that supported it. New kinds need no
    migration: add them to this set.
    """

    MEDIA = "media"
    COPY = "copy"
    RECYCLED_COPY = "recycled_copy"  # a removed copy as it was, by its recycle record's id; a restore derives from it
    PART = "part"  # identified by content hash
    SERIES = "series"
    FIELD_VALUE = "field_value"  # one field of one media, versioned; superseded values are kept
    TRUST_SCORE = "trust_score"  # a source's reliability for one field, one per run, derived from the run before
    WANTLIST = "wantlist"  # a want list by its id: where it stands
    FOLLOW = "follow"  # a follow by its id: where it stands
    GRAB = "grab"  # one attempt to get a release: where it stands, by the grab's id
    RELEASE = "release"  # a snapshot of an indexer's candidate when it was seen
    SETTING = "setting"
    MEMBER = "member"  # a household member as they were then (name and role); each change is a new version
    API_KEY = "api_key"  # a key as it was then, by its id: label, scope, expiry, revoked. Never the key itself


class JournalMethod(StrEnum):
    RENAME = "rename"
    HARDLINK = "hardlink"
    COPY = "copy"


class JournalState(StrEnum):
    INTENDED = "intended"  # written before the move; a restart finding it decides what to do (spec 4.9)
    DONE = "done"
    FAILED = "failed"


def check(enum: type[StrEnum], value: str) -> str:
    """``value`` if it is in the closed set, else a ValueError that names the set."""
    try:
        return enum(value).value
    except ValueError:
        allowed = ", ".join(member.value for member in enum)
        raise ValueError(f"{value!r} is not a {enum.__name__}; the set is closed: {allowed}") from None
