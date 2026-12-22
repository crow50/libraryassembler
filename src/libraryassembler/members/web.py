"""What every request does about who is making it: find the member, require sign-in, check the form token.

This is the pages' front. The API has its own: it never reads the session cookie and is not covered by the form
token (it carries an Authorization header instead, spec 4.15); until API keys arrive every API route that is not
marked public refuses with ``api_key_missing``, so a route added in the meantime is closed by default.
"""
from __future__ import annotations

from collections.abc import Callable
from urllib.parse import urlencode

from flask import Flask, current_app, g, redirect, request
from flask_wtf.csrf import CSRFError, CSRFProtect

from ..api.problems import ApiRefusal
from ..api.spec import PREFIX
from ..database import get_session
from ..provenance.vocabulary import Through
from ..refusal import Refusal
from ..ui import page_refusal
from . import proxies, service, sessions
from .models import Member
from .service import Acting


def is_api_request() -> bool:
    return request.path == PREFIX or request.path.startswith(PREFIX + "/")


def acting() -> Acting:
    """Who is making this request: the signed-in member, at a page. Only for a route that is not public."""
    return Acting.of(g.member, through=Through.WEB)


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
        if is_api_request():
            if view is not None and not sessions.is_public(view):
                raise ApiRefusal("api_key_missing")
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


__all__ = ["acting", "client_address", "keep_signed_in", "init_app", "is_api_request", "token_exempt"]
