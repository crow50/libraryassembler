"""Sending one message: the only place Apprise is used (spec 4.13, ADR 0009).

A sender is a function taking the target's address, a title, a body and returning ``None`` when the message went and a
short sentence when it did not. The Apprise one is the default; tests and the first-run checks register their own with
``use``. Apprise is imported when a message is sent, so a server that never has a target never loads it.
"""
from __future__ import annotations

from collections.abc import Callable

Sender = Callable[[str, str, str], "str | None"]


def apprise_sender(address: str, title: str, body: str) -> str | None:
    import apprise  # noqa: PLC0415 - imported late on purpose

    notifier = apprise.Apprise()
    if not notifier.add(address):
        return "Apprise does not understand this address."
    try:
        sent = notifier.notify(title=title, body=body)
    except Exception as error:  # noqa: BLE001 - a plugin's own failure is a failed send, not a crash of the worker
        return type(error).__name__
    return None if sent else "The service did not accept the message."


_sender: Sender = apprise_sender


def use(sender: Sender | None) -> None:
    global _sender
    _sender = sender or apprise_sender


def send(address: str, title: str, body: str) -> str | None:
    return _sender(address, title, body)
