"""FIX46 tests: shared display-name lookup, friendly messages, and complete error-code mapping."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import re
from typing import Any

import pytest

from access_layer.app.display_names import (
    DisplayNames,
    ERROR_MESSAGES,
    explorer_tx_url,
    format_allowance_amount,
    format_chain_name,
    format_timestamp,
    friendly_error_message,
    is_unlimited_allowance,
    short_address,
    short_hash,
)
from access_layer.app.messages import build_messages
from access_layer.core import PolicyConfig, TokenCap, ToolContext, default_token_list
from access_layer.dag import DictEntry, Node, RunReport, run_dag
from access_layer.tools.base import (
    PERMIT2,
    SEPOLIA_UNISWAP_V2_ROUTER,
    UNISWAP_UNIVERSAL_ROUTER,
    UNISWAP_V2_ROUTER,
)


ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
ALICE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
ALICE_OFF_BY_ONE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C9"
UNKNOWN_ADDR = "0x1234567890abcdef1234567890abcdef1234abcd"
USDC_MAINNET = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
USDC_SEPOLIA = "0x1c7D4B196Cb0C7B01d743Fbc6116a902379C7238"
TX_HASH = "0x" + "ab" * 16 + "cd" * 16


@dataclass(frozen=True)
class _FakeExchange:
    id: str
    label: str
    router: str
    chain_id: int | None = None


def _make_display_names(*, chain_id: int = 1, ens: dict[str, str] | None = None) -> DisplayNames:
    return DisplayNames.build(
        address_book={"Alice": ALICE},
        wallet_address=ACCOUNT,
        chain_id=chain_id,
        exchange_options=(
            _FakeExchange("uniswap_v2", "Uniswap V2", UNISWAP_V2_ROUTER, 1),
            _FakeExchange("sepolia_uni", "Uniswap V2", SEPOLIA_UNISWAP_V2_ROUTER, 11155111),
        ),
        tokens=default_token_list(),
        ens_by_address=ens or {},
    )


# ---------------------------------------------------------------------------
# 1. Name lookup precedence, exact case-insensitive match, formatting helpers
# ---------------------------------------------------------------------------


def test_display_name_lookup_precedence_and_exact_match():
    ens_addr = "0xd8dA6BF26964aF9D7eEd9e03E53415D37aA96045"
    dn = _make_display_names(chain_id=1, ens={ens_addr: "vitalik.eth"})

    # 1. Contact name (case-insensitive exact match)
    assert dn.lookup_name(ALICE) == "Alice"
    assert dn.lookup_name(ALICE.lower()) == "Alice"
    assert dn.lookup_name(ALICE.upper().replace("0X", "0x")) == "Alice"

    # 2. User's own wallet
    assert dn.lookup_name(ACCOUNT) == "your wallet"
    assert dn.lookup_name(ACCOUNT.lower()) == "your wallet"

    # 3. Known contracts: exchange label, Permit2, Universal Router, token symbol
    assert dn.lookup_name(UNISWAP_V2_ROUTER) == "Uniswap V2"
    assert dn.lookup_name(PERMIT2) == "Permit2"
    assert dn.lookup_name(UNISWAP_UNIVERSAL_ROUTER) == "Uniswap Universal Router"
    assert dn.lookup_name(USDC_MAINNET) == "USDC"

    # 4. ENS name from this run
    assert dn.lookup_name(ens_addr) == "vitalik.eth"
    assert dn.lookup_name(ens_addr.lower()) == "vitalik.eth"

    # 5. Unknown -> None (formats to short address)
    assert dn.lookup_name(UNKNOWN_ADDR) is None
    assert dn.format_address(UNKNOWN_ADDR) == "0x1234…abcd"

    # Exact match only: one-character-different address gets NO name
    assert dn.lookup_name(ALICE_OFF_BY_ONE) is None
    assert dn.format_address(ALICE_OFF_BY_ONE) == "0x7099…79C9"
    assert "Alice" not in dn.format_address(ALICE_OFF_BY_ONE, with_address=True)


def test_display_name_precedence_contact_beats_wallet_and_contract():
    dn = DisplayNames.build(
        address_book={"My Main Wallet": ACCOUNT, "My Router": UNISWAP_V2_ROUTER},
        wallet_address=ACCOUNT,
        chain_id=1,
        tokens=default_token_list(),
    )
    assert dn.lookup_name(ACCOUNT) == "My Main Wallet"
    assert dn.lookup_name(UNISWAP_V2_ROUTER) == "My Router"


def test_display_name_with_address_for_signing_safety():
    dn = _make_display_names(chain_id=1)
    assert dn.format_address(ALICE, with_address=True) == "Alice (0x7099…79C8)"
    assert dn.format_address(ACCOUNT, with_address=True) == "your wallet (0xf39F…2266)"
    assert dn.format_address(UNISWAP_V2_ROUTER, with_address=True) == "Uniswap V2 (0x7a25…488D)"
    assert dn.format_address(UNKNOWN_ADDR, with_address=True) == "0x1234…abcd"


def test_chain_name_timestamp_allowance_and_explorer_helpers():
    assert format_chain_name(11155111) == "Sepolia test network"
    assert format_chain_name(31337) == "local test chain (Anvil)"
    assert format_chain_name(1) == "Ethereum mainnet"

    assert is_unlimited_allowance(2**256 - 1) is True
    assert is_unlimited_allowance(Decimal("115792089237316195423570985008687907853269984665640564039457.584007913129639935")) is True
    assert is_unlimited_allowance(Decimal("20")) is False
    assert format_allowance_amount(Decimal("20.000000")) == "20"
    assert format_allowance_amount(Decimal("20"), unlimited=True) == "unlimited"

    ts = int(datetime(2026, 12, 3, 14, 5).timestamp())
    formatted = format_timestamp(ts)
    assert "3 Dec" in formatted and "14:05" in formatted

    assert short_address(ALICE) == "0x7099…79C8"
    assert short_hash(TX_HASH) == "0xabab…cdcd"
    assert explorer_tx_url(TX_HASH, 11155111) == f"https://sepolia.etherscan.io/tx/{TX_HASH}"
    assert explorer_tx_url(TX_HASH, 1) == f"https://etherscan.io/tx/{TX_HASH}"
    assert explorer_tx_url(TX_HASH, 31337) is None


# ---------------------------------------------------------------------------
# 2. Signing messages and previews: name + short address, friendly tone
# ---------------------------------------------------------------------------


def _fake_report(
    sid: str,
    status: str,
    *,
    summary_lines: list[str] | None = None,
    output: Any = None,
    output_meta: dict[str, Any] | None = None,
    preview: bool = False,
    errors: list[dict[str, Any]] | None = None,
    extra_status: dict[str, str] | None = None,
) -> RunReport:
    st = {sid: status}
    if extra_status:
        st.update(extra_status)
    rep = RunReport(
        status=st,
        outputs={sid: output} if output is not None else {},
        output_meta={sid: output_meta} if output_meta is not None else {},
        summaries={sid: {"lines": summary_lines}} if summary_lines is not None else {},
        errors=errors or [],
        order=[sid],
        preview=preview,
    )
    return rep


@pytest.mark.parametrize(
    ("tool", "call", "entries", "summary_lines", "expect_done", "expect_preview"),
    [
        (
            "send",
            "send(<crypto_address_1>, <amount_1>, <currency_1>)",
            [
                DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins=frozenset({"address_book"})),
                DictEntry(placeholder="<amount_1>", value="0.01", origins=frozenset({"user"})),
                DictEntry(placeholder="<currency_1>", value="ETH", origins=frozenset({"user"})),
            ],
            [f"Amount: 0.01 ETH", f"Recipient: {ALICE}"],
            ["Done!", "0.01 ETH", "Alice (0x7099…79C8)", "0xabab…cdcd"],
            ["Here's what would happen", "0.01 ETH", "Alice (0x7099…79C8)"],
        ),
        (
            "approve",
            "approve(<currency_1>, 'uniswap_v2_router', <amount_1>)",
            [
                DictEntry(placeholder="<currency_1>", value="USDC", origins=frozenset({"user"})),
                DictEntry(placeholder="<amount_1>", value="20", origins=frozenset({"user"})),
            ],
            ["Allowance amount: 20 USDC", f"Spender: {UNISWAP_V2_ROUTER} [uniswap_v2_router]"],
            ["Done!", "20 USDC", "Uniswap V2 (0x7a25…488D)"],
            ["Here's what would happen", "20 USDC", "Uniswap V2 (0x7a25…488D)"],
        ),
        (
            "revoke_allowance",
            "revoke_allowance(<currency_1>, 'uniswap_v2_router')",
            [DictEntry(placeholder="<currency_1>", value="USDC", origins=frozenset({"user"}))],
            ["Token: USDC", f"Spender: {UNISWAP_V2_ROUTER} [uniswap_v2_router]"],
            ["Done!", "revoked", "Uniswap V2 (0x7a25…488D)", "USDC"],
            ["Here's what would happen", "revoke", "Uniswap V2 (0x7a25…488D)", "USDC"],
        ),
        (
            "swap",
            "swap(<currency_1>, <currency_2>, <amount_1>)",
            [
                DictEntry(placeholder="<currency_1>", value="USDC", origins=frozenset({"user"})),
                DictEntry(placeholder="<currency_2>", value="ETH", origins=frozenset({"user"})),
                DictEntry(placeholder="<amount_1>", value="10", origins=frozenset({"user"})),
            ],
            ["Amount sold: 10 USDC", "Buy token: ETH", "Exchange: Uniswap V2"],
            ["Done!", "swapped 10 USDC for ETH on Uniswap V2"],
            ["Here's what would happen", "swap 10 USDC for ETH on Uniswap V2"],
        ),
        (
            "swap_and_send",
            "swap_and_send(<currency_1>, <currency_2>, <amount_1>, <crypto_address_1>)",
            [
                DictEntry(placeholder="<currency_1>", value="USDC", origins=frozenset({"user"})),
                DictEntry(placeholder="<currency_2>", value="ETH", origins=frozenset({"user"})),
                DictEntry(placeholder="<amount_1>", value="10", origins=frozenset({"user"})),
                DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins=frozenset({"address_book"})),
            ],
            ["Amount sold: 10 USDC", "Buy token: ETH", "Exchange: Uniswap V2", f"Recipient: {ALICE}"],
            ["Done!", "10 USDC", "ETH", "Alice (0x7099…79C8)"],
            ["Here's what would happen", "10 USDC", "ETH", "Alice (0x7099…79C8)"],
        ),
        (
            "permit",
            "permit(<currency_1>, 'uniswap_v2_router', <amount_1>)",
            [
                DictEntry(placeholder="<currency_1>", value="USDC", origins=frozenset({"user"})),
                DictEntry(placeholder="<amount_1>", value="20", origins=frozenset({"user"})),
            ],
            ["Permitted amount: 20 USDC", f"Spender: {UNISWAP_V2_ROUTER} [uniswap_v2_router]"],
            ["Done!", "permit", "Uniswap V2 (0x7a25…488D)", "20 USDC"],
            ["Here's what would happen", "permit", "Uniswap V2 (0x7a25…488D)", "20 USDC"],
        ),
        (
            "approve_permit2",
            "approve_permit2(<currency_1>, <amount_1>)",
            [
                DictEntry(placeholder="<currency_1>", value="USDC", origins=frozenset({"user"})),
                DictEntry(placeholder="<amount_1>", value="50", origins=frozenset({"user"})),
            ],
            ["Allowance amount: 50 USDC", f"Spender: {PERMIT2} [permit2]"],
            ["Done!", "Permit2 (0x0000…8BA3)", "50 USDC"],
            ["Here's what would happen", "Permit2 (0x0000…8BA3)", "50 USDC"],
        ),
        (
            "sign_permit2_permit",
            "sign_permit2_permit(<currency_1>, 'uniswap_v2_router', <amount_1>)",
            [
                DictEntry(placeholder="<currency_1>", value="USDC", origins=frozenset({"user"})),
                DictEntry(placeholder="<amount_1>", value="15", origins=frozenset({"user"})),
            ],
            ["Permitted amount: 15 USDC", f"Spender: {UNISWAP_V2_ROUTER} [uniswap_v2_router]"],
            ["Done!", "Permit2 permit", "Uniswap V2 (0x7a25…488D)", "15 USDC"],
            ["Here's what would happen", "Permit2 permit", "Uniswap V2 (0x7a25…488D)", "15 USDC"],
        ),
        (
            "set_permit2_allowance",
            "set_permit2_allowance(<currency_1>, 'uniswap_v2_router', <amount_1>)",
            [
                DictEntry(placeholder="<currency_1>", value="USDC", origins=frozenset({"user"})),
                DictEntry(placeholder="<amount_1>", value="15", origins=frozenset({"user"})),
            ],
            ["Permitted amount: 15 USDC", f"Spender: {UNISWAP_V2_ROUTER} [uniswap_v2_router]"],
            ["Done!", "Permit2 allowance", "Uniswap V2 (0x7a25…488D)", "15 USDC"],
            ["Here's what would happen", "Permit2 allowance", "Uniswap V2 (0x7a25…488D)", "15 USDC"],
        ),
        (
            "transferfrom",
            "transferfrom(<currency_1>, <crypto_address_1>, 'me', <amount_1>)",
            [
                DictEntry(placeholder="<currency_1>", value="USDC", origins=frozenset({"user"})),
                DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins=frozenset({"address_book"})),
                DictEntry(placeholder="<amount_1>", value="5", origins=frozenset({"user"})),
            ],
            ["Amount: 5 USDC", f"From: {ALICE}", f"To: your account ({ACCOUNT})"],
            ["Done!", "5 USDC", "Alice (0x7099…79C8)", "your wallet (0xf39F…2266)"],
            ["Here's what would happen", "5 USDC", "Alice (0x7099…79C8)", "your wallet (0xf39F…2266)"],
        ),
    ],
)
def test_all_signing_messages_and_previews_have_name_and_short_address(
    tool, call, entries, summary_lines, expect_done, expect_preview
):
    dn = _make_display_names(chain_id=1)
    nodes = [Node(id="n1", type="tool", call=call, parents=[])]

    rep_done = _fake_report("n1", "ok", summary_lines=summary_lines, output={"hash": TX_HASH, "status": "success"})
    msgs_done = build_messages(nodes, rep_done, entries, {"Alice": ALICE}, display_names=dn)
    assert len(msgs_done) == 1
    for needle in expect_done:
        assert needle in msgs_done[0]["text"], f"{tool} done: expected {needle!r} in {msgs_done[0]['text']!r}"

    rep_prev = _fake_report("n1", "preview", summary_lines=summary_lines, preview=True)
    msgs_prev = build_messages(nodes, rep_prev, entries, {"Alice": ALICE}, display_names=dn)
    assert len(msgs_prev) == 1
    for needle in expect_preview:
        assert needle in msgs_prev[0]["text"], f"{tool} preview: expected {needle!r} in {msgs_prev[0]['text']!r}"


# ---------------------------------------------------------------------------
# 3. Answer messages: friendly tone, names, unlimited, untrusted markings
# ---------------------------------------------------------------------------


def test_all_answer_messages_friendly_and_mapped():
    dn = _make_display_names(chain_id=1)

    # Balance
    n_bal = [Node(id="n1", type="tool", call="get_bal(<currency_1>)", parents=[])]
    e_bal = [DictEntry(placeholder="<currency_1>", value="ETH", origins=frozenset({"user"}))]
    r_bal = _fake_report("n1", "ok", output=Decimal("1.250000000000000000"))
    m_bal = build_messages(n_bal, r_bal, e_bal, {"Alice": ALICE}, display_names=dn)[0]
    assert m_bal["text"] == "You have 1.25 ETH in your wallet."

    # Allowance (finite)
    n_all = [Node(id="n1", type="tool", call="allowance(<currency_1>, 'me', 'uniswap_v2_router')", parents=[])]
    e_all = [DictEntry(placeholder="<currency_1>", value="USDC", origins=frozenset({"user"}))]
    r_all = _fake_report(
        "n1",
        "ok",
        output=Decimal("20.000000"),
        output_meta={"spender": UNISWAP_V2_ROUTER, "spender_label": "uniswap_v2_router", "token": "USDC", "unlimited": False},
    )
    m_all = build_messages(n_all, r_all, e_all, {"Alice": ALICE}, display_names=dn)[0]
    assert m_all["text"] == "Uniswap V2 is allowed to spend up to 20 of your USDC."

    # Allowance (unlimited)
    r_unlim = _fake_report(
        "n1",
        "ok",
        output=Decimal("115792089237316195423570985008687907853269984665640564039457.584007913129639935"),
        output_meta={"spender": UNISWAP_V2_ROUTER, "spender_label": "uniswap_v2_router", "token": "USDC", "unlimited": True},
    )
    m_unlim = build_messages(n_all, r_unlim, e_all, {"Alice": ALICE}, display_names=dn)[0]
    assert "unlimited" in m_unlim["text"].lower()
    assert "Uniswap V2" in m_unlim["text"]
    assert "115792089" not in m_unlim["text"]

    # Permit2 expiry
    n_exp = [Node(id="n1", type="tool", call="get_permit2_expiry_time(<currency_1>, 'me', 'uniswap_v2_router', 'yes')", parents=[])]
    r_exp = _fake_report(
        "n1",
        "ok",
        output="<:days_until:86400>",
        output_meta={"spender": UNISWAP_V2_ROUTER, "spender_label": "uniswap_v2_router", "expired": False},
    )
    m_exp = build_messages(n_exp, r_exp, e_all, {"Alice": ALICE}, display_names=dn)[0]
    assert "Uniswap V2" in m_exp["text"]
    assert "<:days_until:86400>" in m_exp["text"]

    # Address book
    n_reg = [Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[])]
    e_reg = [DictEntry(placeholder="<name_1>", value="alice", origins=frozenset({"user"}))]
    r_reg = _fake_report("n1", "ok", output=ALICE)
    m_reg = build_messages(n_reg, r_reg, e_reg, {"Alice": ALICE}, display_names=dn)[0]
    assert m_reg["text"].startswith("Alice is in your address book")
    assert ALICE in m_reg["text"]

    # Math
    n_math = [Node(id="n1", type="math", call="math(25 / 2)", parents=[])]
    r_math = _fake_report("n1", "ok", output=Decimal("12.500"))
    m_math = build_messages(n_math, r_math, [], {}, display_names=dn)[0]
    assert m_math["text"] == "That works out to 12.5."

    # Websearch (untrusted, exact wording preserved)
    raw_web = "Ethereum uses proof-of-stake consensus."
    n_web = [Node(id="n1", type="tool", call='websearch("ethereum", \'text\', "explain")', parents=[])]
    r_web = _fake_report("n1", "ok", output=raw_web)
    m_web = build_messages(n_web, r_web, [], {}, display_names=dn)[0]
    assert m_web["untrusted"] is True
    assert m_web["source"] == "web"
    assert m_web["text"] == f"Here's what I found on the web: {raw_web}"

    # Document search (untrusted, exact wording preserved)
    raw_doc = "Total due: 42 USDC."
    n_doc = [Node(id="n1", type="tool", call='doc_search(<doc_1>, \'text\', "total")', parents=[])]
    r_doc = _fake_report("n1", "ok", output=raw_doc)
    m_doc = build_messages(n_doc, r_doc, [], {}, display_names=dn)[0]
    assert m_doc["untrusted"] is True
    assert m_doc["source"] == "document"
    assert raw_doc in m_doc["text"]
    # Since a9aa9aa the text is the answer alone; the page labels it from these fields
    # ("From document" and "Untrusted" badges), so the user still sees where it came from.
    assert m_doc["text"] == raw_doc


def test_denied_and_failed_signing_messages_are_friendly():
    dn = _make_display_names(chain_id=1)
    entries = [
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins=frozenset({"address_book"})),
        DictEntry(placeholder="<amount_1>", value="1", origins=frozenset({"user"})),
        DictEntry(placeholder="<currency_1>", value="ETH", origins=frozenset({"user"})),
    ]
    nodes = [Node(id="n1", type="tool", call="send(<crypto_address_1>, <amount_1>, <currency_1>)", parents=[])]

    r_denied = _fake_report("n1", "denied", errors=[{"module": "dag", "code": "denied", "message": "denied", "details": {"node_id": "n1"}}])
    m_denied = build_messages(nodes, r_denied, entries, {"Alice": ALICE}, display_names=dn)[0]
    assert m_denied["text"] == "I didn't send it because you said no."

    r_gas = _fake_report(
        "n1",
        "failed",
        errors=[{"module": "dag.executor", "code": "insufficient_for_gas", "message": "not enough eth", "details": {"node_id": "n1"}}],
    )
    m_gas = build_messages(nodes, r_gas, entries, {"Alice": ALICE}, display_names=dn)[0]
    assert "network fee" in m_gas["text"].lower() or "gas" in m_gas["text"].lower()
    assert "insufficient_for_gas" not in m_gas["text"]


# ---------------------------------------------------------------------------
# 4. Every error code that messages.py / session can send has a plain sentence
# ---------------------------------------------------------------------------


_SESSION_AND_WIRE_ERROR_CODES = {
    # app/session.py & helios & model_catalog
    "bad_attachment_encoding",
    "bad_clarification",
    "bad_prompt",
    "bad_protections_off",
    "bad_provider",
    "bad_settings",
    "bad_setup",
    "clarification_timeout",
    "cloud_reader_unavailable",
    "cloud_unconfigured",
    "exchange_not_on_chain",
    "helios_failed",
    "helios_no_tor",
    "helios_not_installed",
    "helios_not_synced",
    "helios_rpc_no_proofs",
    "helios_unsupported_rpc",
    "internal_error",
    "key_in_settings_file",
    "missing_api_key",
    "models_unavailable",
    "pdf_no_visible_text",
    "pdf_rejected",
    "pdf_too_many_pages",
    "pdf_unreadable",
    "plan_declined",
    "rpc_chain_mismatch",
    "rpc_unreachable",
    "run_cancelled",
    "search_name_declined",
    "still_unclear",
    "stopped",
    "timeout",
    "unsupported_attachment_type",
    "wallet_changed",
    "oa_exhausted",
    "oa_failed",
    "oa_tickets_missing",
    "oa_tickets_unreadable",
    # dag & executor & static_checks
    "approval_timeout",
    "denied",
    "insufficient_balance",
    "insufficient_for_gas",
    "planner_only_amount",
    "text_output_used",
    "tool_disabled",
    "tx_failed",
    "tx_not_found",
    "tx_pending",
    "tx_reverted",
    "tx_stuck_nonce_gap",
    "unknown_attachment",
    "unknown_contact",
    "unknown_spender",
    "wallet_no_answer",
    # policy
    "action_not_requested",
    "contact_not_paid",
    "duplicate_action",
    "no_cap_set",
    "over_recipient_cap",
    "over_request_cap",
    "over_request_cap_total",
    "token_not_requested",
    "unlimited_rejected",
    # tools
    "allowance_failed",
    "bad_address",
    "bad_amount",
    "division_by_zero",
    "insufficient_allowance",
    "native_not_approvable",
    "no_contract_code",
    "no_evidence",
    "no_liquidity",
    "not_in_page",
    "not_in_source",
    "permit2_allowance_expired",
    "permit_unsupported",
    "raw_spender_rejected",
    "spender_not_on_chain",
    "token_not_on_chain",
    "too_many_decimals",
    "unknown_token",
    "unsupported_pair",
    # front / screening / webfetch / net / bridge
    "bad_ens",
    "bad_paste_block",
    "cloud_declined",
    "document_needs_explanation",
    "duplicate_contact",
    "empty_attachment",
    "empty_request",
    "ens_not_found",
    "injection_blocked",
    "malformed_address",
    "not_connected",
    "plan_failed",
    "planner_error",
    "redirect_refused",
    "request_failed",
    "request_too_long",
    "search_blocked",
    "search_unavailable",
    "secret_in_request",
    "too_many_attachments",
    "too_many_turns",
    "tor_blocked",
    "tor_unavailable",
}


def test_every_known_error_code_has_a_plain_english_mapping():
    missing = sorted(code for code in _SESSION_AND_WIRE_ERROR_CODES if code not in ERROR_MESSAGES)
    assert missing == [], f"Error codes missing from ERROR_MESSAGES: {missing}"

    for code, sentence in ERROR_MESSAGES.items():
        assert isinstance(sentence, str) and len(sentence.strip()) >= 12, f"Empty/short sentence for {code}"
        if "_" in code:
            assert code not in sentence, f"Raw error code {code!r} should not appear in plain sentence: {sentence!r}"
        # No raw snake_case identifiers in the user-facing sentence
        assert not re.search(r"\b[a-z]+_[a-z_]+\b", sentence), f"Snake_case token in sentence for {code}: {sentence!r}"
        out = friendly_error_message(code)
        assert out == sentence
