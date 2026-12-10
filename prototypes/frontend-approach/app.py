"""PROTOTYPE, throwaway. Question (ticket #34): server-rendered pages or React over a JSON API?

One flow, built twice on the same in-memory state: the bulk-move preview with undo.
  /ssr    Jinja pages, plain forms, full-page POST/redirect (zero JS)
  /react  React (CDN, no build step) over the JSON API at /api/*
Run: python prototypes/frontend-approach/app.py   -> http://localhost:5055
State is in memory; restart to reset.
"""
from flask import Flask, jsonify, redirect, render_template_string, request, url_for
import copy, itertools

app = Flask(__name__)

SEED = [
    ("Frank Herbert/Dune/Dune - Frank Herbert.epub", "Frank Herbert/Dune (Dune #1)/Dune - Frank Herbert.epub", "ok"),
    ("Frank Herbert/Dune Messiah/Dune Messiah - Frank Herbert.epub", "Frank Herbert/Dune Messiah (Dune #2)/Dune Messiah - Frank Herbert.epub", "ok"),
    ("Frank Herbert/Dune/Dune - Frank Herbert.m4b", "Frank Herbert/Dune (Dune #1)/Dune - Frank Herbert.m4b", "risky: second format shares the folder"),
    ("Ursula K. Le Guin/A Wizard of Earthsea/part01.mp3", "Ursula K. Le Guin/A Wizard of Earthsea (Earthsea #1)/part01.mp3", "ok"),
    ("Ursula K. Le Guin/A Wizard of Earthsea/part02.mp3", "Ursula K. Le Guin/A Wizard of Earthsea (Earthsea #1)/part02.mp3", "ok"),
    ("Ursula K. Le Guin/The Tombs of Atuan/Tombs.epub", "Ursula K. Le Guin/The Tombs of Atuan (Earthsea #2)/Tombs.epub", "ok"),
    ("N. K. Jemisin/The Fifth Season/The Fifth Season.epub", "N. K. Jemisin/The Fifth Season (Broken Earth #1)/The Fifth Season.epub", "ok"),
    ("N. K. Jemisin/The Obelisk Gate/The Obelisk Gate.epub", "N. K. Jemisin/The Obelisk Gate (Broken Earth #2)/The Obelisk Gate.epub", "ok"),
    ("N. K. Jemisin/The Stone Sky/Stone Sky.epub", "N. K. Jemisin/The Stone Sky (Broken Earth #3)/The Stone Sky.epub", "overwrite: destination occupied"),
    ("Becky Chambers/The Long Way/Long Way.epub", "Becky Chambers/The Long Way (Wayfarers #1)/Long Way.epub", "ok"),
    ("Becky Chambers/A Closed and Common Orbit/orbit.epub", "Becky Chambers/A Closed and Common Orbit (Wayfarers #2)/orbit.epub", "ok"),
    ("Andy Weir/Project Hail Mary/phm.epub", "Andy Weir/Project Hail Mary/phm.epub", "ok"),
]
ids = itertools.count(1)

def fresh():
    return {
        "rule": "{Root}/{Author}/{Title} ({Series} #{n})/",
        "batch": None,  # None | "applied" | "undone"
        "moves": [{"id": next(ids), "src": s, "dst": d, "flag": f, "selected": f.split(":")[0] != "overwrite",
                   "state": "planned"} for s, d, f in SEED if s != d],
        "journal": [],
    }
S = fresh()

def tick(msg): S["journal"].append(msg)

def toggle(i):
    m = next(m for m in S["moves"] if m["id"] == i)
    if S["batch"] is None: m["selected"] = not m["selected"]

def apply_():
    if S["batch"]: return
    n = 0
    for m in S["moves"]:
        if m["selected"]: m["state"] = "moved"; n += 1
    S["batch"] = "applied"; tick(f"applied batch: {n} moves journaled")

def undo_one(i):
    m = next(m for m in S["moves"] if m["id"] == i)
    if m["state"] == "moved": m["state"] = "undone"; tick(f"undid {m['src']}")

def undo_batch():
    n = 0
    for m in S["moves"]:
        if m["state"] == "moved": m["state"] = "undone"; n += 1
    S["batch"] = "undone"; tick(f"undid batch: {n} moves")

def reset():
    global S; S = fresh()

# ---------- JSON API (used by React) ----------
@app.get("/api/plan")
def api_plan(): return jsonify(S)
@app.post("/api/plan/toggle/<int:i>")
def api_toggle(i): toggle(i); return jsonify(S)
@app.post("/api/plan/apply")
def api_apply(): apply_(); return jsonify(S)
@app.post("/api/moves/<int:i>/undo")
def api_undo_one(i): undo_one(i); return jsonify(S)
@app.post("/api/plan/undo")
def api_undo(): undo_batch(); return jsonify(S)
@app.post("/api/reset")
def api_reset(): reset(); return jsonify(S)

