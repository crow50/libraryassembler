"""Review screenshots, not tests: a fixed set of pages at a phone and a desktop size.

    pip install -e ".[screenshots]" && python -m playwright install chromium    # once
    python e2e/screenshots/capture.py                  # writes screenshots/latest/
    python e2e/screenshots/capture.py --label before   # writes screenshots/before/

It starts the real server on a free port with a new, empty data directory for each viewport, makes the first
admin and two more members through the pages themselves, and walks the list in SHOTS. Nothing is read from
the machine's own library. See docs/screenshots.md for what is pinned and why two runs give the same bytes.
It is a script, not a test: pytest does not collect it and CI does not run it.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import Page, expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 6, 15, 14, 0, tzinfo=timezone.utc)

VIEWPORTS = {
    "phone": {
        "viewport": {"width": 390, "height": 844},
        "device_scale_factor": 2,
        "is_mobile": True,
        "has_touch": True,
    },
    "desktop": {"viewport": {"width": 1280, "height": 800}, "device_scale_factor": 1},
}

# Made up for the run, and never anywhere else.
ADMIN = ("Avery", "correct horse battery staple 7")
MEMBER = ("Blake", "another long sample passphrase 9")

SHOTS: list[Shot] = []


@dataclass
class Shot:
    id: str
    what: str
    ready: str
    run: Callable[[Page, str], None]


def shot(id: str, what: str, ready: str):
    """Add the page below to the list, in order. `ready` is text that must show before the picture is taken."""

    def add(run: Callable[[Page, str], None]):
        SHOTS.append(Shot(id, what, ready, run))
        return run

    return add


@shot("setup", "First start, before any admin exists: the form asks for the setup code printed on the console.",
      "First start")
def _setup(page, base):
    page.goto(f"{base}/setup")


@shot("home-welcome", "Home right after the first admin is made, with the welcome message.", "Welcome, Avery")
def _home_welcome(page, base):
    page.get_by_label("Setup code").fill(CODE["value"])
    page.get_by_label("Name").fill(ADMIN[0])
    page.get_by_label("Password").fill(ADMIN[1])
    page.get_by_role("button", name="Make the first admin").click()


@shot("members", "Settings > Members as the admin, with two members.", "Add a member")
def _members(page, base):
    page.goto(f"{base}/settings/members")
    page.locator("#new-name").fill(MEMBER[0])
    page.locator("#new-role").select_option("member")
    page.locator("#new-password").fill(MEMBER[1])
    page.get_by_role("button", name="Add", exact=True).click()


@shot("home", "Home for a signed-in admin.", "LibraryAssembler")
def _home(page, base):
    page.goto(f"{base}/")


@shot("settings", "The Settings page.", "Settings")
def _settings(page, base):
    page.goto(f"{base}/settings")


@shot("account", "Your account: password, sign out everywhere, API keys (none made).", "Your account")
def _account(page, base):
    page.goto(f"{base}/account")


@shot("add", "The Add page: one search box, and the other ways of adding below it.",
      "Title, author, series, ISBN or ASIN")
def _add(page, base):
    page.goto(f"{base}/add")


@shot("add-manual", "Add one by hand: the form for what no search finds.", "Add one by hand")
def _add_manual(page, base):
    page.goto(f"{base}/add/manual")


@shot("member-remove", "The confirmation before a member is removed.", f"Remove {MEMBER[0]}?")
def _remove(page, base):
    page.goto(f"{base}/settings/members")
    page.get_by_role("link", name=re.compile(f"Remove {MEMBER[0]}")).click()


@shot("sign-in", "The sign-in page, signed out.", "Sign in")
def _sign_in(page, base):
    page.goto(f"{base}/settings/members")  # a signed-in page, so this also covers the redirect
    page.get_by_role("button", name="Sign out").click()


@shot("sign-in-refused", "Sign-in with a wrong password: the refusal message.", "Sign in")
def _refused(page, base):
    page.get_by_label("Name").fill(ADMIN[0])
    page.get_by_label("Password").fill("not the password at all")
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("alert")).to_be_visible()


@shot("not-an-admin", "An ordinary member opening an admin page: what the refusal looks like.",
      "Only an admin may change members.")
def _not_admin(page, base):
    page.get_by_label("Name").fill(MEMBER[0])
    page.get_by_label("Password").fill(MEMBER[1])
    page.get_by_role("button", name="Sign in").click()
    page.goto(f"{base}/settings/members")


CODE = {"value": ""}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_server(home: Path, port: int) -> subprocess.Popen:
    """The real server, on its own port and data directory; returns once it has printed the setup code."""
    env = {**os.environ, "LIBRARYASSEMBLER_HOME": str(home), "PYTHONUNBUFFERED": "1"}
    env.pop("DATABASE_URL", None)
    subprocess.run([sys.executable, "-m", "libraryassembler.cli", "init-db"], env=env, check=True,
                   stdout=subprocess.DEVNULL, cwd=ROOT)
    code = (
        "from libraryassembler.config import AppConfig; from libraryassembler.server import serve; "
        f"serve(AppConfig(port={port}))"
    )
    proc = subprocess.Popen([sys.executable, "-c", code], env=env, cwd=ROOT, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    for line in proc.stdout:  # type: ignore[union-attr]
        found = re.search(r"Setup code: ([A-Z0-9]{4}(?:-[A-Z0-9]{4}){2})", line)
        if found:
            CODE["value"] = found.group(1)
        if "Application startup complete" in line:
            break
    else:
        raise RuntimeError("the server stopped before it was ready")
    # Keep reading, or the pipe fills and the server stops.
    threading.Thread(target=lambda: [None for _ in proc.stdout], daemon=True).start()  # type: ignore[union-attr]
    return proc


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--label", default="latest", help="folder under screenshots/ (default: latest)")
    out = ROOT / "screenshots" / parser.parse_args().label
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    names = [f"{i:02d}-{s.id}.png" for i, s in enumerate(SHOTS, 1)]
    (out / "manifest.json").write_text(json.dumps({
        "app": "LibraryAssembler",
        "label": out.name,
        "clock": NOW.isoformat(),
        "viewports": {"phone": "390x844 at 2x, touch, full page", "desktop": "1280x800 at 1x, full page"},
        "shots": [{"file": n, "what": s.what} for n, s in zip(names, SHOTS)],
    }, indent=2) + "\n")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        for size, options in VIEWPORTS.items():
            (out / size).mkdir()
            home = Path(tempfile.mkdtemp(prefix="libraryassembler-shots-"))
            port = free_port()
            server = start_server(home, port)
            base = f"http://127.0.0.1:{port}"
            context = browser.new_context(locale="en-US", timezone_id="America/New_York", color_scheme="light",
                                          reduced_motion="reduce", service_workers="block", **options)
            try:
                page = context.new_page()
                page.clock.set_fixed_time(NOW)
                for name, step in zip(names, SHOTS):
                    step.run(page, base)
                    if step.ready:
                        expect(page.get_by_text(step.ready).first, step.id).to_be_visible()
                    page.evaluate("document.fonts.ready")
                    page.screenshot(path=out / size / name, full_page=True, animations="disabled", caret="hide",
                                    mask=[page.locator(".build-info")])
            finally:
                context.close()
                server.terminate()
                server.wait(timeout=10)
                shutil.rmtree(home, ignore_errors=True)
        browser.close()
    print(f"wrote {len(names)} shots x {len(VIEWPORTS)} viewports to {out}")


if __name__ == "__main__":
    main()
