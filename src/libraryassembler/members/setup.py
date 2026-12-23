"""First start: the setup code and the first admin (spec 4.1 and section 5, ADR 0006's one exception, #85).

While the library has no admin, each time the server starts it prints a new **setup code** to the console and keeps
it in memory. The setup page makes the first admin only when given that code, and the code is good once. There is no
default account.

The code goes to standard output and nowhere else: not to the logging system, which the household may keep in a file
(ADR 0006: the one secret that is printed). Under Docker the console ends up in the container's logs, which is accepted
because the code is single-use and stops working once the first admin exists. It lives only in memory, so a restart
ends every old code and prints a new one.
"""
from __future__ import annotations

import hmac
import secrets
import sys
import threading
from datetime import datetime
from typing import TextIO

from flask import Flask
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..database import session_scope
from ..refusal import Refusal
from . import passwords, service
from .models import Member

#: Crockford's base32 without its look-alikes: no I, L, O or U. Twelve characters of it are 60 bits.
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
CODE_LENGTH = 12
_EXTENSION_KEY = "libraryassembler_setup_code"


def new_code() -> str:
    """A fresh setup code, written in groups of four: ``K7QM-2XPD-9TVA``."""
    letters = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
    return "-".join(letters[i:i + 4] for i in range(0, CODE_LENGTH, 4))


def normalise(code: str) -> str:
    """What was typed, as the code is compared: any case, no spaces or hyphens, and 0/O, 1/I/L read as the same."""
    letters = "".join(character for character in (code or "").upper() if character.isalnum())
    return letters.translate(str.maketrans({"O": "0", "I": "1", "L": "1"}))


class SetupCode:
    """The code this process issued, if any. One per application, held in memory only."""

    def __init__(self) -> None:
        self._code: str | None = None
        self._lock = threading.Lock()

    def issue(self) -> str:
        with self._lock:
            self._code = normalise(new_code())
            return "-".join(self._code[i:i + 4] for i in range(0, CODE_LENGTH, 4))

    def use(self, offered: str) -> bool:
        """Spend the code if ``offered`` is it. A right code works once, whatever happens next; a wrong one costs
        nothing, so a mistyped code can be typed again."""
        with self._lock:
            if self._code is None or not hmac.compare_digest(self._code, normalise(offered)):
                return False
            self._code = None
            return True

    def matches(self, offered: str) -> bool:
        """Whether ``offered`` is the code, without spending it."""
        with self._lock:
            return self._code is not None and hmac.compare_digest(self._code, normalise(offered))

    @property
    def issued(self) -> bool:
        return self._code is not None

    def withdraw(self) -> None:
        with self._lock:
            self._code = None


def state(app: Flask) -> SetupCode:
    """The setup code of this application."""
    return app.extensions[_EXTENSION_KEY]


def init_app(app: Flask) -> None:
    app.extensions[_EXTENSION_KEY] = SetupCode()


def is_open(session: Session) -> bool:
    """Whether first-run setup is still open: there is no admin. When it is closed the page is not there."""
    return not service.has_admin(session)


def announce(app: Flask, *, address: str | None = None, stream: TextIO | None = None) -> str | None:
    """On a start with no admin, make a new setup code and print it, and say where to use it. Else print nothing.

    Written to ``stream`` (standard output) and flushed, because a service manager buffers a console it is not
    attached to. Returns the code, or ``None``. The code is never given to the logging system.
    """
    out = stream if stream is not None else sys.stdout
    try:
        with app.app_context(), session_scope(app) as session:
            if not is_open(session):
                state(app).withdraw()
                return None
    except SQLAlchemyError:
        print("LibraryAssembler cannot read its database. Run `libraryassembler init-db`, then start it again; "
              "the setup code is printed once it can.", file=sys.stderr, flush=True)
        return None
    code = state(app).issue()
    where = f"{address}/setup" if address else "/setup"
    print(f"\nLibraryAssembler has no admin yet.\n"
          f"  Setup code: {code}\n"
          f"  Open {where} in a browser, enter the code, and choose a name and password for the first admin.\n"
          f"  The code works once. It is printed here and nowhere else (not in the log file), and each start "
          f"prints a new one until the first admin exists.\n", file=out, flush=True)
    return code


def create_first_admin(app: Flask, session: Session, *, code: str, name: str, password: str,
                       now: datetime | None = None) -> Member:
    """Make the first admin when the code is right.

    The cheap checks come first and a wrong code is refused before any password is hashed, so guessing codes costs the
    guesser and not the server. The code is spent only when everything else has passed, so a short password or a name
    that will not do does not cost a good code; once spent, a second request with the same code finds it gone.
    """
    if not is_open(session):
        raise Refusal("setup_closed")
    if not state(app).matches(code):
        raise Refusal("setup_code_invalid")
    passwords.check(password)
    name = service.clean_name(name)
    if service.find(session, name) is not None:
        raise Refusal("member_name_taken", {"name": name})
    password_hash = passwords.hash_password(password)
    if not state(app).use(code):
        raise Refusal("setup_code_invalid")
    return service.add_first_admin(session, name=name, password_hash=password_hash, now=now)


__all__ = ["ALPHABET", "CODE_LENGTH", "SetupCode", "announce", "create_first_admin", "init_app", "is_open",
           "new_code", "normalise", "state"]
