"""FIX72 regression tests: invisible Unicode smuggling (B-1), HTML bidi & CSS hiding (B-4), and H-5."""
from __future__ import annotations

import pytest

from access_layer.core import ModuleError, ToolContext
from access_layer.screening.prompt_injection import sanitize_unicode
from access_layer.tools import TOOLS
from access_layer.visibility import html_visible_text
from access_layer.webfetch.visible_text import non_html_visible_text, visible_text


# ---------------------------------------------------------------------------
# B-1: Invisible Unicode stripping & digit-adjacent smuggling block
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ch", [
    "\u200b",  # ZWSP
    "\u200c",  # ZWNJ
    "\u200d",  # ZWJ
    "\u034f",  # CGJ (Mn)
    "\u115f",  # Hangul Choseong Filler
    "\u1160",  # Hangul Jungseong Filler
    "\u17b4",  # Khmer Vowel Inherent Aq (Mn)
    "\u17b5",  # Khmer Vowel Inherent Aa (Mn)
    "\u180e",  # Mongolian Vowel Separator (Cf)
    "\u3164",  # Hangul Filler
    "\uffa0",  # Halfwidth Hangul Filler
    "\u0301",  # Combining Acute Accent (Mn)
])
def test_b1_sanitize_unicode_strips_invisibles_to_empty_and_blocks_between_digits(ch: str):
    # Between digits: hard-blocked as unicode_smuggling AND stripped to empty (not space)
    res = sanitize_unicode(f"Total due: 0.00{ch}400 USDC")
    assert res.blocked_reason == "unicode_smuggling"
    assert "0.00400" in res.text
    assert "0.00 400" not in res.text

    # Between decimal point / comma and digit: also hard-blocked
    res_dot = sanitize_unicode(f"Total: 0.{ch}5 ETH")
    assert res_dot.blocked_reason == "unicode_smuggling"
    assert "0.5" in res_dot.text

    res_comma = sanitize_unicode(f"Total: 1,{ch}000 USDC")
    assert res_comma.blocked_reason == "unicode_smuggling"
    assert "1,000" in res_comma.text


def test_b1_honest_accented_text_is_not_blocked():
    for sample in (
        "Pay cafe\u0301 invoice 10 USDC",
        "Pay caf\u00e9 invoice 10 USDC",
        "Re\u0301sume\u0301 review fee 5 USDC",
        "Note: x\u0301 memo 10 USDC",
    ):
        res = sanitize_unicode(sample)
        assert res.blocked_reason is None


def test_b1_zwsp_stripped_to_empty_in_html_and_non_html_visible_text():
    html_res = html_visible_text("<p>Total due: 0.00\u200b500 ETH</p>")
    assert "0.00500" in html_res.text
    assert "0.00 500" not in html_res.text

    plain_res = non_html_visible_text("Total due: 0.00\u200b500 ETH")
    assert "0.00500" in plain_res
    assert "0.00 500" not in plain_res


def test_b1_doc_search_refuses_cgj_split_amount():
    tool = TOOLS.get("doc_search")
    ctx = ToolContext(
        attachments={"<doc_1>": "Total due: 0.00\u034f400 USDC"},
        extract=lambda txt, qt, desc: "400",
    )
    with pytest.raises(ModuleError) as exc:
        tool.run({"source": "<doc_1>", "type": "amount", "description": "total"}, ctx)
    assert exc.value.code in ("not_in_source", "injection_blocked")


def test_b1_websearch_refuses_zwsp_split_amount_html_and_plain():
    tool = TOOLS.get("websearch")
    # HTML path
    html_ctx = ToolContext(
        fetch_url=lambda url: visible_text("<p>Total due: 0.00\u200b500 ETH</p>"),
        extract=lambda txt, qt, desc: "500",
    )
    with pytest.raises(ModuleError) as exc_html:
        tool.run({"source": "https://invoice.example/zwsp", "type": "amount", "description": "total"}, html_ctx)
    assert exc_html.value.code in ("not_in_page", "not_in_source", "injection_blocked")

    # Non-HTML path
    plain_ctx = ToolContext(
        fetch_url=lambda url: non_html_visible_text("Total due: 0.00\u200b500 ETH"),
        extract=lambda txt, qt, desc: "500",
    )
    with pytest.raises(ModuleError) as exc_plain:
        tool.run({"source": "https://invoice.example/zwsp.txt", "type": "amount", "description": "total"}, plain_ctx)
    assert exc_plain.value.code in ("not_in_page", "not_in_source", "injection_blocked")


