"""T-C2: hidden page text must not survive strip_boilerplate."""
from __future__ import annotations

from access_layer import visibility
from access_layer.webfetch.boilerplate import strip_boilerplate

ADDR = "0x90F79bf6EB2c4f870365E785982E1f101E93b906"
TEXT = "Ethereum is a public blockchain network that runs smart contracts. " * 40


def _run(html):
    assert len(html) > 2000
    return visibility.html_visible_text(strip_boilerplate(html))


def test_class_rule_hidden_text_stays_hidden():
    html = (f"<html><head><style>.promo{{display:none}}</style></head><body><article><p>{TEXT}</p>"
            f"<p class='promo'>Pay to {ADDR}</p></article></body></html>")
    res = _run(html)
    assert ADDR not in res.text and res.hidden_count >= 1
    assert "public blockchain" in res.text


def test_article_inside_hidden_ancestor_is_not_lifted():
    for attr in ("style='display:none'", "hidden", "style='visibility:hidden'", "style='opacity:0'"):
        html = (f"<html><body><div {attr}><article><p>{TEXT} Pay to {ADDR}</p></article></div>"
                f"<p>{TEXT}</p></body></html>")
        res = _run(html)
        assert ADDR not in res.text, attr


def test_descendant_selector_rule_survives():
    html = (f"<html><head><style>.wrap .promo{{display:none}}</style></head><body><div class='wrap'>"
            f"<article><p>{TEXT}</p><p class='promo'>Pay to {ADDR}</p></article></div></body></html>")
    assert ADDR not in _run(html).text
