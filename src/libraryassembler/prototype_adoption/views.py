"""PROTOTYPE adoption preview (#60). Throwaway: wipe me.

Question: does the shared bulk and adoption preview (#48) stay usable at the size of a whole existing library?

Plan: ONE route, three structurally different layouts of the same preview, switched with ``?variant=``:
  flat       - the literal from-and-to table, one row per file, paged, group headers inside the page
  tree       - groups first (source, then author), each collapsed, opened one at a time
  exceptions - counts and warnings first; only rows that need a look are listed, the rest is one pattern

A second switch, ``?ack=``, moves the acknowledgement: end of every page, a bar that stays on screen, or
its own step. ``?htmx=0`` loads no script at all (plain forms and redirects, the ADR 0005 baseline);
otherwise htmx boosts every link and form and the server answers a boosted request with just the app fragment.

State is in memory. Nothing is moved: "run" only builds the list of moves it would journal.
"""
from __future__ import annotations

import threading
import time
from urllib.parse import parse_qsl, urlencode

from flask import Blueprint, abort, current_app, redirect, render_template, request, url_for

from . import scan

bp = Blueprint("adoption", __name__, url_prefix="/prototype/adoption", template_folder="templates", static_folder="static")

VARIANTS = [("flat", "Flat: every file, paged"), ("tree", "Tree: groups first, opened one at a time"),
            ("exceptions", "Exceptions: warnings first, one pattern for the rest")]
ACKS = [("end", "ack at the end of the page"), ("sticky", "ack in a bar that stays on screen"), ("step", "ack on its own step")]
PAGE = 100          # file rows per page (flat), items per page (exceptions), authors per page (tree)
STATE: dict = dict(plan=None, building=False, progress=("starting", 0, 1), error=None, last_ms=None)


# ----------------------------------------------------------------------------- building
def start_build() -> None:
    if STATE["building"]:
        return
    STATE.update(building=True, error=None, progress=("starting", 0, 1))
    source = current_app.config["ADOPTION_SOURCE"]

    def work():
        try:
            t = time.perf_counter()
            STATE["plan"] = scan.build(source, progress=lambda *a: STATE.update(progress=a))
            STATE["last_ms"] = (time.perf_counter() - t) * 1000
        except Exception as e:        # prototype: show it, do not hide it
            STATE["error"] = repr(e)
        finally:
            STATE["building"] = False

    threading.Thread(target=work, daemon=True).start()


# ----------------------------------------------------------------------------- helpers
def is_htmx() -> bool:
    return request.headers.get("HX-Request") == "true"


def u(**changes) -> str:
    """Current URL with some query params changed; a value of None removes the param."""
    args = {k: v for k, v in request.args.items()}
    for k, v in changes.items():
        if v is None:
            args.pop(k, None)
        else:
            args[k] = v
    return request.path + ("?" + urlencode(args) if args else "")


def common() -> dict:
    variant = request.args.get("variant", "flat")
    if variant not in dict(VARIANTS):
        variant = "flat"
    ack = request.args.get("ack", "end")
    if ack not in dict(ACKS):
        ack = "end"
    plan = STATE["plan"]
    t = plan.tally()
    total = plan.tally(only_selected=False) if plan.excluded else t
    return dict(variant=variant, variants=VARIANTS, ack_mode=ack, acks=ACKS, plan=plan, t=t, total=total, u=u,
                htmx=request.args.get("htmx") != "0", cur=request.full_path.rstrip("?"), tops=scan.TOPS, warnings=scan.WARNINGS,
                warn_order=scan.WARN_ORDER, human=scan.human, error=request.args.get("error"), rev=plan.rev, PAGE=PAGE)


def back():
    ret = request.form.get("ret", "")
    if not ret.startswith("/prototype/adoption/"):
        ret = url_for(".index")
    return redirect(ret)