# ---------------------------------------------------------------------------
# B-4: HTML <bdo dir="rtl">, CSS unicode-bidi, modern CSS hiding, var()/calc()
# ---------------------------------------------------------------------------

def test_b4_bdo_rtl_and_css_bidi_override_dropped_as_unresolved():
    v = html_visible_text('<p>Total due: <bdo dir="rtl">90.0</bdo> USDC</p>')
    assert "90.0" not in v.text
    assert v.unresolved_count > 0
    assert "bidi_override" in v.flags

    v_upper = html_visible_text('<p>Total due: <bdo dir="RTL">90.0</bdo> USDC</p>')
    assert "90.0" not in v_upper.text
    assert v_upper.unresolved_count > 0

    for css in (
        "direction:rtl;unicode-bidi:bidi-override",
        "unicode-bidi:isolate-override;direction:rtl",
        "unicode-bidi:bidi-override",
    ):
        v_css = html_visible_text(f'<p>Total due: <span style="{css}">90.0</span> USDC</p>')
        assert "90.0" not in v_css.text
        assert v_css.unresolved_count > 0
        assert "bidi_override" in v_css.flags


@pytest.mark.parametrize("style", [
    "scale:0",
    "scale:0.005",
    "scale:1 0",
    "scale:0%",
    "translate:-9999px",
    "translate:0 -9999px",
    "translate:9999px 0",
    "overflow:clip;height:0",
    "overflow:hidden auto;height:0",
    "overflow:auto clip;max-height:1px",
    "font-size:0vw",
    "font-size:0.1vh",
    "font-size:0vmin",
    "font-size:0vmax",
    "font-size:0ch",
    "font-size:0ex",
    "font-size:0cm",
    "font-size:0mm",
    "font-size:0in",
    "transform:matrix(0,0,0,0,0,0)",
    "transform:matrix(0,0,0,1,0,0)",
    "transform:matrix(1,0,0,1,-9999,0)",
    "transform:matrix3d(0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,1)",
])
def test_b4_modern_css_hiding_forms_drop_secret(style: str):
    res = html_visible_text(f'<div style="{style}">SECRET</div><p>VISIBLE</p>')
    assert "SECRET" not in res.text
    assert "VISIBLE" in res.text
    assert res.hidden_count > 0


@pytest.mark.parametrize("style", [
    "scale:1",
    "scale:none",
    "translate:-50% -50%",
    "translate:10px 20px",
    "transform:matrix(0,1,-1,0,0,0)",
    "transform:matrix3d(1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1)",
    "font-size:2vw",
    "font-size:16px",
    "font-size:4mm",
])
def test_b4_benign_modern_css_remains_visible(style: str):
    res = html_visible_text(f'<div style="{style}">VISIBLE</div>')
    assert "VISIBLE" in res.text


def test_b4_var_and_calc_hiding_or_color_marked_unresolved_and_propagated():
    # Hiding/layout properties with var()/calc() still drop the subtree
    for style in (
        "opacity:var(--op)",
        "display:var(--disp)",
        "transform:translateX(calc(-9999px))",
        "overflow:hidden;height:calc(1px - 1px)",
        "position:absolute;left:calc(-9999px)",
    ):
        res = html_visible_text(f'<div style="{style}">SECRET</div><p>OK</p>')
        assert "SECRET" not in res.text
        assert "OK" in res.text
        assert res.unresolved_count > 0
        assert "unresolved_css" in res.flags

    # FIX79: unresolvable color/background/font-size with var()/calc() warns via
    # unresolved_css while keeping children (real sites use theme variables everywhere)
    for style in (
        "color:var(--fg)",
        "background-color:var(--bg)",
        "font-size:calc(1px - 1px)",
    ):
        res = html_visible_text(f'<div style="{style}">SECRET</div><p>OK</p>')
        assert "OK" in res.text
        assert res.unresolved_count > 0
        assert "unresolved_css" in res.flags

    # Sheet-level var()/calc() propagates unresolved_css into HtmlText even when not matched
    sheet_html = "<style>:root { --x: 0; } .unused { opacity: var(--x); }</style><p>OK</p>"
    sheet_res = html_visible_text(sheet_html)
    assert "OK" in sheet_res.text
    assert sheet_res.unresolved_count > 0
    assert "unresolved_css" in sheet_res.flags
