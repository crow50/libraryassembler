"""PROTOTYPE review queue (#59). Throwaway: wipe me.

Question: does the review queue work as a server-rendered page (ADR 0005) when
the household works through a real backlog?

Plan: ONE route, three structurally different layouts switched by ``?variant=``:
  stack - every item a card, plain forms + redirect (no JavaScript at all)
  table - dense rows, one per item, htmx swaps the row in place
  focus - master/detail, one item at a time, htmx + a few lines of key handling

The same POST endpoint serves all three: a plain form post redirects back (ADR
0005's baseline); with ``HX-Request`` it returns just the changed fragment.
State is in memory and nothing is written anywhere.
"""
from __future__ import annotations

import copy
import re
from itertools import groupby

from flask import Blueprint, abort, make_response, redirect, render_template, request, url_for

from . import data

bp = Blueprint("review", __name__, url_prefix="/prototype/review",
               template_folder="templates", static_folder="static")

VARIANTS = [
    ("stack", "Stack: cards, plain forms, no JS"),
    ("table", "Table: dense rows, htmx"),
    ("focus", "Focus: master/detail, htmx + keys"),
]
FIELDS = [("title", "Title"), ("authors", "Authors"), ("series", "Series"), ("pos", "Position"),
          ("year", "Year"), ("narrator", "Narrator"), ("duration", "Duration"), ("ident", "ISBN / ASIN")]

STATE: dict = {}


def reset() -> None:
    STATE["items"] = {i["id"]: copy.deepcopy(i) for i in data.ITEMS}
    for it in STATE["items"].values():
        it["status"], it["resolution"] = "open", None
    STATE["log"] = []


reset()


# ------------------------------------------------------------- comparison
def norm(field: str, v):
    """Normalise one value so equal facts compare equal ('Last, First', punctuation, subtitles)."""
    if v in (None, ""):
        return None
    s = str(v)
    if field in ("authors", "narrator"):
        s = re.sub(r"\(.*?\)", "", s)
        names = []
        for n in re.split(r";|&| and ", s):
            if n.count(",") == 1:
                last, first = n.split(",")
                n = f"{first} {last}"
            n = re.sub(r"[.\s]", "", n.lower())
            if n:
                names.append(n)
        return frozenset(names) or None
    if field == "title":
        s = re.sub(r"\(.*?\)", "", s.lower())
        s = re.sub(r"[^a-z0-9 ]", "", s)
        s = re.sub(r"^(the|a|an) ", "", s.strip())
        return re.sub(r"\s+", " ", s).strip() or None
    if field == "pos":
        return f"{float(s):g}"
    if field == "series":
        return re.sub(r"[^a-z0-9]", "", re.sub(r"^the ", "", s.lower()))
    return re.sub(r"[^A-Za-z0-9]", "", s).upper()


def build_matrix(item: dict, max_cands: int = 3) -> dict:
    """Evidence side by side: rows are fields, columns are embedded, parsed name, candidates.

    A candidate cell *agrees* when the file (embedded or parsed name) says the same, *differs*
    when the file says something else, and is *alone* when the file says nothing. A file cell
    is judged against every other column. Candidates are never judged against each other.
    A cell is *empty* when its column has nothing for the field.
    """
    cols = [dict(name="Embedded", sub="read from the file", kind="embedded", d=item["emb"]),
            dict(name="Parsed name", sub="from file and folder names", kind="parsed", d=item["parsed"])]
    for i, c in enumerate(item["cands"][:max_cands]):
        cols.append(dict(name=f"Candidate {i + 1}", sub=" + ".join(c["providers"]), kind="cand",
                         cand=i, d=c, conf=c["conf"], wrong_kind=c["kind"] != item["kind"]))
    fields = [f for f in FIELDS if item["kind"] == "audiobook" or f[0] not in ("narrator", "duration")]
    rows = []
    for key, label in fields:
        ns = [norm(key, c["d"].get(key)) for c in cols]
        file_ns = [n for n in ns[:2] if n is not None]
        cells = []
        for ci, (c, n) in enumerate(zip(cols, ns)):
            raw = c["d"].get(key)
            if n is None:
                cells.append(dict(text="", cls="empty"))
                continue
            if c["kind"] == "cand":            # a candidate is judged against what the file says
                cls = "agree" if n in file_ns else "differs" if file_ns else "alone"
            else:                              # file evidence is judged against everything else
                others = [m for j, m in enumerate(ns) if j != ci and m is not None]
                cls = "agree" if n in others else "differs" if others else "alone"
            cells.append(dict(text=raw, cls=cls))
        rows.append(dict(label=label, cells=cells))
    for ci, c in enumerate(cols):
        if c["kind"] != "cand":
            continue
        compared = [r for r in rows if r["cells"][ci]["cls"] != "empty"
                    and any(r["cells"][j]["cls"] != "empty" for j in (0, 1))]
        match = 0
        for r, f in zip(rows, fields):
            n = norm(f[0], c["d"].get(f[0]))
            if n is not None and n in (norm(f[0], item["emb"].get(f[0])), norm(f[0], item["parsed"].get(f[0]))):
                match += 1
        c["fit"] = f"{match} of {len(compared)} fields match the file"
    return dict(cols=cols, rows=rows, extra=max(0, len(item["cands"]) - max_cands))