# ---------- server-rendered ----------
SSR = """<!doctype html><title>SSR prototype</title>
<style>body{font:15px system-ui;max-width:900px;margin:2em auto}td,th{padding:4px 8px;text-align:left}
.risky{background:#fff3cd}.overwrite{background:#f8d7da}.moved{color:#198754}.undone{color:#888;text-decoration:line-through}
nav a{margin-right:1em}</style>
<nav><a href="/">home</a><a href="/ssr">SSR</a><a href="/react">React</a></nav>
<h2>Naming rule changed (server-rendered)</h2>
<p>New rule: <code>{{S.rule}}</code> &mdash; {{S.moves|length}} files would move.
 Batch: <b>{{S.batch or 'preview'}}</b></p>
<form method="post" action="/ssr/act"><table>
<tr><th>{% if not S.batch %}Move?{% endif %}<th>From<th>To<th>Flag<th>State</tr>
{% for m in S.moves %}<tr class="{{m.flag.split(':')[0]}}">
<td>{% if not S.batch %}<input type="checkbox" name="sel" value="{{m.id}}" {{'checked' if m.selected}}>{% endif %}
<td>{{m.src}}<td>{{m.dst}}<td>{{m.flag if m.flag!='ok'}}
<td class="{{m.state}}">{{m.state}} {% if m.state=='moved' %}<button name="undo" value="{{m.id}}">undo</button>{% endif %}</tr>
{% endfor %}</table>
{% if not S.batch %}<button name="do" value="apply">Apply {{S.moves|selectattr('selected')|list|length}} moves</button>
{% elif S.batch=='applied' %}<button name="do" value="undo">Undo whole batch</button>{% endif %}
<button name="do" value="reset">Reset prototype</button></form>
<h3>Journal</h3><ul>{% for j in S.journal %}<li>{{j}}{% endfor %}</ul>"""

@app.get("/ssr")
def ssr(): return render_template_string(SSR, S=S)

@app.post("/ssr/act")
def ssr_act():
    f = request.form
    if "undo" in f: undo_one(int(f["undo"]))
    elif f.get("do") == "reset": reset()
    else:
        if not S["batch"]:
            sel = {int(x) for x in f.getlist("sel")}
            for m in S["moves"]: m["selected"] = m["id"] in sel
        if f.get("do") == "apply": apply_()
        elif f.get("do") == "undo": undo_batch()
    return redirect(url_for("ssr"))

# ---------- React (no build step: CDN + Babel in browser) ----------
REACT = """<!doctype html><title>React prototype</title>
<style>body{font:15px system-ui;max-width:900px;margin:2em auto}td,th{padding:4px 8px;text-align:left}
.risky{background:#fff3cd}.overwrite{background:#f8d7da}.moved{color:#198754}.undone{color:#888;text-decoration:line-through}
nav a{margin-right:1em}</style>
<nav><a href="/">home</a><a href="/ssr">SSR</a><a href="/react">React</a></nav>
<div id=root>loading...</div>
<script src="https://unpkg.com/react@18/umd/react.development.js"></script>
<script src="https://unpkg.com/react-dom@18/umd/react-dom.development.js"></script>
<script src="https://unpkg.com/@babel/standalone/babel.min.js"></script>
<script type="text/babel">
const {useState,useEffect} = React;
const post = (u) => fetch(u,{method:'POST'}).then(r=>r.json());
function App(){
  const [S,setS] = useState(null);
  useEffect(()=>{fetch('/api/plan').then(r=>r.json()).then(setS)},[]);
  if(!S) return 'loading...';
  const n = S.moves.filter(m=>m.selected).length;
  return <div>
    <h2>Naming rule changed (React over JSON API)</h2>
    <p>New rule: <code>{S.rule}</code> &mdash; {S.moves.length} files would move. Batch: <b>{S.batch||'preview'}</b></p>
    <table><thead><tr><th>{!S.batch&&'Move?'}</th><th>From</th><th>To</th><th>Flag</th><th>State</th></tr></thead><tbody>
    {S.moves.map(m=><tr key={m.id} className={m.flag.split(':')[0]}>
      <td>{!S.batch&&<input type="checkbox" checked={m.selected} onChange={()=>post('/api/plan/toggle/'+m.id).then(setS)}/>}</td>
      <td>{m.src}</td><td>{m.dst}</td><td>{m.flag!=='ok'&&m.flag}</td>
      <td className={m.state}>{m.state} {m.state==='moved'&&<button onClick={()=>post('/api/moves/'+m.id+'/undo').then(setS)}>undo</button>}</td></tr>)}
    </tbody></table>
    {!S.batch&&<button onClick={()=>post('/api/plan/apply').then(setS)}>Apply {n} moves</button>}
    {S.batch==='applied'&&<button onClick={()=>post('/api/plan/undo').then(setS)}>Undo whole batch</button>}
    <button onClick={()=>post('/api/reset').then(setS)}>Reset prototype</button>
    <h3>Journal</h3><ul>{S.journal.map((j,i)=><li key={i}>{j}</li>)}</ul>
  </div>;
}
ReactDOM.createRoot(document.getElementById('root')).render(<App/>);
</script>"""

@app.get("/react")
def react_page(): return REACT

@app.get("/")
def home(): return '<h2>Frontend prototype</h2><a href="/ssr">Server-rendered</a> | <a href="/react">React + JSON API</a>'

if __name__ == "__main__":
    app.run(port=5055, debug=False)
