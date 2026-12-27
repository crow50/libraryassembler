"""Notification targets and the queue (spec 4.13).

Admins add targets (a name, an Apprise address, the events wanted). **A target is tested when it is saved**; a failing
test still saves it, switched off, with the reason. Messages are queued in the database, one for each target that wants
the event, and the worker sends them: a failed send is tried again after 1 minute, 5 minutes, 15 minutes, 1 hour and
6 hours (6 hours again after that) and dropped once it is 24 hours old. A target is **unhealthy** from the first dropped
message until a send succeeds. The delivery log keeps 30 days and is operational, not on the spine; a change to a target
is on the spine, and never the address (ADR 0006).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from flask import current_app
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import reasons
from ..members.roles import Area, require
from ..members.service import Acting
from ..provenance import recording
from ..provenance.recording import NewEntity
from ..provenance.vocabulary import ActivityKind, ActivityOutcome, EntityKind
from ..refusal import Refusal
from . import sender
from .events import DEFAULTS, INFO, Event
from .models import Delivery, Message, Seen, Target

#: Waits after the first, second... failed send; the last one repeats until the message is a day old.
RETRY = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=15), timedelta(hours=1), timedelta(hours=6))
DROP_AFTER = timedelta(hours=24)
KEEP_LOG = timedelta(days=30)
#: Messages sent per worker round, so a long outage does not hold the round up.
PER_ROUND = 25
UNSET: Any = object()
TEST_TITLE = "LibraryAssembler: a test message"
TEST_BODY = "If you can read this, this target works."


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _invalid(what: str, problem: str) -> Refusal:
    return Refusal("connection_invalid", {"what": what, "problem": problem})


def clean_name(name: str | None) -> str:
    text = re.sub(r"\s+", " ", name or "").strip()
    if not text:
        raise _invalid("name", "cannot be empty")
    if len(text) > 100:
        raise _invalid("name", "can be at most 100 characters")
    return text


def clean_address(address: str | None) -> str:
    text = (address or "").strip()
    if not text:
        raise _invalid("address", "cannot be empty")
    if len(text) > 2000:
        raise _invalid("address", "is too long")
    if not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", text):
        raise _invalid("address", "must be an Apprise address such as ntfy://topic or json://host/path")
    return text


def clean_events(events: Any) -> list[str]:
    """The events asked for, in the list's order; anything not an event is refused."""
    wanted = list(events) if events is not None else list(DEFAULTS)
    known = {event.value for event in Event}
    for item in wanted:
        if item not in known:
            raise _invalid("event", f"“{item}” is not one the library sends")
    return [event.value for event in Event if event.value in wanted]


# --- reading --------------------------------------------------------------------------------------------------------


def targets(session: Session) -> list[Target]:
    return list(session.scalars(select(Target).order_by(Target.name)))


def get_target(session: Session, target_id: int) -> Target:
    found = session.get(Target, target_id)
    if found is None:
        raise Refusal("connection_not_found", {"what": f"Notification target {target_id}"})
    return found


def deliveries(session: Session, target_id: int, limit: int = 50) -> list[Delivery]:
    return list(session.scalars(select(Delivery).where(Delivery.target_id == target_id)
                                .order_by(Delivery.id.desc()).limit(limit)))


def queued(session: Session, target_id: int) -> int:
    return len(session.scalars(select(Message.id).where(Message.target_id == target_id,
                                                        Message.state == "queued")).all())


def base_url() -> str:
    try:
        return (current_app.config.get("BASE_URL") or "").rstrip("/")
    except RuntimeError:
        return ""


def links_work() -> bool:
    """Whether a message can carry a link: the household's base URL is set."""
    return bool(base_url())


# --- recording ------------------------------------------------------------------------------------------------------


def _visible(target: Target) -> dict[str, Any]:
    return {"name": target.name, "events": list(target.events), "enabled": target.enabled, "state": target.state}


def _record(session: Session, acting: Acting, subject: str, old: dict[str, Any] | None, new: dict[str, Any] | None,
            address_changed: bool, now: datetime) -> None:
    changed = {key: value for key, value in (new or {}).items() if (old or {}).get(key) != value}
    attributes: dict[str, Any] = {"setting": subject, "old": {key: (old or {}).get(key) for key in changed},
                                  "new": changed, "address_changed": address_changed}
    recording.record(session, ActivityKind.SETTINGS_CHANGE, acting.actor, through=acting.through,
                     outcome=ActivityOutcome.SUCCEEDED,
                     generated=[NewEntity(EntityKind.SETTING, subject_id=subject, attributes=attributes)], now=now)


# --- testing --------------------------------------------------------------------------------------------------------