def search(kind: str, q: str) -> list[dict]:
    """Stand-in for 'search the metadata provider': token overlap over the catalogue, same kind only."""
    toks = set(re.findall(r"[a-z0-9]+", q.lower()))
    if not toks:
        return []
    out = []
    for w in data.CAT.values():
        if w["kind"] != kind:
            continue
        hay = set(re.findall(r"[a-z0-9]+", f"{w['title']} {w['authors']} {w['series'] or ''}".lower()))
        hit = len(toks & hay)
        if hit:
            out.append(dict(w, conf=round(hit / len(toks | set(re.findall(r'[a-z0-9]+', w['title'].lower()))), 2)))
    return sorted(out, key=lambda w: -w["conf"])[:6]


# ----------------------------------------------------------------- state
def items() -> list[dict]:
    return sorted(STATE["items"].values(), key=lambda i: i["id"])


def counts() -> dict:
    its = items()
    return dict(total=len(its), open=sum(i["status"] == "open" for i in its),
                done=sum(i["status"] == "done" for i in its))


def next_open(after: int | None):
    open_ = [i for i in items() if i["status"] == "open"]
    return next((i for i in open_ if after is None or i["id"] > after), open_[0] if open_ else None)


def groups():
    """Consecutive items of one arrival, so a series pack stays visible as one arrival."""
    return [(data.ARRIVALS[k], list(g)) for k, g in groupby(items(), key=lambda i: i["arrival"])]


def label(m: dict) -> str:
    bits = [m.get("title") or "(untitled)"]
    if m.get("authors"):
        bits.append(m["authors"])
    return " by ".join(bits)


def resolve(item: dict, action: str, form) -> None:
    if action == "confirm":
        m = item["cands"][int(form["cand"])]
        res = dict(action="Confirmed", text=label(m), via=" + ".join(m["providers"]))
    elif action == "pick":
        m = data.CAT[form["key"]]
        res = dict(action="Picked from search", text=label(m), via=" + ".join(m["providers"]))
    elif action == "hand":
        m = {k: form.get(k, "").strip() for k in ("title", "authors", "series", "pos", "year", "narrator")}
        if not m["title"]:
            abort(400, "A title is needed to create a media by hand.")
        res = dict(action="Entered by hand", text=label(m), via="you")
    elif action == "leave":
        res = dict(action="Left unidentified", text="stays in staging", via="you")
    else:
        abort(404)
    item["status"], item["resolution"] = "done", res
    STATE["log"].append((item["id"], action))


# ----------------------------------------------------------------- views
def ctx(variant: str, **kw) -> dict:
    return dict(variant=variant, variants=VARIANTS, c=counts(), groups=groups(), matrix=build_matrix,
                reasons=data.REASONS, arrivals=data.ARRIVALS, **kw)


