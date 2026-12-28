"""Every browser asset ships inside the package: no page loads anything from another host.

ADR 0005: htmx and the stylesheet are vendored, never loaded from a CDN, so the
app works offline on a NAS and a visit tells no third party that a
LibraryAssembler is running (#64).

``external_references`` is the guard. The first group of tests checks the guard
itself, so it cannot pass by looking at nothing; the second applies it to every
template and static file in the package.
"""
from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

import libraryassembler
import pytest

PACKAGE = Path(libraryassembler.__file__).resolve().parent
TEMPLATES = PACKAGE / "templates"
STATIC = PACKAGE / "static"

TEMPLATE_SUFFIXES = {".html", ".htm", ".jinja", ".j2"}
STATIC_CODE_SUFFIXES = {".css", ".js", ".mjs", ".svg", ".xml", ".html", ".htm", ".json"}

# Identifiers that look like URLs but are never fetched: XML namespace names
# that vendored code (htmx, Pico) writes as plain strings.
NAMESPACE_IDENTIFIERS = ("http://www.w3.org/",)

# Tag attributes that make the browser load something.
LOADING_ATTRIBUTES = {
    "script": {"src"},
    "img": {"src", "srcset"},
    "source": {"src", "srcset"},
    "audio": {"src"},
    "video": {"src", "poster"},
    "track": {"src"},
    "iframe": {"src"},
    "embed": {"src"},
    "object": {"data"},
    "input": {"src"},
}
LOADING_LINK_RELS = {"stylesheet", "icon", "shortcut", "apple-touch-icon", "preload", "prefetch", "modulepreload",
                     "preconnect", "dns-prefetch", "manifest", "mask-icon"}

ANOTHER_HOST = re.compile(r"^\s*(?:https?:)?//", re.IGNORECASE)
CSS_URL = re.compile(r"url\(\s*(['\"]?)(.*?)\1\s*\)", re.IGNORECASE | re.DOTALL)
CSS_IMPORT = re.compile(r"@import\s+(?:url\(\s*)?['\"]?([^'\")\s;]+)", re.IGNORECASE)
ANY_ABSOLUTE_URL = re.compile(r"""(?:https?:)?//[A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,}[^\s"'<>)]*""")


def _points_elsewhere(value: str) -> bool:
    value = value.strip()
    if value.lower().startswith("data:"):
        return False
    if value.lower().startswith(NAMESPACE_IDENTIFIERS):
        return False
    return bool(ANOTHER_HOST.match(value))


def _srcset_urls(value: str) -> list[str]:
    return [candidate.strip().split()[0] for candidate in value.split(",") if candidate.strip()]


