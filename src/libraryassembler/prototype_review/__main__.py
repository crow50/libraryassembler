"""One command: ``python -m libraryassembler.prototype_review [port]`` serves the prototype."""
import sys

from flask import Flask, redirect

from . import bp

app = Flask(__name__)
app.register_blueprint(bp)
app.add_url_rule("/", "root", lambda: redirect("/prototype/review/?variant=stack"))

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 5059
    print(f"PROTOTYPE review queue on http://127.0.0.1:{port}/prototype/review/  (?variant=stack|table|focus)")
    app.run(host="127.0.0.1", port=port, debug=False)