def _log(session: Session, target: Target, outcome: str, now: datetime, *, message: Message | None = None,
         detail: str | None = None, event: str | None = None) -> None:
    session.add(Delivery(target_id=target.id, message_id=message.id if message else None, at=now, outcome=outcome,
                         event=event, detail=(detail or "")[:300] or None))


def _put_off(target: Target, code: str, details: dict[str, Any]) -> None:
    target.state = "off"
    target.reason_code = code
    target.reason_details = reasons.record(code, reasons.Outcome.CONNECTION, details)


def _test(session: Session, target: Target, now: datetime) -> bool:
    """Send the test message. A pass puts the target working, a failure puts it off with the reason."""
    problem = sender.send(target.address, TEST_TITLE, TEST_BODY)
    _log(session, target, "test", now, detail=problem or "The test message was sent.")
    if problem is None:
        target.state, target.reason_code, target.reason_details = "active", None, None
        target.unhealthy, target.last_sent_at = False, now
        return True
    target.enabled = False
    _put_off(target, "connection_off_failed_test_on_save", {"connection": target.name, "error": problem})
    return False


# --- changing -------------------------------------------------------------------------------------------------------


def add_target(session: Session, acting: Acting, *, name: str, address: str, events: Any = None) -> Target:
    require(acting.role, Area.HOUSEHOLD_SETTINGS)
    clean, wanted = clean_name(name), clean_events(events)
    where = clean_address(address)
    if session.scalar(select(Target).where(Target.name == clean)) is not None:
        raise Refusal("connection_name_taken", {"name": clean})
    now = _now()
    target = Target(name=clean, address=where, events=wanted, enabled=True, state="untested", created_at=now,
                    updated_at=now)
    session.add(target)
    session.flush()
    _test(session, target, now)
    session.flush()
    _record(session, acting, f"notification_target:{target.id}", None, _visible(target), True, now)
    return target


def edit_target(session: Session, acting: Acting, target_id: int, *, name: Any = UNSET, address: Any = UNSET,
                events: Any = UNSET) -> Target:
    """Change a target. An address left out or blank is kept; a new one is tested again."""
    require(acting.role, Area.HOUSEHOLD_SETTINGS)
    target = get_target(session, target_id)
    before = _visible(target)
    new_name = clean_name(name) if name is not UNSET else target.name
    other = session.scalar(select(Target).where(Target.name == new_name))
    if other is not None and other.id != target.id:
        raise Refusal("connection_name_taken", {"name": new_name})
    new_events = clean_events(events) if events is not UNSET else list(target.events)
    new_address = clean_address(address) if address is not UNSET and (address or "").strip() else None
    now = _now()
    target.name, target.events = new_name, new_events
    if new_address is not None:
        target.address, target.enabled = new_address, True
        _test(session, target, now)
    target.updated_at = now
    session.flush()
    if _visible(target) != before or new_address is not None:
        _record(session, acting, f"notification_target:{target.id}", before, _visible(target),
                new_address is not None, now)
    return target


def set_enabled(session: Session, acting: Acting, target_id: int, enabled: bool) -> Target:
    require(acting.role, Area.HOUSEHOLD_SETTINGS)
    target = get_target(session, target_id)
    before = _visible(target)
    now = _now()
    target.enabled = bool(enabled)
    if enabled:
        target.state, target.reason_code, target.reason_details = "untested", None, None
        _test(session, target, now)
    else:
        _put_off(target, "connection_off_by_admin", {"connection": target.name})
    target.updated_at = now
    session.flush()
    _record(session, acting, f"notification_target:{target.id}", before, _visible(target), False, now)
    return target


def test_target(session: Session, acting: Acting, target_id: int) -> tuple[Target, bool]:
    """Send a test message now. A target that was off and passes is working again."""
    require(acting.role, Area.HOUSEHOLD_SETTINGS)
    target = get_target(session, target_id)
    before = _visible(target)
    now = _now()
    passed = _test(session, target, now)
    if passed:
        target.enabled = True
    target.updated_at = now
    session.flush()
    if _visible(target) != before:
        _record(session, acting, f"notification_target:{target.id}", before, _visible(target), False, now)
    return target, passed


def remove_target(session: Session, acting: Acting, target_id: int) -> None:
    require(acting.role, Area.HOUSEHOLD_SETTINGS)
    target = get_target(session, target_id)
    before = _visible(target)
    session.execute(delete(Delivery).where(Delivery.target_id == target.id))
    session.execute(delete(Message).where(Message.target_id == target.id))
    session.delete(target)
    session.flush()
    _record(session, acting, f"notification_target:{target_id}", before, None, False, _now())


# --- queueing and sending -------------------------------------------------------------------------------------------