class _AssetTags(HTMLParser):
    """Collects the URLs a page makes the browser fetch from another host."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: list[str] = []
        self._in_style = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: (value or "") for name, value in attrs}
        for attribute in LOADING_ATTRIBUTES.get(tag, ()):
            raw = values.get(attribute, "")
            for url in _srcset_urls(raw) if attribute == "srcset" else [raw]:
                if url and _points_elsewhere(url):
                    self.found.append(f"<{tag} {attribute}={url!r}>")
        if tag == "link" and values.get("href"):
            rels = set(values.get("rel", "").lower().split())
            if rels & LOADING_LINK_RELS and _points_elsewhere(values["href"]):
                self.found.append(f"<link rel={values.get('rel')!r} href={values['href']!r}>")
        if "style" in values:
            self.found.extend(f"style attribute: {url!r}" for url in _css_references(values["style"]))
        if tag == "style":
            self._in_style = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "style":
            self._in_style = False

    def handle_data(self, data: str) -> None:
        if self._in_style:
            self.found.extend(f"<style>: {url!r}" for url in _css_references(data))


def _css_references(css: str) -> list[str]:
    urls = [match.group(2) for match in CSS_URL.finditer(css)]
    urls += [match.group(1) for match in CSS_IMPORT.finditer(css)]
    return [url for url in urls if _points_elsewhere(url)]


def external_references(text: str, suffix: str) -> list[str]:
    """Return the references in ``text`` (a file ending in ``suffix``) that load from another host."""
    suffix = suffix.lower()
    if suffix in {".html", ".htm", ".jinja", ".j2"}:
        parser = _AssetTags()
        parser.feed(text)
        parser.close()
        return parser.found
    if suffix == ".css":
        return _css_references(text)
    # Script, SVG, XML and JSON files: any absolute URL counts unless it is a namespace name.
    return [url for url in ANY_ABSOLUTE_URL.findall(text) if _points_elsewhere(url)]


# --- the guard itself -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "markup",
    [
        '<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/water.css@2/out/water.css">',
        '<link href="http://example.com/site.css" rel="stylesheet">',
        '<link rel="icon" href="//example.com/favicon.ico">',
        '<link rel="preconnect" href="https://fonts.gstatic.com">',
        '<script src="https://unpkg.com/htmx.org"></script>',
        '<script src="//cdn.example.com/x.js"></script>',
        '<img src="http://example.com/cover.jpg">',
        '<img srcset="/small.jpg 1x, https://example.com/large.jpg 2x">',
        '<iframe src="https://example.com/embed"></iframe>',
        '<video poster="https://example.com/p.jpg"></video>',
        '<div style="background: url(https://example.com/bg.png)"></div>',
        "<style>@import url('https://fonts.googleapis.com/css?family=Inter');</style>",
        '<style>body { background: url("//example.com/bg.png"); }</style>',
        '<LINK REL="STYLESHEET" HREF="HTTPS://EXAMPLE.COM/A.CSS">',
    ],
)
def test_a_template_that_loads_from_another_host_is_caught(markup):
    assert external_references(markup, ".html")


@pytest.mark.parametrize(
    "markup",
    [
        '<link rel="stylesheet" href="/static/vendor/pico/pico.min.css">',
        '<link rel="stylesheet" href="{{ url_for(\'static\', filename=\'vendor/pico/pico.min.css\') }}">',
        '<script src="{{ url_for(\'static\', filename=\'vendor/htmx/htmx.min.js\') }}" defer></script>',
        '<img src="data:image/svg+xml;utf8,<svg xmlns=\'http://www.w3.org/2000/svg\'></svg>">',
        # Following a link is navigation, not loading an asset.
        '<a href="https://github.com/crow50/libraryassembler">Source</a>',
        '<link rel="canonical" href="https://example.com/">',
        '<p>See https://example.com for details.</p>',
        "<style>body { background: url(/static/bg.png); }</style>",
    ],
)
def test_a_template_that_stays_on_this_host_passes(markup):
    assert external_references(markup, ".html") == []


@pytest.mark.parametrize(
    "css",
    [
        "@import 'https://fonts.googleapis.com/css?family=Inter';",
        '@import url("https://fonts.googleapis.com/css");',
        "body { background: url(http://example.com/bg.png); }",
        "@font-face { src: url('//example.com/f.woff2'); }",
    ],
)
def test_a_stylesheet_that_loads_from_another_host_is_caught(css):
    assert external_references(css, ".css")


def test_a_stylesheet_may_inline_an_svg_that_names_its_xml_namespace():
    css = "select { background: url(\"data:image/svg+xml;charset=utf-8,<svg xmlns='http://www.w3.org/2000/svg'/>\"); }"

    assert external_references(css, ".css") == []


@pytest.mark.parametrize(
    "script",
    [
        'fetch("https://api.example.com/track")',
        "import('//cdn.example.com/lib.js')",
        'const s = document.createElement("script"); s.src = "http://example.com/x.js";',
    ],
)
def test_a_script_that_names_another_host_is_caught(script):
    assert external_references(script, ".js")


def test_a_script_may_name_the_svg_namespace():
    assert external_references('document.createElementNS("http://www.w3.org/2000/svg","svg")', ".js") == []


# --- the package ------------------------------------------------------------------------------------------------


def _files(root: Path, suffixes: set[str]) -> list[Path]:
    return sorted(path for path in root.rglob("*") if path.is_file() and path.suffix.lower() in suffixes)


def test_the_guard_has_files_to_look_at():
    assert _files(TEMPLATES, TEMPLATE_SUFFIXES), "no templates found: the scan below would pass on nothing"
    assert _files(STATIC, STATIC_CODE_SUFFIXES), "no static files found: the scan below would pass on nothing"


def test_no_template_loads_anything_from_another_host():
    problems = {}
    for path in _files(TEMPLATES, TEMPLATE_SUFFIXES):
        found = external_references(path.read_text(encoding="utf-8"), path.suffix)
        if found:
            problems[str(path.relative_to(PACKAGE))] = found

    assert problems == {}


def test_no_static_file_loads_anything_from_another_host():
    problems = {}
    for path in _files(STATIC, STATIC_CODE_SUFFIXES):
        found = external_references(path.read_text(encoding="utf-8"), path.suffix)
        if found:
            problems[str(path.relative_to(PACKAGE))] = found

    assert problems == {}


# --- the vendored libraries are served, with their licences -----------------------------------------------------


def test_the_landing_page_takes_its_stylesheet_from_the_package(signed_in_client):
    html = signed_in_client.get("/").get_data(as_text=True)

    assert 'href="/static/vendor/pico/pico.min.css"' in html
    assert "jsdelivr" not in html


def test_the_stylesheet_the_landing_page_names_is_served_as_css(client):
    response = client.get("/static/vendor/pico/pico.min.css")

    assert response.status_code == 200
    assert response.mimetype == "text/css"
    assert "--pico-background-color" in response.get_data(as_text=True)


def test_htmx_is_served_from_the_package(client):
    response = client.get("/static/vendor/htmx/htmx.min.js")

    assert response.status_code == 200
    assert response.mimetype in {"text/javascript", "application/javascript"}
    assert b"htmx" in response.get_data()


@pytest.mark.parametrize("library, licence_phrase", [("htmx", "Zero-Clause BSD"), ("pico", "MIT License")])
def test_each_vendored_library_has_its_licence_beside_it(client, library, licence_phrase):
    response = client.get(f"/static/vendor/{library}/LICENSE")

    assert response.status_code == 200
    assert licence_phrase in response.get_data(as_text=True)


def test_every_vendored_folder_has_a_licence_file():
    folders = [path for path in (STATIC / "vendor").iterdir() if path.is_dir()]

    assert folders
    for folder in folders:
        has_licence = any(path.name.upper().startswith("LICENSE") for path in folder.iterdir())
        assert has_licence, f"{folder.name} has no licence"


def test_the_browsers_own_clear_button_in_a_search_box_is_hidden():
    from pathlib import Path

    css = (Path(__file__).resolve().parents[1] / "src" / "libraryassembler" / "static" / "app.css").read_text()
    assert 'input[type="search"]::-webkit-search-cancel-button' in css
