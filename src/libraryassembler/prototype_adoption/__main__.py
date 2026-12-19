"""One command: ``python -m libraryassembler.prototype_adoption [--books N] [--source DIR] [--port P]``.

Generates a synthetic library on first run (a few seconds), then serves the preview over it.
"""
import argparse
import tempfile
from pathlib import Path

from flask import Flask, redirect

from . import sample
from .views import bp

ap = argparse.ArgumentParser()
ap.add_argument("--books", type=int, default=3000, help="Calibre books to generate (about 5.3 files per book overall)")
ap.add_argument("--source", help="where the synthetic library lives (default: a temp folder named for --books)")
ap.add_argument("--port", type=int, default=5062)


def make_app(source: str) -> Flask:
    app = Flask(__name__)
    app.config["ADOPTION_SOURCE"] = source
    app.config["TEMPLATES_AUTO_RELOAD"] = True
    app.register_blueprint(bp)
    app.add_url_rule("/", "root", lambda: redirect("/prototype/adoption/?variant=flat"))
    return app


if __name__ == "__main__":
    a = ap.parse_args()
    src = a.source or str(Path(tempfile.gettempdir()) / f"libraryassembler-prototype-60-{a.books}")
    if not Path(src).exists():
        print(f"generating {a.books} Calibre books under {src} ...")
        sample.generate(src, books=a.books)
    print(f"PROTOTYPE adoption preview on http://127.0.0.1:{a.port}/prototype/adoption/  (?variant=flat|tree|exceptions&ack=end|sticky|step&htmx=0)")
    make_app(src).run(host="127.0.0.1", port=a.port, debug=False, threaded=True)