def enqueue(session: Session, event: Event, title: str, body: str, path: str | None = None, *,
            now: datetime | None = None) -> int:
    """Queue one message for every working target that wants this event. Returns how many were queued."""
    when = now or _now()
    root = base_url()
    link = f"{root}{path}" if root and path else None
    made = 0
    for target in session.scalars(select(Target).where(Target.enabled.is_(True), Target.state != "off")):
        if event.value not in (target.events or []):
            continue
        session.add(Message(target_id=target.id, event=event.value, title=title[:200], body=body, link=link,
                            state="queued", attempts=0, next_attempt_at=when, created_at=when))
        made += 1
    session.flush()
    return made


def _text(message: Message) -> str:
    return f"{message.body}\n{message.link}" if message.link else message.body


def due_ids(session: Session, now: datetime | None = None) -> list[int]:
    """The queued messages that are due, oldest first, as many as one round sends."""
    when = now or _now()
    return list(session.scalars(select(Message.id).where(Message.state == "queued", Message.next_attempt_at <= when)
                                .order_by(Message.id).limit(PER_ROUND)))


def deliver_one(session: Session, message_id: int, now: datetime | None = None) -> bool:
    """Try to send one message. Returns whether it went. The worker gives each message its own session so the
    database is not held while a slow service answers."""
    when = now or _now()
    message = session.get(Message, message_id)
    if message is None or message.state != "queued":
        return False
    target = session.get(Target, message.target_id)
    if target is None or not target.enabled or target.state == "off":
        message.state, message.finished_at = "dropped", when
        if target is not None:
            _log(session, target, "dropped", when, message=message, event=message.event,
                 detail="The target was switched off.")
        return False
    problem = sender.send(target.address, message.title, _text(message))
    message.attempts += 1
    if problem is None:
        message.state, message.finished_at = "sent", when
        target.unhealthy, target.last_sent_at = False, when
        if target.state == "untested":
            target.state = "active"
        _log(session, target, "sent", when, message=message, event=message.event)
        return True
    if when - message.created_at >= DROP_AFTER:
        message.state, message.finished_at = "dropped", when
        target.unhealthy = True
        _log(session, target, "dropped", when, message=message, event=message.event,
             detail=f"Given up after a day: {problem}")
    else:
        wait = RETRY[min(message.attempts - 1, len(RETRY) - 1)]
        message.next_attempt_at = when + wait
        _log(session, target, "failed", when, message=message, event=message.event,
             detail=f"{problem} Trying again in {_words(wait)}.")
    return False


def deliver_due(session: Session, now: datetime | None = None) -> int:
    """Send what is due, oldest first. Returns how many went."""
    sent = sum(1 for message_id in due_ids(session, now) if deliver_one(session, message_id, now))
    session.flush()
    return sent


def _words(span: timedelta) -> str:
    minutes = int(span.total_seconds() // 60)
    return f"{minutes // 60} hour{'s' if minutes // 60 != 1 else ''}" if minutes >= 60 else \
        f"{minutes} minute{'s' if minutes != 1 else ''}"


def purge(session: Session, now: datetime | None = None) -> int:
    """Forget the delivery log and finished messages older than 30 days."""
    cutoff = (now or _now()) - KEEP_LOG
    removed = session.execute(delete(Delivery).where(Delivery.at < cutoff)).rowcount or 0
    session.execute(delete(Message).where(Message.state != "queued", Message.finished_at < cutoff))
    return removed


# --- health ---------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Health:
    name: str
    ok: bool
    state: str
    reason_code: str | None = None
    reason: str | None = None
    detail: str | None = None


def health(session: Session) -> list[Health]:
    """Each target with its state: working, not tried yet, off, or dropping messages."""
    found = []
    for target in targets(session):
        if target.state == "off" or not target.enabled:
            why = reasons.sentence(target.reason_code, target.reason_details or {}) if target.reason_code else None
            found.append(Health(target.name, False, "off", target.reason_code, why))
        elif target.unhealthy:
            found.append(Health(target.name, False, "dropping messages", None,
                                f"A message to {target.name} was given up after a day. It is working again once a "
                                "send succeeds.", None))
        else:
            found.append(Health(target.name, True, "working" if target.state == "active" else "not tried yet"))
    return found


def seen(session: Session, key: str) -> Seen | None:
    return session.get(Seen, key)


def event_label(event: str) -> str:
    return INFO[Event(event)].label


def event_choices() -> list[tuple[str, str, bool]]:
    """(key, what a person reads, wanted unless changed) for each event, for the form."""
    return [(event.value, info.label, info.default) for event, info in INFO.items()]


def why(target: Target) -> str | None:
    """The reason a target is off, in words."""
    return reasons.sentence(target.reason_code, target.reason_details or {}) if target.reason_code else None