def is_htmx() -> bool:
    return request.headers.get("HX-Request") == "true"


@bp.get("/")
def index():
    variant = request.args.get("variant", "stack")
    if variant not in dict(VARIANTS):
        variant = "stack"
    q = request.args.get("q", "")
    item_id = request.args.get("item", type=int)
    open_id = request.args.get("open", type=int)
    focus = STATE["items"].get(item_id) or next_open(None) or items()[0]
    c = ctx(variant, q=q, open_id=open_id, focus=focus,
            results=search(STATE["items"][open_id]["kind"], q) if open_id in STATE["items"] and q else [])
    if variant == "focus" and is_htmx():
        return render_template("prototype_review/_focus_main.html", **c)
    return render_template(f"prototype_review/{variant}.html", **c)


@bp.get("/item/<int:item_id>/search")
def item_search(item_id):
    item = STATE["items"][item_id]
    q = request.args.get("q", "")
    return render_template("prototype_review/_results.html", item=item, results=search(item["kind"], q),
                           q=q, variant=request.args.get("variant", "stack"))


@bp.get("/item/<int:item_id>/detail")
def item_detail(item_id):
    """Table variant: open or close the evidence row under an item."""
    item = STATE["items"][item_id]
    return render_template("prototype_review/_table_item.html", i=item, variant="table", c=counts(),
                           matrix=build_matrix, reasons=data.REASONS, arrivals=data.ARRIVALS,
                           expanded=request.args.get("close") is None, standalone=True)


def respond(item: dict, variant: str, bulk_group: str | None = None):
    """After a change: htmx gets the fragment, a plain post gets redirected back to the next open item."""
    nxt = next_open(item["id"])
    if not is_htmx():
        return redirect(url_for(".index", variant=variant, item=nxt["id"] if nxt else None)
                        + (f"#item-{nxt['id']}" if nxt else ""))
    if variant == "table":
        if bulk_group:
            grp = next(g for g in groups() if g[0]["key"] == bulk_group)
            return render_template("prototype_review/_table_group.html", group=grp, variant="table", c=counts(),
                                   matrix=build_matrix, reasons=data.REASONS, arrivals=data.ARRIVALS, oob=True)
        return render_template("prototype_review/_table_item.html", i=item, variant="table", c=counts(),
                               matrix=build_matrix, reasons=data.REASONS, arrivals=data.ARRIVALS,
                               expanded=False, standalone=True)
    target = nxt or item
    c = ctx("focus", q="", open_id=None, focus=target, results=[])
    resp = make_response(render_template("prototype_review/_focus_main.html", **c))
    resp.headers["HX-Push-Url"] = url_for(".index", variant="focus", item=target["id"])
    return resp


@bp.post("/item/<int:item_id>/<action>")
def act(item_id, action):
    item = STATE["items"].get(item_id) or abort(404)
    variant = request.form.get("variant", "stack")
    if action == "undo":
        item["status"], item["resolution"] = "open", None
        STATE["log"].append((item_id, "undo"))
        if not is_htmx():
            return redirect(url_for(".index", variant=variant, item=item_id) + f"#item-{item_id}")
        if variant == "table":
            return respond(item, variant)
        c = ctx("focus", q="", open_id=None, focus=item, results=[])
        resp = make_response(render_template("prototype_review/_focus_main.html", **c))
        resp.headers["HX-Push-Url"] = url_for(".index", variant="focus", item=item_id)
        return resp
    resolve(item, action, request.form)
    return respond(item, variant)


@bp.post("/arrival/<key>/confirm-top")
def confirm_top(key):
    """Confirm the best candidate for every open item of an arrival (series pack)."""
    variant = request.form.get("variant", "stack")
    last = None
    for it in items():
        if it["arrival"] == key and it["status"] == "open" and it["cands"]:
            resolve(it, "confirm", {"cand": "0"})
            last = it
    if last is None:
        abort(400)
    return respond(last, variant, bulk_group=key)


@bp.post("/reset")
def do_reset():
    reset()
    return redirect(url_for(".index", variant=request.form.get("variant", "stack")))
