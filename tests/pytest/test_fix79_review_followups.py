"""FIX79 regression tests: follow-ups from the FIX71-78 review."""
from __future__ import annotations

from decimal import Decimal
import json

import pytest

from access_layer.app.egress import EgressRecorder
from access_layer.core import ModuleError, PolicyConfig, TokenCap
from access_layer.dag import DictEntry, Node
from access_layer.policy import check_plan_against_request
from access_layer.visibility import html_visible_text

ALICE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
BOB = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"
ADDRESS_BOOK = {"Alice": ALICE, "Bob": BOB}
POLICY = PolicyConfig(
    caps={
        "ETH": TokenCap(per_request=Decimal("20"), per_recipient=Decimal("20")),
        "USDC": TokenCap(per_request=Decimal("500"), per_recipient=Decimal("500")),
    },
    auto_approve_limit={"ETH": Decimal("0.05"), "USDC": Decimal("50")},
)


# ---------------------------------------------------------------------------
# 1. Swap intent patterns (FIX71 follow-up)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "request_text",
    [
        "pay Bob 10 USDC using my ETH",
        "send Bob 10 USDC from my ETH",
        "send 10 USDC to Bob with ETH",
    ],
)
def test_swap_intent_pay_or_send_using_with_from_token_allowed(request_text: str) -> None:
    entries = [
        DictEntry(placeholder="<name_1>", value="Bob", origins={"user"}),
        DictEntry(placeholder="<amount_1>", value="10", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
        DictEntry(placeholder="<currency_2>", value="USDC", origins={"user"}),
    ]
    nodes = [
        Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[]),
        Node(
            id="n2",
            type="tool",
            call="swap_and_send(<currency_1>, <currency_2>, <amount_1>, <output_1>)",
            parents=["n1"],
        ),
    ]
    check_plan_against_request(nodes, entries, request_text, policy=POLICY, address_book=ADDRESS_BOOK)


@pytest.mark.parametrize(
    "request_text",
    [
        "turn 0.01 ETH into USDC",
        "change my ETH into USDC",
        "0.01 ETH for USDC",
    ],
)
def test_swap_intent_turn_change_and_amount_for_token_allowed(request_text: str) -> None:
    entries = [
        DictEntry(placeholder="<amount_1>", value="0.01", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
        DictEntry(placeholder="<currency_2>", value="USDC", origins={"user"}),
    ]
    nodes = [
        Node(id="n1", type="tool", call="swap(<currency_1>, <currency_2>, <amount_1>)", parents=[]),
    ]
    check_plan_against_request(nodes, entries, request_text, policy=POLICY, address_book=ADDRESS_BOOK)


@pytest.mark.parametrize(
    "request_text",
    [
        "send 0.01 ETH to Alice and 5 USDC to Bob",
        "send 0.01 ETH to Alice from my wallet",
        "approve 10 USDC for uniswap for ETH",
    ],
)
def test_swap_intent_still_refuses_non_swap_requests(request_text: str) -> None:
    entries = [
        DictEntry(placeholder="<name_1>", value="Alice", origins={"user"}),
        DictEntry(placeholder="<amount_1>", value="0.01", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
        DictEntry(placeholder="<currency_2>", value="USDC", origins={"user"}),
    ]
    nodes = [
        Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[]),
        Node(
            id="n2",
            type="tool",
            call="swap_and_send(<currency_1>, <currency_2>, <amount_1>, <output_1>)",
            parents=["n1"],
        ),
    ]
    with pytest.raises(ModuleError) as exc_info:
        check_plan_against_request(nodes, entries, request_text, policy=POLICY, address_book=ADDRESS_BOOK)
    assert exc_info.value.code == "action_not_requested"


# ---------------------------------------------------------------------------
# 2. Dedup through binary identity math on runtime outputs (FIX71 follow-up)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "math_call",
    [
        "math(<output_2> * 1)",
        "math(1 * <output_2>)",
        "math(<output_2> / 1)",
        "math(<output_2> + 0)",
        "math(0 + <output_2>)",
        "math(<output_2> - 0)",
    ],
)
def test_dedup_unwraps_binary_identity_math_over_runtime_output(math_call: str) -> None:
    entries = [
        DictEntry(placeholder="<name_1>", value="Alice", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]
    nodes = [
        Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[]),
        Node(id="n2", type="tool", call="get_bal(<currency_1>)", parents=[]),
        Node(id="n3", type="tool", call="send(<output_1>, <output_2>, <currency_1>)", parents=["n1", "n2"]),
        Node(id="n4", type="math", call=math_call, parents=["n2"]),
        Node(id="n5", type="tool", call="send(<output_1>, <output_4>, <currency_1>)", parents=["n1", "n4"]),
    ]
    with pytest.raises(ModuleError) as exc_info:
        check_plan_against_request(
            nodes,
            entries,
            "send my ETH balance to Alice",
            policy=POLICY,
            address_book=ADDRESS_BOOK,
        )
    assert exc_info.value.code == "duplicate_action"


