"""What every request does about who is making it: find the member, require sign-in, check the form token.

This is the pages' front. The API has its own: it never reads the session cookie and is not covered by the form
token (it carries an Authorization header instead, spec 4.15); until API keys arrive every API route that is not
marked public refuses with ``api_key_missing``, so a route added in the meantime is closed by default.
"""
from __future__ import annotations

from collections.abc import Callable
from urllib.parse import urlencode

from flask import Flask, current_app, g, redirect, request, session
from flask_wtf.csrf import CSRFError, CSRFProtect

from ..api.spec import PREFIX
from ..api import switch
from ..api.problems import ApiRefusal
from ..database import get_session
from ..provenance.vocabulary import Through
from ..refusal import Refusal
from ..ui import page_refusal
from . import keys, proxies, service, sessions
from .models import Member
from .service import Acting


def is_api_request() -> bool:
    return request.path == PREFIX or request.path.startswith(PREFIX + "/")


def acting() -> Acting:
    """Who is making this request: the signed-in member at a page, or the key's member through the API.

    For a route that is not public. Through a key it is the member who answers, and the key's label the software
    agent acting for them (``provenance/recording.py``).
    """
    if g.get("api_key") is not None:
        return Acting.of(g.member, through=Through.API, key=g.api_key.recorded_key)
    return Acting.of(g.member, through=Through.WEB)


def current_key() -> keys.Authenticated:
    """The key this API call came through. Only for an API route that is not public."""
    return g.api_key


def hold_new_key(key: str) -> None:
    """Keep a key just made for its one showing on the page the form redirects to (see ``keys.Reveals``)."""
    token = current_app.extensions[keys.REVEALS_KEY].put(g.member.id, key)
    session["new_key"] = token


def take_new_key() -> str | None:
    """The key this member just made, once. Reading it spends it."""
    token = session.pop("new_key", None)
    return current_app.extensions[keys.REVEALS_KEY].take(token, g.member.id)


def keep_signed_in(member: Member) -> None:
    """After a change that raised a member's session counter, keep the browser that made it signed in when it is
    their own session; every other session of theirs is void."""
    if g.member is not None and g.member.id == member.id and member.removed_at is None:
        sessions.renew(member)


def client_address() -> str:
    """The address of whoever is making this request: the proxy's forwarded one only when a listed proxy sent it."""
    return proxies.client_address(request.remote_addr, request.headers.get("X-Forwarded-For"),
                                  current_app.config["TRUSTED_PROXIES"])


def token_exempt(view: Callable) -> Callable:
    """Mark a view whose posts carry no form token. Only for a throwaway route in a test: the API is exempt by its
    path, and every real form has its token."""
    view.token_exempt = True  # type: ignore[attr-defined]
    return view


def init_app(app: Flask) -> CSRFProtect:
    """Find the member on every request, close what is not public to the signed-out, and check every form's token.

    The form token is checked here and not by Flask-WTF's own hook, so that the rule is by path: everything under the
    API is exempt (it has no cookie to forge a request with, spec 4.15) and nothing else is.
    """
    app.config["WTF_CSRF_CHECK_DEFAULT"] = False
    csrf = CSRFProtect(app)

    @app.errorhandler(CSRFError)
    def token_refused(error: CSRFError):
        return page_refusal(Refusal("csrf_refused"))

    @app.before_request
    def identify():
        g.member = None
        view = app.view_functions.get(request.endpoint) if request.endpoint else None
        if request.endpoint == "static":
            return None  # the package's own styles and scripts, which the sign-in page needs too
        g.api_key = None
        if is_api_request():
            if view is not None and not sessions.is_public(view):
                if not switch.enabled(get_session()):
                    raise ApiRefusal("api_switched_off")  # before the key: nothing is tried, nothing is counted
                _authenticate_api_call()
            return None
        if request.method in app.config["WTF_CSRF_METHODS"] and not getattr(view, "token_exempt", False):
            csrf.protect()
        g.member = sessions.load(get_session())
        refusal = _sign_in_through_proxy(view)
        if refusal is not None:
            return refusal
        if g.member is None and view is not None and not sessions.is_public(view):
            return redirect(_sign_in_url(), code=303)
        return None

    return csrf


def _authenticate_api_call() -> None:
    """Know who an API call is made as from its key, and nothing else: not the session cookie, not the proxy header.

    The member is the key's, with their role as it is now. A read-only key may only read.
    """
    auth = keys.authenticate(get_session(), request.headers.get("Authorization"), client_address())
    g.api_key, g.member = auth, auth.member
    keys.require_scope(auth, request.method)


def _sign_in_through_proxy(view):
    """Sign in the member a trusted proxy names, for a page request. Off until proxies are listed (spec 4.1).

    The header counts only when the connecting address is one of the listed proxies (the forwarded address is not
    consulted, since the header could be forged along with it), and it only ever signs in a member who exists.
    A page the proxy has put a name on is that member's, whatever session the browser held before. The API never
    comes here: it takes a key and nothing else.
    """
    proxy_list = current_app.config["TRUSTED_PROXIES"]
    if not proxy_list or not proxies.is_trusted(request.remote_addr, proxy_list):
        return None
    name = proxies.username_from_header(request.headers.get(current_app.config["PROXY_HEADER"]))
    if name is None:
        return None
    member = service.find(get_session(), name)
    if member is None:
        # A name that is no member's is refused wherever a member is needed. The pages that need nobody (sign-in, and
        # setup while there is no admin) stay open: a person can still use their own name and password there.
        return None if sessions.is_public(view) else page_refusal(Refusal("proxy_member_unknown", {"name": name}))
    if g.member is None or g.member.id != member.id:
        sessions.start(member, remember=False)
        g.member = member
    return None


def _sign_in_url() -> str:
    query = {"next": request.full_path.rstrip("?")} if request.method == "GET" else {}
    return f"{request.script_root}/sign-in" + (f"?{urlencode(query)}" if query else "")


__all__ = ["acting", "client_address", "current_key", "hold_new_key", "init_app", "is_api_request", "keep_signed_in",
           "take_new_key", "token_exempt"]
