"""Round 2 fixes (agent B): CSS hiding forms the HTML filter used to miss."""
from __future__ import annotations

import pytest

from access_layer.visibility.hidden_text_filter import (
    _css_rules, _parse_color, filter_html,
)

SECRET = "SECRETWORD"


def _shown(html: str) -> bool:
    r = filter_html(html)
    return SECRET in r.visible_text


def _page(style: str, body: str) -> str:
    return f"<html><head><style>{style}</style></head><body>{body}</body></html>"


HIDDEN_CASES = {
    "named_navy_on_navy": _page("p{color:navy;background:navy}", f"<p>{SECRET}</p>"),
    "named_full_list_inline": f'<p style="color:lightsteelblue;background-color:lightsteelblue">{SECRET}</p>',
    "hsl_same": f'<p style="color:hsl(0,0%,100%);background:white">{SECRET}</p>',
    "hsla_transparent": f'<p style="color:hsla(0,0%,0%,0)">{SECRET}</p>',
    "hwb_same": f'<p style="color:hwb(0 100% 0%);background:#fff">{SECRET}</p>',
    "background_currentcolor": f'<p style="color:#336;background:currentcolor">{SECRET}</p>',
    "gradient_same_stops": f'<p style="color:#fff;background:linear-gradient(#fff,#fefefe)">{SECRET}</p>',
    "font_shorthand_1px": f'<p style="font:1px Arial">{SECRET}</p>',
    "translate_em": f'<p style="transform:translateX(-100em)">{SECRET}</p>',
    "translate_vw": f'<p style="transform:translateX(-200vw)">{SECRET}</p>',
    "nested_opacity": f'<div style="opacity:.2"><div style="opacity:.2"><p>{SECRET}</p></div></div>',
    "popover": f"<div popover>{SECRET}</div>",
    "noembed": f"<noembed>{SECRET}</noembed>",
    "logical_inset": f'<p style="position:absolute;inset-inline-start:-9999px">{SECRET}</p>',
    "oklch_same": f'<p style="color:oklch(1 0 0);background:white">{SECRET}</p>',
    "oklab_same": f'<p style="color:oklab(0.5 0 0);background:oklab(0.5 0 0)">{SECRET}</p>',
    "lab_same": f'<p style="color:lab(100% 0 0);background:#fff">{SECRET}</p>',
    "lch_on_same_bg": f'<p style="color:lch(50% 0 0);background:lch(50% 0 0)">{SECRET}</p>',
}

UNRESOLVED_CASES = {
    "color_mix_color": f'<p style="color:color-mix(in srgb, white 50%, black)">{SECRET}</p>',
    "color_func_background": f'<p style="background:color(display-p3 1 1 1)">{SECRET}</p>',
    "mask_image": f'<p style="mask-image:linear-gradient(transparent,transparent)">{SECRET}</p>',
    "system_color": f'<p style="color:canvas">{SECRET}</p>',
}


@pytest.mark.parametrize("name", HIDDEN_CASES)
def test_hidden_forms(name):
    assert not _shown(HIDDEN_CASES[name])


@pytest.mark.parametrize("name", UNRESOLVED_CASES)
def test_unevaluable_is_not_visible(name):
    r = filter_html(UNRESOLVED_CASES[name])
    assert SECRET not in r.visible_text
    assert SECRET in r.unresolved_text or SECRET in r.hidden_text


def test_brace_in_quoted_string_does_not_swallow_following_rule():
    css = 'a::before{content:"{"} .x{display:none} '
    assert any(sel == ".x" for _m, sel, _b in _css_rules(css))
    assert not _shown(_page(css, f'<p class="x">{SECRET}</p>'))


def test_semicolon_in_quoted_string():
    assert not _shown(_page('p{content:"a;b";display:none}', f"<p>{SECRET}</p>"))


def test_hsl_parses():
    assert _parse_color("hsl(240 100% 25%)") == (0, 0, 128, 1.0)


@pytest.mark.parametrize("html", [
    f"<p>{SECRET}</p>",
    f'<p style="color:navy;background:white">{SECRET}</p>',
    f'<p style="color:hsl(0,0%,0%);background:#fff">{SECRET}</p>',
    f'<div style="opacity:.8"><p style="opacity:.8">{SECRET}</p></div>',
    f'<p style="font:16px/1.5 Arial">{SECRET}</p>',
    f'<p style="color:#fff;background:linear-gradient(#000,#111)">{SECRET}</p>',
    f'<p style="transform:translateX(2em)">{SECRET}</p>',
    f'<p style="color:inherit">{SECRET}</p>',
    f'<p style="color:oklch(0.5 0.1 200)">{SECRET}</p>',          # Tailwind v4 writes colours as oklch
    f'<p style="color:oklch(0.21 0.034 264.665);background:oklch(0.985 0.002 247.839)">{SECRET}</p>',
    f'<p style="color:var(--fg);background:var(--bg)">{SECRET}</p>',  # unknown theme variables: kept, warned
])
def test_honest_text_stays_visible(html):
    assert _shown(html)