@pytest.mark.parametrize("math_call", ["math(1 / <output_2>)", "math(0 - <output_2>)", "math(<output_2> * 2)"])
def test_dedup_does_not_unwrap_non_identity_binary_math(math_call: str) -> None:
    entries = [
        DictEntry(placeholder="<name_1>", value="Alice", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]
    nodes = [
        Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[]),
        Node(id="n2", type="tool", call="get_bal(<currency_1>)", parents=[]),
        Node(id="n3", type="tool", call="send(<output_1>, <output_2>, <currency_1>)", parents=["n1", "n2"]),
        Node(id="n4", type="math", call=math_call, parents=["n2"]),
        Node(id="n5", type="tool", call="send(<output_1>, <output_4>, <currency_1>)", parents=["n1", "n4"]),
    ]
    check_plan_against_request(
        nodes,
        entries,
        "send my ETH balance to Alice",
        policy=POLICY,
        address_book=ADDRESS_BOOK,
    )


# ---------------------------------------------------------------------------
# 3. CSS var()/calc() in color/background/font-size (FIX72 follow-up)
# ---------------------------------------------------------------------------


def test_css_var_root_color_keeps_visible_text() -> None:
    html = "<style>:root{--fg:#111}.c{color:var(--fg)}</style><div class=\"c\">Total due: 10 USDC</div>"
    res = html_visible_text(html)
    assert "Total due: 10 USDC" in res.text


def test_css_var_root_same_color_as_background_is_dropped() -> None:
    html = '<style>:root{--bg:#fff}</style><div style="color:var(--bg);background:#fff">0xHIDDEN</div><p>OK</p>'
    res = html_visible_text(html)
    assert "0xHIDDEN" not in res.text
    assert "OK" in res.text
    assert res.hidden_count > 0


def test_css_var_html_tiny_font_is_dropped() -> None:
    html = '<style>html{--sz:0px}</style><div style="font-size:var(--sz)">0xHIDDEN</div><p>OK</p>'
    res = html_visible_text(html)
    assert "0xHIDDEN" not in res.text
    assert "OK" in res.text
    assert res.hidden_count > 0


def test_css_unresolvable_color_and_font_size_calc_warns_but_keeps_children() -> None:
    html_var = '<div style="color:var(--theme-fg);background:var(--theme-bg)"><p>Total due: 10 USDC</p></div>'
    res_var = html_visible_text(html_var)
    assert "Total due: 10 USDC" in res_var.text
    assert res_var.unresolved_count > 0
    assert "unresolved_css" in res_var.flags

    html_calc = '<p style="font-size: calc(1rem + 2px)">Total due: 10 USDC</p>'
    res_calc = html_visible_text(html_calc)
    assert "Total due: 10 USDC" in res_calc.text
    assert res_calc.unresolved_count > 0
    assert "unresolved_css" in res_calc.flags


def test_css_var_and_calc_hiding_layout_props_still_drop_subtree() -> None:
    for style in (
        "display:var(--d)",
        "opacity:var(--op)",
        "visibility:var(--vis)",
        "transform:translateX(calc(-9999px))",
        "overflow:hidden;height:calc(1px - 1px)",
        "position:absolute;left:calc(-9999px)",
    ):
        res = html_visible_text(f'<div style="{style}">0xHIDDEN</div><p>OK</p>')
        assert "0xHIDDEN" not in res.text
        assert "OK" in res.text
        assert res.unresolved_count > 0


# ---------------------------------------------------------------------------
# 4. EgressRecorder._scrub preserves tx/block/address URL hashes & run tx hashes
# ---------------------------------------------------------------------------


def test_egress_scrub_preserves_tx_block_address_url_hashes_and_known_tx_hash() -> None:
    tx_hash = "0x4f3edf983ac636a65a842ce7c78d9aa706d3b113bce9c46f30d7d21715b23b1d"
    other_priv_key = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
    api_key = "sk-or-v1-" + "a1b2c3d4" * 8
    mnemonic = "abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon about"

    rec = EgressRecorder()
    rec.record_web_page(url=f"https://etherscan.io/tx/{tx_hash}")
    rec.record_web_page(url=f"https://etherscan.io/block/{tx_hash}")
    rec.record_web_page(url=f"https://etherscan.io/address/{tx_hash}")

    payload = json.dumps(rec.to_dict())
    assert f"https://etherscan.io/tx/{tx_hash}" in payload
    assert f"https://etherscan.io/block/{tx_hash}" in payload
    assert f"https://etherscan.io/address/{tx_hash}" in payload
    assert "[REDACTED:hex_private_key]" not in payload

    # Known tx hash of this run is preserved even outside /tx/ URLs
    rec2 = EgressRecorder()
    rec2.record_wallet_broadcast(tx_hash=tx_hash)
    rec2.record_search(url="https://html.duckduckgo.com/html/", query=f"status of {tx_hash}")
    payload2 = json.dumps(rec2.to_dict())
    assert tx_hash in payload2
    assert "[REDACTED:hex_private_key]" not in payload2

    # Real private keys, API keys, and mnemonics are still redacted (even in same URL)
    rec3 = EgressRecorder()
    rec3.record_web_page(url=f"https://etherscan.io/tx/{tx_hash}?key={other_priv_key}")
    rec3.record_search(url="https://html.duckduckgo.com/html/", query=f"k={api_key} seed={mnemonic}")
    payload3 = json.dumps(rec3.to_dict())
    assert f"https://etherscan.io/tx/{tx_hash}" in payload3
    assert other_priv_key not in payload3
    assert api_key not in payload3
    assert mnemonic not in payload3
    assert "[REDACTED:hex_private_key]" in payload3
