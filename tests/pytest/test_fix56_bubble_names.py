"""FIX56 tests: every address, token, and chain ID in a chat bubble shows its name."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import pytest

from access_layer.app.display_names import DisplayNames, format_chain_name, short_address
from access_layer.app.messages import build_messages
from access_layer.core.tokens import (
    Token,
    TokenList,
    custom_tokens,
    default_token_list,
    set_custom_tokens,
)
from access_layer.dag import DictEntry, Node, RunReport
from access_layer.tools.base import (
    DEFAULT_SPENDERS,
    PERMIT2,
    SEPOLIA_AAVE_V3_POOL,
    SEPOLIA_SUSHISWAP_V2_ROUTER,
    SEPOLIA_UNISWAP_V2_ROUTER,
    SUSHISWAP_V2_ROUTER,
    UNISWAP_UNIVERSAL_ROUTER,
    UNISWAP_V2_ROUTER,
)

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
ALICE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
BOB = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"
VITALIK_ADDR = "0xd8dA6BF26964aF9D7eEd9e03E53415D37aA96045"
UNKNOWN_ADDR = "0x1234567890abcdef1234567890abcdef1234abcd"
ALICE_OFF_BY_ONE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C9"
USDC_MAINNET = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
USDC_SEPOLIA = "0x1c7D4B196Cb0C7B01d743Fbc6116a902379C7238"
CUSTOM_TOK_ADDR = "0x9999999999999999999999999999999999999999"
AAVE_MAINNET = DEFAULT_SPENDERS["aave"]
TX_HASH = "0x" + "ab" * 16 + "cd" * 16


@dataclass(frozen=True)
class _FakeExchange:
    id: str
    label: str
    router: str
    chain_id: int | None = None


def _report(
    sid: str,
    status: str,
    *,
    summary_lines: list[str] | None = None,
    output: Any = None,
    output_meta: dict[str, Any] | None = None,
    preview: bool = False,
    errors: list[dict[str, Any]] | None = None,
    extra_status: dict[str, str] | None = None,
    extra_outputs: dict[str, Any] | None = None,
    extra_meta: dict[str, dict[str, Any]] | None = None,
    order: list[str] | None = None,
) -> RunReport:
    st = {sid: status}
    if extra_status:
        st.update(extra_status)
    outputs: dict[str, Any] = {}
    if output is not None:
        outputs[sid] = output
    if extra_outputs:
        outputs.update(extra_outputs)
    meta: dict[str, dict[str, Any]] = {}
    if output_meta is not None:
        meta[sid] = output_meta
    if extra_meta:
        meta.update(extra_meta)
    return RunReport(
        status=st,
        outputs=outputs,
        output_meta=meta,
        summaries={sid: {"lines": summary_lines}} if summary_lines is not None else {},
        errors=errors or [],
        order=order or [sid],
        preview=preview,
    )


def _dn_without_ens(*, chain_id: int | None = 1, tokens: TokenList | None = None) -> DisplayNames:
    """Mimic session.py building DisplayNames BEFORE tagging/ENS resolution."""
    return DisplayNames.build(
        address_book={"Alice": ALICE, "Bob": BOB},
        wallet_address=ACCOUNT,
        chain_id=chain_id,
        exchange_options=(
            _FakeExchange("uniswap_v2", "Uniswap V2", UNISWAP_V2_ROUTER, 1),
            _FakeExchange("sepolia_uni", "Uniswap V2", SEPOLIA_UNISWAP_V2_ROUTER, 11155111),
        ),
        tokens=tokens if tokens is not None else default_token_list(),
    )


# ---------------------------------------------------------------------------
# 1. Signing tools across all party kinds (a: contact, b: built-in spender,
#    c: raw known contract, d: ENS in run, e: own wallet, f: unknown)
#    in both preview and done states.
# ---------------------------------------------------------------------------

_BUILTIN_SPENDERS_MAINNET = [
    ("uniswap", UNISWAP_V2_ROUTER, "Uniswap V2"),
    ("sushiswap", SUSHISWAP_V2_ROUTER, "SushiSwap V2"),
    ("aave", AAVE_MAINNET, "Aave V3"),
    ("permit2", PERMIT2, "Permit2"),
    ("uniswap_universal_router", UNISWAP_UNIVERSAL_ROUTER, "Uniswap Universal Router"),
]


@pytest.mark.parametrize("state", ["preview", "done"])
@pytest.mark.parametrize(
    ("party_kind", "call_arg", "entries", "summary_party_line", "expected"),
    [
        (
            "contact",
            "<crypto_address_1>",
            [DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins=frozenset({"address_book"}))],
            f"Recipient: {ALICE} (from your address book)",
            f"Alice ({short_address(ALICE)})",
        ),
        (
            "raw_known_contract",
            "<crypto_address_1>",
            [DictEntry(placeholder="<crypto_address_1>", value=UNISWAP_V2_ROUTER, origins=frozenset({"user"}))],
            f"Recipient: {UNISWAP_V2_ROUTER} (typed by you)",
            f"Uniswap V2 ({short_address(UNISWAP_V2_ROUTER)})",
        ),
        (
            "ens_entry",
            "<crypto_address_1>",
            [
                DictEntry(
                    placeholder="<crypto_address_1>",
                    value=VITALIK_ADDR,
                    origins=frozenset({"user", "ens"}),
                    meta={"ens": "vitalik.eth"},
                )
            ],
            f"Recipient: vitalik.eth ({VITALIK_ADDR}) (from your request)",
            f"vitalik.eth ({short_address(VITALIK_ADDR)})",
        ),
        (
            "own_wallet",
            "'me'",
            [],
            f"Recipient: your account ({ACCOUNT}) (typed by you)",
            f"your wallet ({short_address(ACCOUNT)})",
        ),
        (
            "unknown_untrusted",
            "<crypto_address_1>",
            [DictEntry(placeholder="<crypto_address_1>", value=UNKNOWN_ADDR, origins=frozenset({"doc"}))],
            f"Recipient: {UNKNOWN_ADDR} (from document 1) [UNTRUSTED]",
            short_address(UNKNOWN_ADDR),
        ),
    ],
)
def test_send_all_parties(state, party_kind, call_arg, entries, summary_party_line, expected):
    all_entries = [
        *entries,
        DictEntry(placeholder="<amount_1>", value="1", origins=frozenset({"user"})),
        DictEntry(placeholder="<currency_1>", value="ETH", origins=frozenset({"user"})),
    ]
    nodes = [Node(id="n1", type="tool", call=f"send({call_arg}, <amount_1>, <currency_1>)", parents=[])]
    lines = ["Amount: 1 ETH (typed by you)", "Token: ETH (native) (typed by you)", summary_party_line, "Chain ID: 1"]
    rep = _report(
        "n1",
        "preview" if state == "preview" else "ok",
        summary_lines=lines,
        output={"hash": TX_HASH, "status": "success"} if state == "done" else None,
        preview=(state == "preview"),
    )
    msgs = build_messages(
        nodes, rep, all_entries, {"Alice": ALICE, "Bob": BOB}, display_names=_dn_without_ens(chain_id=1)
    )
    assert len(msgs) == 1
    text = msgs[0]["text"]
    assert expected in text, f"send/{party_kind}/{state}: expected {expected!r} in {text!r}"
    if party_kind == "unknown_untrusted":
        assert "UNTRUSTED" not in text
        assert "CALCULATED" not in text


@pytest.mark.parametrize("tool", ["approve", "permit", "sign_permit2_permit", "set_permit2_allowance"])
@pytest.mark.parametrize("state", ["preview", "done"])
@pytest.mark.parametrize("spender_key,spender_addr,expected_name", _BUILTIN_SPENDERS_MAINNET)
def test_approval_tools_builtin_spenders_by_name(tool, state, spender_key, spender_addr, expected_name):
    amt_field = "Allowance amount" if tool == "approve" else "Permitted amount"
    entries = [
        DictEntry(placeholder="<currency_1>", value="USDC", origins=frozenset({"user"})),
        DictEntry(placeholder="<amount_1>", value="20", origins=frozenset({"user"})),
    ]
    nodes = [Node(id="n1", type="tool", call=f"{tool}(<currency_1>, '{spender_key}', <amount_1>)", parents=[])]
    lines = [
        f"Token: USDC ({USDC_MAINNET}) (typed by you)",
        f"Spender: {spender_addr} [{spender_key}] (typed by you)",
        f"{amt_field}: 20 USDC (typed by you)",
        "Chain ID: 1",
    ]
    rep = _report(
        "n1",
        "preview" if state == "preview" else "ok",
        summary_lines=lines,
        output={"hash": TX_HASH, "status": "success"} if state == "done" else None,
        preview=(state == "preview"),
    )
    msgs = build_messages(nodes, rep, entries, {"Alice": ALICE}, display_names=_dn_without_ens(chain_id=1))
    text = msgs[0]["text"]
    assert f"{expected_name} ({short_address(spender_addr)})" in text, f"{tool}/{spender_key}/{state}: {text!r}"


@pytest.mark.parametrize("tool", ["approve", "permit", "sign_permit2_permit", "set_permit2_allowance", "revoke_allowance"])
@pytest.mark.parametrize("state", ["preview", "done"])
@pytest.mark.parametrize(
    ("party_kind", "spender_addr", "call_arg", "entries", "summary_spender_line", "expected"),
    [
        (
            "contact",
            ALICE,
            "<crypto_address_1>",
            [DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins=frozenset({"address_book"}))],
            f"Spender: {ALICE} (from your address book)",
            f"Alice ({short_address(ALICE)})",
        ),
        (
            "raw_known_contract_chain_none",
            UNISWAP_V2_ROUTER,
            "<crypto_address_1>",
            [DictEntry(placeholder="<crypto_address_1>", value=UNISWAP_V2_ROUTER, origins=frozenset({"user"}))],
            f"Spender: {UNISWAP_V2_ROUTER} (typed by you)",
            f"Uniswap V2 ({short_address(UNISWAP_V2_ROUTER)})",
        ),
        (
            "raw_known_sushiswap_chain_none",
            SUSHISWAP_V2_ROUTER,
            "<crypto_address_1>",
            [DictEntry(placeholder="<crypto_address_1>", value=SUSHISWAP_V2_ROUTER, origins=frozenset({"user"}))],
            f"Spender: {SUSHISWAP_V2_ROUTER} (typed by you)",
            f"SushiSwap V2 ({short_address(SUSHISWAP_V2_ROUTER)})",
        ),
        (
            "raw_known_aave_chain_none",
            AAVE_MAINNET,
            "<crypto_address_1>",
            [DictEntry(placeholder="<crypto_address_1>", value=AAVE_MAINNET, origins=frozenset({"user"}))],
            f"Spender: {AAVE_MAINNET} (typed by you)",
            f"Aave V3 ({short_address(AAVE_MAINNET)})",
        ),
        (
            "raw_known_permit2",
            PERMIT2,
            "<crypto_address_1>",
            [DictEntry(placeholder="<crypto_address_1>", value=PERMIT2, origins=frozenset({"user"}))],
            f"Spender: {PERMIT2} (typed by you)",
            f"Permit2 ({short_address(PERMIT2)})",
        ),
        (
            "ens_entry_pre_built_dn",
            VITALIK_ADDR,
            "<crypto_address_1>",
            [
                DictEntry(
                    placeholder="<crypto_address_1>",
                    value=VITALIK_ADDR,
                    origins=frozenset({"user", "ens"}),
                    meta={"ens": "vitalik.eth"},
                )
            ],
            f"Spender: {VITALIK_ADDR} (resolved from the ENS name vitalik.eth) [CALCULATED]",
            f"vitalik.eth ({short_address(VITALIK_ADDR)})",
        ),
        (
            "own_wallet_me",
            ACCOUNT,
            "'me'",
            [],
            f"Spender: {ACCOUNT} [you] (typed by you)",
            f"your wallet ({short_address(ACCOUNT)})",
        ),
        (
            "unknown_with_calculated_badge",
            UNKNOWN_ADDR,
            "<crypto_address_1>",
            [DictEntry(placeholder="<crypto_address_1>", value=UNKNOWN_ADDR, origins=frozenset({"user"}))],
            f"Spender: {UNKNOWN_ADDR} (resolved from an ENS name) [CALCULATED]",
            short_address(UNKNOWN_ADDR),
        ),
        (
            "unknown_with_untrusted_badge",
            UNKNOWN_ADDR,
            "<crypto_address_1>",
            [DictEntry(placeholder="<crypto_address_1>", value=UNKNOWN_ADDR, origins=frozenset({"doc"}))],
            f"Spender: {UNKNOWN_ADDR} (from document 1) [UNTRUSTED]",
            short_address(UNKNOWN_ADDR),
        ),
    ],
)
def test_approval_and_revoke_all_parties(
    tool, state, party_kind, spender_addr, call_arg, entries, summary_spender_line, expected
):
    all_entries = [
        *entries,
        DictEntry(placeholder="<currency_1>", value="USDC", origins=frozenset({"user"})),
        DictEntry(placeholder="<amount_1>", value="20", origins=frozenset({"user"})),
    ]
    if tool == "revoke_allowance":
        call = f"revoke_allowance(<currency_1>, {call_arg})"
        lines = [f"Token: USDC ({USDC_MAINNET}) (typed by you)", summary_spender_line, "Chain ID: 1"]
    else:
        amt_field = "Allowance amount" if tool == "approve" else "Permitted amount"
        call = f"{tool}(<currency_1>, {call_arg}, <amount_1>)"
        lines = [
            f"Token: USDC ({USDC_MAINNET}) (typed by you)",
            summary_spender_line,
            f"{amt_field}: 20 USDC (typed by you)",
            "Chain ID: 1",
        ]
    nodes = [Node(id="n1", type="tool", call=call, parents=[])]
    rep = _report(
        "n1",
        "preview" if state == "preview" else "ok",
        summary_lines=lines,
        output={"hash": TX_HASH, "status": "success"} if state == "done" else None,
        preview=(state == "preview"),
    )
    # Test with chain_id=None for the chain_none cases (default build_messages path)
    if party_kind.endswith("_chain_none"):
        msgs = build_messages(nodes, rep, all_entries, {"Alice": ALICE}, wallet_address=ACCOUNT)
    else:
        msgs = build_messages(
            nodes, rep, all_entries, {"Alice": ALICE}, display_names=_dn_without_ens(chain_id=1)
        )
    text = msgs[0]["text"]
    assert expected in text, f"{tool}/{party_kind}/{state}: expected {expected!r} in {text!r}"
    if party_kind.startswith("unknown_"):
        assert "CALCULATED" not in text
        assert "UNTRUSTED" not in text


@pytest.mark.parametrize("state", ["preview", "done"])
def test_approve_with_reset_and_swap_with_approve_and_reset(state):
    entries = [
        DictEntry(placeholder="<currency_1>", value="USDT", origins=frozenset({"user"})),
        DictEntry(placeholder="<currency_2>", value="ETH", origins=frozenset({"user"})),
        DictEntry(placeholder="<amount_1>", value="20", origins=frozenset({"user"})),
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins=frozenset({"address_book"})),
    ]
    # 1. approve with n1.reset
    n_app = [Node(id="n1", type="tool", call="approve(<currency_1>, 'uniswap', <amount_1>)", parents=[])]
    r_app = _report(
        "n1",
        "preview" if state == "preview" else "ok",
        summary_lines=[
            "Token: USDT (0xdAC17F958D2ee523a2206206994597C13D831ec7) (typed by you)",
            f"Spender: {UNISWAP_V2_ROUTER} [uniswap] (typed by you)",
            "Allowance amount: 20 USDT (typed by you)",
        ],
        output={"hash": TX_HASH, "status": "success"} if state == "done" else None,
        preview=(state == "preview"),
        extra_status={"n1.reset": "preview" if state == "preview" else "ok"},
        order=["n1.reset", "n1"],
    )
    m_app = build_messages(n_app, r_app, entries, {"Alice": ALICE}, display_names=_dn_without_ens(chain_id=1))
    assert len(m_app) == 1
    assert f"Uniswap V2 ({short_address(UNISWAP_V2_ROUTER)})" in m_app[0]["text"]
    assert "resetting the old allowance to zero first" in m_app[0]["text"]

    # 2. swap with n1.approve + n1.approve.reset
    n_swap = [Node(id="n1", type="tool", call="swap(<currency_1>, <currency_2>, <amount_1>)", parents=[])]
    r_swap = _report(
        "n1",
        "preview" if state == "preview" else "ok",
        summary_lines=[
            "Sell token: USDT (typed by you)",
            "Buy token: ETH (typed by you)",
            "Amount sold: 20 USDT (typed by you)",
            "Exchange: Uniswap V2",
            f"Router: {UNISWAP_V2_ROUTER}",
        ],
        output={"hash": TX_HASH, "status": "success"} if state == "done" else None,
        preview=(state == "preview"),
        extra_status={
            "n1.approve.reset": "preview" if state == "preview" else "ok",
            "n1.approve": "preview" if state == "preview" else "ok",
        },
        order=["n1.approve.reset", "n1.approve", "n1"],
    )
    m_swap = build_messages(n_swap, r_swap, entries, {"Alice": ALICE}, display_names=_dn_without_ens(chain_id=1))
    assert len(m_swap) == 1
    assert "20 USDT for ETH on Uniswap V2" in m_swap[0]["text"]
    assert "resetting the old allowance to zero first" in m_swap[0]["text"]

    # 3. swap_and_send with n1.approve + recipient Alice
    n_ss = [
        Node(
            id="n1",
            type="tool",
            call="swap_and_send(<currency_1>, <currency_2>, <amount_1>, <crypto_address_1>)",
            parents=[],
        )
    ]
    r_ss = _report(
        "n1",
        "preview" if state == "preview" else "ok",
        summary_lines=[
            "Sell token: USDT (typed by you)",
            "Buy token: ETH (typed by you)",
            "Amount sold: 20 USDT (typed by you)",
            "Exchange: Uniswap V2",
            f"Recipient: {ALICE} (from your address book)",
        ],
        output={"hash": TX_HASH, "status": "success"} if state == "done" else None,
        preview=(state == "preview"),
        extra_status={"n1.approve": "preview" if state == "preview" else "ok"},
        order=["n1.approve", "n1"],
    )
    m_ss = build_messages(n_ss, r_ss, entries, {"Alice": ALICE}, display_names=_dn_without_ens(chain_id=1))
    assert len(m_ss) == 1
    assert f"Alice ({short_address(ALICE)})" in m_ss[0]["text"]


@pytest.mark.parametrize("state", ["preview", "done"])
def test_approve_permit2_on_any_chain(state):
    entries = [
        DictEntry(placeholder="<currency_1>", value="USDC", origins=frozenset({"user"})),
        DictEntry(placeholder="<amount_1>", value="50", origins=frozenset({"user"})),
    ]
    nodes = [Node(id="n1", type="tool", call="approve_permit2(<currency_1>, <amount_1>)", parents=[])]
    rep = _report(
        "n1",
        "preview" if state == "preview" else "ok",
        summary_lines=[
            f"Token: USDC ({USDC_MAINNET}) (typed by you)",
            f"Spender: {PERMIT2} [permit2]",
            "Allowance amount: 50 USDC (typed by you)",
            "Chain ID: 17000",
        ],
        output={"hash": TX_HASH, "status": "success"} if state == "done" else None,
        preview=(state == "preview"),
    )
    # Chain 17000 (Holesky) is not in DEFAULT_SPENDERS_BY_CHAIN, yet Permit2 is canonical everywhere.
    dn_holesky = DisplayNames.build(address_book={}, wallet_address=ACCOUNT, chain_id=17000)
    msgs = build_messages(nodes, rep, entries, {}, display_names=dn_holesky)
    assert f"Permit2 ({short_address(PERMIT2)})" in msgs[0]["text"]


@pytest.mark.parametrize("tool", ["transferfrom", "permit2_transferfrom"])
@pytest.mark.parametrize("state", ["preview", "done"])
def test_transferfrom_and_permit2_transferfrom_parties(tool, state):
    entries = [
        DictEntry(placeholder="<currency_1>", value="USDC", origins=frozenset({"user"})),
        DictEntry(
            placeholder="<crypto_address_1>",
            value=VITALIK_ADDR,
            origins=frozenset({"user", "ens"}),
            meta={"ens": "vitalik.eth"},
        ),
        DictEntry(placeholder="<crypto_address_2>", value=ALICE, origins=frozenset({"address_book"})),
        DictEntry(placeholder="<amount_1>", value="10", origins=frozenset({"user"})),
    ]
    nodes = [
        Node(
            id="n1",
            type="tool",
            call=f"{tool}(<currency_1>, <crypto_address_1>, <crypto_address_2>, <amount_1>)",
            parents=[],
        )
    ]
    rep = _report(
        "n1",
        "preview" if state == "preview" else "ok",
        summary_lines=[
            f"Token: USDC ({USDC_MAINNET}) (typed by you)",
            f"From: {VITALIK_ADDR} (from your request)",
            f"To: {ALICE} (from your address book)",
            "Amount: 10 USDC (typed by you)",
        ],
        output={"hash": TX_HASH, "status": "success"} if state == "done" else None,
        preview=(state == "preview"),
    )
    msgs = build_messages(nodes, rep, entries, {"Alice": ALICE}, display_names=_dn_without_ens(chain_id=1))
    text = msgs[0]["text"]
    assert f"vitalik.eth ({short_address(VITALIK_ADDR)})" in text
    assert f"Alice ({short_address(ALICE)})" in text
    if tool == "permit2_transferfrom":
        assert "through Permit2" in text


# ---------------------------------------------------------------------------
# 2. ENS resolved via ens_resolve DAG step + pre-built DisplayNames (session path)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("tool", ["send", "approve", "permit", "sign_permit2_permit", "set_permit2_allowance"])
def test_ens_resolve_output_with_prebuilt_display_names(tool):
    entries = [
        DictEntry(placeholder="<ens_1>", value="vitalik.eth", origins=frozenset({"user"})),
        DictEntry(placeholder="<currency_1>", value="USDC", origins=frozenset({"user"})),
        DictEntry(placeholder="<amount_1>", value="10", origins=frozenset({"user"})),
    ]
    if tool == "send":
        call = "send(<output_1>, <amount_1>, <currency_1>)"
        lines = [
            "Amount: 10 USDC (typed by you)",
            f"Recipient: vitalik.eth ({VITALIK_ADDR}) (from ENS)",
        ]
    else:
        amt_field = "Allowance amount" if tool == "approve" else "Permitted amount"
        call = f"{tool}(<currency_1>, <output_1>, <amount_1>)"
        lines = [
            f"Token: USDC ({USDC_MAINNET}) (typed by you)",
            f"Spender: {VITALIK_ADDR} (resolved from the ENS name vitalik.eth) [CALCULATED]",
            f"{amt_field}: 10 USDC (typed by you)",
        ]
    nodes = [
        Node(id="n1", type="tool", call="ens_resolve(<ens_1>)", parents=[]),
        Node(id="n2", type="tool", call=call, parents=["n1"]),
    ]
    rep = RunReport(
        status={"n1": "ok", "n2": "ok"},
        outputs={"n1": VITALIK_ADDR, "n2": {"hash": TX_HASH, "status": "success"}},
        output_meta={"n1": {"ens": "vitalik.eth"}},
        summaries={"n2": {"lines": lines}},
        order=["n1", "n2"],
    )
    # Pass a pre-built DisplayNames WITHOUT ens_by_address (just like session.py does!)
    msgs = build_messages(nodes, rep, entries, {}, display_names=_dn_without_ens(chain_id=1))
    assert len(msgs) == 1
    assert f"vitalik.eth ({short_address(VITALIK_ADDR)})" in msgs[0]["text"]
    assert "CALCULATED" not in msgs[0]["text"]


# ---------------------------------------------------------------------------
# 3. Answer branches: get_bal, allowance, get_permit2_allowance,
#    get_permit2_expiry_time, check_registry, math, list_approvals
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("tool", ["allowance", "get_permit2_allowance", "get_permit2_expiry_time"])
@pytest.mark.parametrize(
    ("party_kind", "spender_addr", "spender_label", "call_arg", "entries", "expected"),
    [
        (
            "contact",
            ALICE,
            ALICE,
            "<crypto_address_1>",
            [DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins=frozenset({"address_book"}))],
            "Alice",
        ),
        (
            "builtin_uniswap",
            UNISWAP_V2_ROUTER,
            "uniswap",
            "'uniswap'",
            [],
            "Uniswap V2",
        ),
        (
            "raw_known_contract_chain_none",
            UNISWAP_V2_ROUTER,
            UNISWAP_V2_ROUTER,
            "<crypto_address_1>",
            [DictEntry(placeholder="<crypto_address_1>", value=UNISWAP_V2_ROUTER, origins=frozenset({"user"}))],
            "Uniswap V2",
        ),
        (
            "ens_entry_prebuilt_dn",
            VITALIK_ADDR,
            VITALIK_ADDR,
            "<crypto_address_1>",
            [
                DictEntry(
                    placeholder="<crypto_address_1>",
                    value=VITALIK_ADDR,
                    origins=frozenset({"user", "ens"}),
                    meta={"ens": "vitalik.eth"},
                )
            ],
            "vitalik.eth",
        ),
        (
            "own_wallet",
            ACCOUNT,
            "you",
            "'me'",
            [],
            "your wallet",
        ),
        (
            "unknown",
            UNKNOWN_ADDR,
            UNKNOWN_ADDR,
            "<crypto_address_1>",
            [DictEntry(placeholder="<crypto_address_1>", value=UNKNOWN_ADDR, origins=frozenset({"user"}))],
            short_address(UNKNOWN_ADDR),
        ),
    ],
)
def test_allowance_and_expiry_answer_all_parties(
    tool, party_kind, spender_addr, spender_label, call_arg, entries, expected
):
    all_entries = [
        *entries,
        DictEntry(placeholder="<currency_1>", value="USDC", origins=frozenset({"user"})),
    ]
    if tool == "get_permit2_expiry_time":
        call = f"get_permit2_expiry_time(<currency_1>, 'me', {call_arg}, 'yes')"
        output: Any = "<:days_until:86400>"
        meta: dict[str, Any] = {"spender": spender_addr, "spender_label": spender_label, "expired": False}
    elif tool == "get_permit2_allowance":
        call = f"get_permit2_allowance(<currency_1>, 'me', {call_arg})"
        output = Decimal("15")
        meta = {"spender": spender_addr, "spender_label": spender_label, "expired": False}
    else:
        call = f"allowance(<currency_1>, 'me', {call_arg})"
        output = Decimal("20")
        meta = {"spender": spender_addr, "spender_label": spender_label, "token": "USDC", "unlimited": False}

    nodes = [Node(id="n1", type="tool", call=call, parents=[])]
    rep = _report("n1", "ok", output=output, output_meta=meta)
    if party_kind == "raw_known_contract_chain_none":
        msgs = build_messages(nodes, rep, all_entries, {"Alice": ALICE}, wallet_address=ACCOUNT)
    else:
        msgs = build_messages(
            nodes, rep, all_entries, {"Alice": ALICE}, display_names=_dn_without_ens(chain_id=1)
        )
    text = msgs[0]["text"]
    assert expected in text, f"{tool}/{party_kind}: expected {expected!r} in {text!r}"
    if party_kind != "unknown":
        assert short_address(spender_addr) not in text or expected in text


def test_answer_branches_get_bal_check_registry_math():
    dn = _dn_without_ens(chain_id=1)

    # get_bal with built-in token contract address
    n_bal = [Node(id="n1", type="tool", call="get_bal(<currency_1>)", parents=[])]
    e_bal = [DictEntry(placeholder="<currency_1>", value=USDC_MAINNET, origins=frozenset({"user"}))]
    r_bal = _report("n1", "ok", output=Decimal("42.5"), output_meta={"symbol": "USDC"})
    m_bal = build_messages(n_bal, r_bal, e_bal, {"Alice": ALICE}, display_names=dn)[0]
    assert m_bal["text"] == "You have 42.5 USDC in your wallet."
    assert USDC_MAINNET not in m_bal["text"]

    # check_registry preserves exact address book wording
    n_reg = [Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[])]
    e_reg = [DictEntry(placeholder="<name_1>", value="alice", origins=frozenset({"user"}))]
    r_reg = _report("n1", "ok", output=ALICE)
    m_reg = build_messages(n_reg, r_reg, e_reg, {"Alice": ALICE}, display_names=dn)[0]
    assert m_reg["text"] == f"Alice is in your address book ({ALICE})."

    # math
    n_math = [Node(id="n1", type="math", call="math(10 * 2)", parents=[])]
    r_math = _report("n1", "ok", output=Decimal("20"))
    m_math = build_messages(n_math, r_math, [], {}, display_names=dn)[0]
    assert m_math["text"] == "That works out to 20."


# ---------------------------------------------------------------------------
# 4. Tokens: symbol, built-in token contract address, and custom token in Settings
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("token_kind", ["symbol", "builtin_addr", "custom_token_addr"])
def test_tokens_never_show_contract_address_in_bubbles(token_kind):
    prev_custom = custom_tokens()
    try:
        if token_kind == "custom_token_addr":
            set_custom_tokens([
                Token(symbol="MYTOK", chain_id=1, address=CUSTOM_TOK_ADDR, decimals=18, name="My Token")
            ])
            tok_input = CUSTOM_TOK_ADDR
            expected_sym = "MYTOK"
        elif token_kind == "builtin_addr":
            tok_input = USDC_MAINNET
            expected_sym = "USDC"
        else:
            tok_input = "USDC"
            expected_sym = "USDC"

        dn = _dn_without_ens(chain_id=1, tokens=default_token_list())
        entries = [
            DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins=frozenset({"address_book"})),
            DictEntry(placeholder="<currency_1>", value=tok_input, origins=frozenset({"user"})),
            DictEntry(placeholder="<currency_2>", value="ETH", origins=frozenset({"user"})),
            DictEntry(placeholder="<amount_1>", value="10", origins=frozenset({"user"})),
        ]

        # send (even if summary line carries the contract address)
        n_send = [Node(id="n1", type="tool", call="send(<crypto_address_1>, <amount_1>, <currency_1>)", parents=[])]
        r_send = _report(
            "n1",
            "ok",
            summary_lines=[f"Amount: 10 {tok_input} (typed by you)", f"Recipient: {ALICE}"],
            output={"hash": TX_HASH, "status": "success"},
        )
        t_send = build_messages(n_send, r_send, entries, {"Alice": ALICE}, display_names=dn)[0]["text"]
        assert f"10 {expected_sym}" in t_send
        assert tok_input not in t_send or token_kind == "symbol"

        # swap (Buy token as contract address)
        n_swap = [Node(id="n1", type="tool", call="swap(<currency_2>, <currency_1>, <amount_1>)", parents=[])]
        r_swap = _report(
            "n1",
            "ok",
            summary_lines=["Amount sold: 10 ETH (typed by you)", f"Buy token: {tok_input} (typed by you)"],
            output={"hash": TX_HASH, "status": "success"},
        )
        t_swap = build_messages(n_swap, r_swap, entries, {"Alice": ALICE}, display_names=dn)[0]["text"]
        assert f"for {expected_sym}" in t_swap
        assert tok_input not in t_swap or token_kind == "symbol"

        # get_bal
        n_bal = [Node(id="n1", type="tool", call="get_bal(<currency_1>)", parents=[])]
        r_bal = _report("n1", "ok", output=Decimal("5"))
        t_bal = build_messages(n_bal, r_bal, entries, {"Alice": ALICE}, display_names=dn)[0]["text"]
        assert t_bal == f"You have 5 {expected_sym} in your wallet."

        # allowance
        n_all = [Node(id="n1", type="tool", call="allowance(<currency_1>, 'me', 'uniswap')", parents=[])]
        r_all = _report(
            "n1",
            "ok",
            output=Decimal("10"),
            output_meta={"spender": UNISWAP_V2_ROUTER, "spender_label": "uniswap", "token": tok_input},
        )
        t_all = build_messages(n_all, r_all, entries, {"Alice": ALICE}, display_names=dn)[0]["text"]
        assert f"your {expected_sym}" in t_all
        assert tok_input not in t_all or token_kind == "symbol"
    finally:
        set_custom_tokens(prev_custom)


# ---------------------------------------------------------------------------
# 5. Chain IDs read as network names, secrets scrubbed, untrusted preserved
# ---------------------------------------------------------------------------


def test_chain_id_in_error_bubble_shows_network_name():
    dn = _dn_without_ens(chain_id=11155111)
    entries = [
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins=frozenset({"address_book"})),
        DictEntry(placeholder="<amount_1>", value="1", origins=frozenset({"user"})),
        DictEntry(placeholder="<currency_1>", value="ETH", origins=frozenset({"user"})),
    ]
    nodes = [Node(id="n1", type="tool", call="send(<crypto_address_1>, <amount_1>, <currency_1>)", parents=[])]
    rep = _report(
        "n1",
        "failed",
        errors=[{
            "module": "tool.send",
            "code": "custom_err",
            "message": "Not available on chain 11155111",
            "details": {"node_id": "n1"},
        }],
    )
    msg = build_messages(nodes, rep, entries, {"Alice": ALICE}, display_names=dn)[0]
    assert format_chain_name(11155111) in msg["text"]
    assert "11155111" not in msg["text"]


def test_secrets_scrubbed_and_untrusted_text_labelled():
    dn = _dn_without_ens(chain_id=1)
    secret = "sk-super-secret-value-12345"
    nodes = [Node(id="n1", type="tool", call='websearch("test", \'text\', "q")', parents=[])]
    rep = _report("n1", "ok", output=f"Leaked {secret} on chain 11155111")
    msgs = build_messages(nodes, rep, [], {}, secret_values=(secret,), display_names=dn)
    assert len(msgs) == 1
    assert msgs[0]["untrusted"] is True
    assert msgs[0]["source"] == "web"
    assert secret not in msgs[0]["text"]
    assert "[REDACTED]" in msgs[0]["text"]
    # Untrusted web text must NOT be rewritten for chain IDs or addresses
    assert "11155111" in msgs[0]["text"]


def test_exact_match_only_never_invents_name_for_off_by_one():
    dn = _dn_without_ens(chain_id=1)
    entries = [
        DictEntry(placeholder="<crypto_address_1>", value=ALICE_OFF_BY_ONE, origins=frozenset({"user"})),
        DictEntry(placeholder="<currency_1>", value="USDC", origins=frozenset({"user"})),
        DictEntry(placeholder="<amount_1>", value="5", origins=frozenset({"user"})),
    ]
    nodes = [Node(id="n1", type="tool", call="approve(<currency_1>, <crypto_address_1>, <amount_1>)", parents=[])]
    rep = _report(
        "n1",
        "ok",
        summary_lines=[
            f"Token: USDC ({USDC_MAINNET}) (typed by you)",
            f"Spender: {ALICE_OFF_BY_ONE} (typed by you)",
            "Allowance amount: 5 USDC (typed by you)",
        ],
        output={"hash": TX_HASH, "status": "success"},
    )
    text = build_messages(nodes, rep, entries, {"Alice": ALICE}, display_names=dn)[0]["text"]
    assert "Alice" not in text
    assert short_address(ALICE_OFF_BY_ONE) in text


def test_list_approvals_formats_contact_and_spender_keys_and_preserves_tx_hash():
    dn = _dn_without_ens(chain_id=1)
    raw = (
        "2 approvals and permits given through this app in the last week on Mainnet:\n"
        f"- 2026-12-01 10:00 UTC: Approval to {ALICE}, 20 USDC, tx {TX_HASH}\n"
        f"- 2026-12-01 10:05 UTC: Permit (signature) to uniswap_v2_router ({UNISWAP_V2_ROUTER}), "
        "15 USDC, signed in the wallet (no transaction)"
    )
    nodes = [Node(id="n1", type="tool", call="list_approvals('week', 'all')", parents=[])]
    rep = _report("n1", "ok", output=raw)
    text = build_messages(nodes, rep, [], {"Alice": ALICE}, display_names=dn)[0]["text"]
    assert f"Alice ({short_address(ALICE)})" in text
    assert f"Uniswap V2 ({short_address(UNISWAP_V2_ROUTER)})" in text
    assert "uniswap_v2_router" not in text
    assert TX_HASH in text


@pytest.mark.parametrize("chain_id", [11155111, None])
@pytest.mark.parametrize(
    ("addr", "expected"),
    [
        (SEPOLIA_UNISWAP_V2_ROUTER, "Uniswap V2"),
        (SEPOLIA_SUSHISWAP_V2_ROUTER, "SushiSwap V2"),
        (SEPOLIA_AAVE_V3_POOL, "Aave V3"),
    ],
)
def test_sepolia_raw_known_contracts_resolved_with_and_without_chain_id(chain_id, addr, expected):
    entries = [
        DictEntry(placeholder="<currency_1>", value="USDC", origins=frozenset({"user"})),
        DictEntry(placeholder="<crypto_address_1>", value=addr, origins=frozenset({"user"})),
        DictEntry(placeholder="<amount_1>", value="10", origins=frozenset({"user"})),
    ]
    nodes = [Node(id="n1", type="tool", call="permit(<currency_1>, <crypto_address_1>, <amount_1>)", parents=[])]
    rep = _report(
        "n1",
        "ok",
        summary_lines=[
            f"Token: USDC ({USDC_SEPOLIA}) (typed by you)",
            f"Spender: {addr} (typed by you)",
            "Permitted amount: 10 USDC (typed by you)",
        ],
        output={"hash": TX_HASH, "status": "success"},
    )
    msgs = build_messages(nodes, rep, entries, {}, wallet_address=ACCOUNT, chain_id=chain_id)
    assert f"{expected} ({short_address(addr)})" in msgs[0]["text"]