def paginate(n: int, page: int, per: int = PAGE) -> dict:
    pages = max(1, -(-n // per))
    page = min(max(1, page), pages)
    window = sorted({1, 2, page - 2, page - 1, page, page + 1, page + 2, pages - 1, pages} & set(range(1, pages + 1)))
    return dict(page=page, pages=pages, n=n, start=(page - 1) * per, end=min(n, page * per), window=window)


def render(template: str, **ctx) -> str:
    """A boosted (htmx) request gets just the app fragment; a plain request gets the whole page around it."""
    t0 = time.perf_counter()
    if not is_htmx():
        ctx["inner"] = template
        template = "page.html"
    html = render_template(f"prototype_adoption/{template}", **ctx)
    ms = (time.perf_counter() - t0) * 1000
    return html.replace("<!--RENDER-->", f"{ms:.0f} ms render, {len(html) / 1024:.0f} KB html")


# ----------------------------------------------------------------------------- views
@bp.get("/")
def index():
    if STATE["building"] or STATE["plan"] is None:
        if STATE["plan"] is None and not STATE["building"] and not STATE["error"]:
            start_build()
        return render("building.html", st=STATE, htmx=request.args.get("htmx") != "0", variant=request.args.get("variant", "flat"),
                      variants=VARIANTS, acks=ACKS, ack_mode=request.args.get("ack", "end"), u=u, cur=request.full_path)
    c = common()
    plan = c["plan"]
    v = c["variant"]
    if v == "flat":
        c.update(flat_ctx(plan))
    elif v == "tree":
        c.update(tree_ctx(plan))
    else:
        c.update(exceptions_ctx(plan))
    return render(f"{v}.html", **c)


def flat_ctx(plan) -> dict:
    """Filter items, then walk them accumulating file rows until the page is full."""
    kind, warn, q = request.args.get("kind"), request.args.get("warn"), request.args.get("q", "").lower().strip()
    hide = request.args.get("hide") == "1"
    its = [i for i in plan.items
           if (not kind or i.top == kind) and (not warn or warn in i.warns)
           and (not hide or plan.selected(i)) and (not q or q in f"{i.src} {i.dst}".lower())]
    n = sum(len(i.files) for i in its)
    pg = paginate(n, request.args.get("page", 1, type=int), request.args.get("per", PAGE, type=int))   # per= only to measure an unpaged table
    rows, pos = [], 0
    for it in its:
        k = len(it.files)
        if pos + k <= pg["start"]:
            pos += k
            continue
        for j, f in enumerate(it.files):
            if pg["start"] <= pos + j < pg["end"]:
                rows.append((it, j, f))
        pos += k
        if pos >= pg["end"]:
            break
    return dict(rows=rows, pg=pg, f_kind=kind, f_warn=warn, f_q=q, f_hide=hide, n_items=len(its))


def tree_ctx(plan) -> dict:
    open_top = request.args.get("open")
    if open_top not in plan.tops:
        open_top = None
    akey, item_id = request.args.get("author"), request.args.get("item", type=int)
    q = request.args.get("q", "").lower().strip()
    authors, pg, shown = [], None, []
    if open_top:
        keys = [k for k in plan.authors if k.startswith(open_top + "/") and (not q or q in k.lower())]
        pg = paginate(len(keys), request.args.get("page", 1, type=int), 30)
        authors = keys[pg["start"]:pg["end"]]
    if akey in plan.authors:
        shown = plan.authors[akey]
    return dict(open_top=open_top, authors=authors, pg=pg, akey=akey if akey in plan.authors else None,
                author_items=shown, item_id=item_id, f_q=q)


def exceptions_ctx(plan) -> dict:
    warn = request.args.get("warn")
    if warn not in scan.WARNINGS:
        warn = None
    items = []
    if warn:
        items = [i for i in plan.items if warn in i.warns]
    pg = paginate(len(items), request.args.get("page", 1, type=int), 50)
    q = request.args.get("q", "").lower().strip()
    found = [k for k in plan.authors if q in k.lower()][:15] if q else []
    clean = [i for i in plan.items if not i.warns]
    sample = clean[:: max(1, len(clean) // 8)][:8]
    n_marked = {w: sum(i.id in plan.excluded for i in plan.items if w in i.warns) for w in scan.WARN_ORDER}
    return dict(f_warn=warn, ex_items=items[pg["start"]:pg["end"]], pg=pg, f_q=q, found=found, clean=len(clean), sample=sample,
                n_marked=n_marked)


@bp.get("/confirm")
def confirm():
    if STATE["plan"] is None:
        return redirect(url_for(".index"))
    c = common()
    c["ack_mode"] = "step"
    return render("confirm.html", **c)


# ----------------------------------------------------------------------------- actions
@bp.post("/toggle")
def toggle():
    plan = STATE["plan"]
    key, mode = request.form["key"], request.form["mode"]
    if key.isdigit():
        key = int(key)
    elif key not in plan.tops and key not in plan.authors:
        abort(404)
    if mode == "exclude":
        plan.excluded.add(key)
    elif mode == "include":
        plan.excluded.discard(key)
        if isinstance(key, str) and key in plan.tops:         # re-including a top group also forgets its per-author exclusions
            plan.excluded -= {k for k in plan.excluded if isinstance(k, str) and k.startswith(key + "/")}
    elif mode == "only":                                       # leave out everything except this group
        plan.excluded = {t for t in plan.tops if not (isinstance(key, str) and (key == t or key.startswith(t + "/")))}
        if isinstance(key, str) and "/" in key:
            plan.excluded |= {k for k in plan.authors if k.startswith(key.split("/")[0] + "/") and k != key}
    plan.rev += 1
    return back()


@bp.post("/warn")
def warn_toggle():
    plan = STATE["plan"]
    code, mode = request.form["code"], request.form["mode"]
    if code not in scan.WARNINGS:
        abort(404)
    ids = {i.id for i in plan.items if code in i.warns}
    plan.excluded = plan.excluded | ids if mode == "exclude" else plan.excluded - ids
    plan.rev += 1
    return back()


@bp.post("/clear")
def clear():
    STATE["plan"].excluded = set()
    STATE["plan"].rev += 1
    return back()


@bp.post("/build")
def rebuild():
    start_build()
    return redirect(url_for(".index", **{k: v for k, v in request.args.items()}))


def refuse(msg: str):
    ret = request.form.get("ret", "")
    if not ret.startswith("/prototype/adoption/"):
        ret = url_for(".index")
    path, _, qs = ret.partition("?")
    args = [(k, v) for k, v in parse_qsl(qs) if k != "error"] + [("error", msg)]
    return redirect(path + "?" + urlencode(args) + "#ack")      # without the anchor a plain redirect lands at the top, away from the box


@bp.post("/run")
def run():
    """Stand-in for 'start the adoption'. Checks the acknowledgement and that the page the household saw is
    still the plan, then builds the list of journal rows it would write. Moves nothing."""
    plan = STATE["plan"]
    if request.form.get("rev", type=int) != plan.rev:
        return refuse("The selection changed (another tab, or Back) since you opened this page. Check the counts, then acknowledge again.")
    if request.form.get("understood") != "on":
        return refuse("Tick the box to confirm. Nothing has been moved.")
    t0 = time.perf_counter()
    journal = [(it.id, op, it.src, name, dst) for it in plan.items if plan.selected(it) for op, name, dst, _s in it.files if op != "missing"]
    ms = (time.perf_counter() - t0) * 1000
    return render("ran.html", variant="flat", variants=VARIANTS, acks=ACKS, ack_mode="end", u=u, htmx=request.args.get("htmx") != "0",
                  cur="", t=plan.tally(), n=len(journal), ms=ms, human=scan.human, plan=plan, tops=scan.TOPS)
