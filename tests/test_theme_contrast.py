"""The theme is tokens, and both themes keep every text pair at 4.53:1 and every edge at 3:1 (#172).

The ratios are computed from the colour tokens in ``static/app.css``: the light set (the default) and the dark set that
follows the device's own setting. Add a pair to ``TEXT_PAIRS`` when a new text-on-background combination appears.
Run ``python tests/test_theme_contrast.py`` to print every ratio.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

CSS_PATH = Path(__file__).resolve().parents[1] / "src" / "libraryassembler" / "static" / "app.css"
CSS = CSS_PATH.read_text()
TEXT_MIN = 4.53  # a little above WCAG AA's 4.5, the number DOOM's check uses
EDGE_MIN = 3.0  # the edge of a field or a button, a focus ring (WCAG 1.4.11)

SURFACES = ("bg", "card", "card-2")
BADGES = ("ebook", "audiobook", "held", "wanted", "searching", "downloading", "attention", "idle")

# (text token, the surface tokens it is drawn on)
TEXT_PAIRS = (
    [(fg, bg) for fg in ("ink", "muted", "primary", "primary-hover", "secondary", "ok", "warn", "danger")
     for bg in SURFACES]
    + [("on-primary", "primary"), ("on-primary", "primary-hover")]
    + [(f"badge-{name}-ink", f"badge-{name}-bg") for name in BADGES]
)
# (mark token, the surfaces it sits on): a field's border, the focus ring, a dashed box
EDGE_PAIRS = [(mark, bg) for mark in ("line", "primary") for bg in SURFACES]


def _tokens(block: str) -> dict[str, str]:
    return dict(re.findall(r"--la-([a-z0-9-]+):\s*(#[0-9a-fA-F]{6})\s*;", block))


def _blocks() -> tuple[dict[str, str], dict[str, str]]:
    light = re.search(r':root:not\(\[data-theme="dark"\]\) \{(.*?)\n\}', CSS, re.S).group(1)
    dark = re.search(r"@media \(prefers-color-scheme: dark\) \{\s*:root:not\(\[data-theme\]\) \{(.*?)\n  \}", CSS,
                     re.S).group(1)
    return _tokens(light), _tokens(dark)


LIGHT, DARK = _blocks()
THEMES = {"light": LIGHT, "dark": DARK}


def luminance(colour: str) -> float:
    channels = [int(colour.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    channels = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast(fg: str, bg: str) -> float:
    high, low = sorted((luminance(fg), luminance(bg)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def ratios():
    for theme, tokens in THEMES.items():
        for fg, bg in TEXT_PAIRS:
            yield theme, "text", fg, bg, contrast(tokens[fg], tokens[bg]), TEXT_MIN
        for mark, bg in EDGE_PAIRS:
            yield theme, "edge", mark, bg, contrast(tokens[mark], tokens[bg]), EDGE_MIN


@pytest.mark.parametrize("theme", THEMES)
def test_every_text_pair_is_at_least_453_to_1(theme):
    failing = [f"{fg} on {bg}: {r:.2f}" for t, kind, fg, bg, r, floor in ratios()
               if t == theme and kind == "text" and r < floor]
    assert failing == [], f"{theme} theme, below {TEXT_MIN}:1\n" + "\n".join(failing)


@pytest.mark.parametrize("theme", THEMES)
def test_every_field_border_and_ring_is_at_least_3_to_1(theme):
    failing = [f"{fg} on {bg}: {r:.2f}" for t, kind, fg, bg, r, floor in ratios()
               if t == theme and kind == "edge" and r < floor]
    assert failing == [], f"{theme} theme, below {EDGE_MIN}:1\n" + "\n".join(failing)


def test_the_checker_can_fail_a_pair():
    assert contrast("#000000", "#ffffff") == pytest.approx(21.0)
    assert contrast("#777777", "#ffffff") < TEXT_MIN
    assert contrast("#cccccc", "#ffffff") < EDGE_MIN


def test_the_dark_theme_restates_every_colour_the_light_one_names():
    """A token left out of the dark block would carry its light value into the dark theme."""
    assert sorted(set(LIGHT) - set(DARK)) == []
    assert sorted(set(DARK) - set(LIGHT)) == []


def test_the_dark_theme_follows_the_device_setting():
    assert "@media (prefers-color-scheme: dark)" in CSS
    assert "color-scheme: light;" in CSS and "color-scheme: dark;" in CSS
    assert luminance(LIGHT["bg"]) > 0.8 and luminance(DARK["bg"]) < 0.05


def test_every_badge_has_a_rule_and_tokens():
    for name in BADGES:
        assert f"badge-{name}-bg" in LIGHT and f"badge-{name}-bg" in DARK
        assert re.search(rf"\.badge-{name}\b", CSS), name


def test_no_rule_names_a_colour_outside_the_two_token_blocks():
    body = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
    start = body.index(':root:not([data-theme="dark"]) {')
    end = body.index("\n  }\n}", body.index("@media (prefers-color-scheme: dark)")) + 6
    rest = body[:start] + body[end:]
    assert re.findall(r"#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(", rest) == []


if __name__ == "__main__":  # pragma: no cover
    for theme, kind, fg, bg, ratio, floor in ratios():
        verdict = "ok" if ratio >= floor else f"BELOW {floor}"
        print(f"{theme:5} {kind:4} {fg:22} on {bg:10} {ratio:5.2f}  {verdict}")
