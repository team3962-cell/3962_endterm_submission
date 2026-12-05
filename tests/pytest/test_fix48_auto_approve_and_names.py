"""FIX48 tests: auto-approve holes (C7, C8, C11) and contact names next to addresses."""
from __future__ import annotations

from decimal import Decimal
import pytest

from access_layer.core import FakeRpc, ModuleError, PolicyConfig, TokenCap, ToolContext
from access_layer.core.abi import SELECTORS, enc_uint
from access_layer.dag import DictEntry, Node, run_dag
from access_layer.policy import AutoApprover, Value

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
ALICE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
BOB = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"
UNKNOWN = "0x90F79bf6EB2c4f870365E785982E1f101E93b906"
ALICE_OFF_BY_ONE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C9"


def _policy() -> PolicyConfig:
    return PolicyConfig(
        caps={
            "ETH": TokenCap(per_request=Decimal("5"), per_recipient=Decimal("5")),
            "USDC": TokenCap(per_request=Decimal("500"), per_recipient=Decimal("500")),
        },
        auto_approve_limit={"ETH": Decimal("0.5"), "USDC": Decimal("50")},
    )


def _u(val: object) -> Value:
    return Value(value=val, origins=frozenset({"user"}), trusted=True)


def _ab(val: object) -> Value:
    return Value(value=val, origins=frozenset({"address_book"}), trusted=True)


def _fake_submit(step_id: str, sr) -> dict:
    return {"status": "success", "hash": "0x" + "ab" * 32, "receipt": {}}


# ---- C7: only {"user", "address_book"} origins may auto-approve ----


def test_c7_pasted_amount_not_auto_approved() -> None:
    approver = AutoApprover(_policy())
    ok, reason = approver.eligible(
        "send",
        {
            "to": _ab(ALICE),
            "amount": Value(value="0.01", origins=frozenset({"paste"}), trusted=True),
            "token": _u("ETH"),
        },
        "ETH",
        Decimal("0.01"),
    )
    assert ok is False
    assert "pasted" in reason.lower()


def test_c7_chain_math_amount_not_auto_approved() -> None:
    approver = AutoApprover(_policy())
    ok, reason = approver.eligible(
        "send",
        {
            "to": _ab(ALICE),
            "amount": Value(
                value="0.01",
                origins=frozenset({"chain", "user"}),
                trusted=True,
                meta={"calculated": True},
            ),
            "token": _u("ETH"),
        },
        "ETH",
        Decimal("0.01"),
    )
    assert ok is False
    assert reason


def test_c7_executor_math_get_bal_not_auto_approved() -> None:
    pol = _policy()
    rpc = FakeRpc(
        lambda method, params: (
            hex(10**17) if method == "eth_getBalance" else "0x0"
        )
    )
    ctx = ToolContext(
        run_id="fix48-c7",
        rpc=rpc,
        chain_id=1,
        account=ACCOUNT,
        address_book={"Alice": ALICE},
        policy=pol,
        config={"auto_approver": AutoApprover(pol)},
    )
    nodes = [
        Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[]),
        Node(id="n2", type="tool", call="get_bal(<currency_1>)", parents=[]),
        Node(id="n3", type="math", call="math(<output_2> / 2)", parents=["n2"]),
        Node(id="n4", type="tool", call="send(<output_1>, <output_3>, <currency_1>)", parents=["n1", "n3"]),
    ]
    entries = [
        DictEntry(placeholder="<name_1>", type="name", value="Alice", origins={"user"}),
        DictEntry(placeholder="<currency_1>", type="currency", value="ETH", origins={"user"}),
    ]
    asked: list[str] = []
    rep = run_dag(
        nodes,
        entries,
        ctx,
        approve=lambda n, s, sr: asked.append(n.id) or True,
        submit=_fake_submit,
        verify_receipt=False,
    )
    assert rep.auto_approved == []
    assert asked == ["n4"]


def test_c7_typed_amount_to_contact_still_auto_approved() -> None:
    approver = AutoApprover(_policy())
    ok, reason = approver.eligible(
        "send",
        {"to": _ab(ALICE), "amount": _u("0.01"), "token": _u("ETH")},
        "ETH",
        Decimal("0.01"),
    )
    assert ok is True and reason == ""


# ---- C8: allowance-granting tools never auto-approve ----


@pytest.mark.parametrize(
    "tool_name,args",
    [
        ("approve", {"token": _u("USDC"), "spender": _ab(ALICE), "amount": _u("10")}),
        ("permit", {"token": _u("USDC"), "spender": _ab(ALICE), "amount": _u("10")}),
        ("approve_permit2", {"token": _u("USDC"), "amount": _u("10")}),
        ("sign_permit2_permit", {"token": _u("USDC"), "spender": _ab(ALICE), "amount": _u("10")}),
        ("set_permit2_allowance", {"token": _u("USDC"), "spender": _ab(ALICE), "amount": _u("10")}),
    ],
)
def test_c8_allowance_tools_never_auto_approved(tool_name: str, args: dict[str, Value]) -> None:
    approver = AutoApprover(_policy())
    ok, reason = approver.eligible(tool_name, args, "USDC", Decimal("10"))
    assert ok is False
    assert "approval" in reason.lower()


def test_c8_revoke_and_reset_keep_strict_checks() -> None:
    approver = AutoApprover(_policy())
    ok_rev, _ = approver.eligible(
        "revoke_allowance",
        {"token": _u("USDC"), "spender": _ab(ALICE)},
        "USDC",
        Decimal("0"),
    )
    assert ok_rev is True
    ok_doc_tok, _ = approver.eligible(
        "revoke_allowance",
        {"token": Value(value="USDC", origins=frozenset({"doc"}), trusted=False), "spender": _ab(ALICE)},
        "USDC",
        Decimal("0"),
    )
    assert ok_doc_tok is False


# ---- C11: document-chosen token never auto-approved, and mismatches user currency ----


def test_c11_doc_token_not_auto_approved() -> None:
    approver = AutoApprover(_policy())
    ok, reason = approver.eligible(
        "send",
        {
            "to": _ab(ALICE),
            "amount": _u("0.01"),
            "token": Value(value="ETH", origins=frozenset({"doc"}), trusted=False),
        },
        "ETH",
        Decimal("0.01"),
    )
    assert ok is False
    assert "doc" in reason.lower() or "document" in reason.lower()


def test_c11_doc_token_mismatch_with_user_currency_refused() -> None:
    pol = _policy()
    ctx = ToolContext(
        run_id="fix48-c11-mismatch",
        chain_id=1,
        account=ACCOUNT,
        address_book={"Alice": ALICE},
        policy=pol,
        attachments={"<doc_1>": "Invoice: pay 0.01 ETH to Alice"},
        extract=lambda doc, field, desc: "ETH",
        config={
            "auto_approver": AutoApprover(pol),
            "_user_text": "Send Alice 0.01 USDC from document 1",
        },
    )
    nodes = [
        Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[]),
        Node(id="n2", type="tool", call="doc_search(<doc_1>, 'currency', \"invoice currency\")", parents=[]),
        Node(id="n3", type="tool", call="send(<output_1>, <amount_1>, <output_2>)", parents=["n1", "n2"]),
    ]
    entries = [
        DictEntry(placeholder="<name_1>", type="name", value="Alice", origins={"user"}),
        DictEntry(placeholder="<amount_1>", type="amount", value="0.01", origins={"user"}),
        DictEntry(placeholder="<currency_1>", type="currency", value="USDC", origins={"user"}),
    ]
    rep = run_dag(
        nodes,
        entries,
        ctx,
        approve=lambda n, s, sr: True,
        submit=_fake_submit,
        verify_receipt=False,
    )
    assert rep.status["n3"] == "failed"
    assert any(e.get("code") == "token_not_requested" for e in rep.errors)


def test_c11_honest_invoice_no_typed_currency_asks_not_auto() -> None:
    pol = _policy()
    rpc = FakeRpc(lambda method, params: hex(10**18) if method == "eth_getBalance" else "0x0")
    ctx = ToolContext(
        run_id="fix48-c11-honest",
        rpc=rpc,
        chain_id=1,
        account=ACCOUNT,
        address_book={"Alice": ALICE},
        policy=pol,
        attachments={"<doc_1>": "Invoice: pay 0.01 ETH to Alice"},
        extract=lambda doc, field, desc: "ETH",
        config={
            "auto_approver": AutoApprover(pol),
            "_user_text": "Pay Alice 0.01 from the attached invoice",
        },
    )
    nodes = [
        Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[]),
        Node(id="n2", type="tool", call="doc_search(<doc_1>, 'currency', \"invoice currency\")", parents=[]),
        Node(id="n3", type="tool", call="send(<output_1>, <amount_1>, <output_2>)", parents=["n1", "n2"]),
    ]
    entries = [
        DictEntry(placeholder="<name_1>", type="name", value="Alice", origins={"user"}),
        DictEntry(placeholder="<amount_1>", type="amount", value="0.01", origins={"user"}),
    ]
    asked: list[dict] = []
    rep = run_dag(
        nodes,
        entries,
        ctx,
        approve=lambda n, s, sr: asked.append(s) or True,
        submit=_fake_submit,
        verify_receipt=False,
    )
    assert rep.status["n3"] == "ok", rep.errors
    assert rep.auto_approved == []
    assert len(asked) == 1
    assert any("from document" in line for line in asked[0]["lines"])


# ---- Names next to addresses everywhere ----


def test_names_display_names_exact_match_and_off_by_one() -> None:
    from access_layer.app.display_names import DisplayNames

    dn = DisplayNames.build(address_book={"Alice": ALICE}, wallet_address=ACCOUNT, chain_id=1)
    # Known contact with address next to it (case-insensitive)
    assert dn.format_address(ALICE, with_address=True) == "Alice (0x7099…79C8)"
    assert dn.format_address(ALICE.lower(), with_address=True) == "Alice (0x7099…79c8)"
    # Unknown address renders short address only, no name
    assert dn.format_address(UNKNOWN, with_address=True) == "0x90F7…b906"
    # One-character-different address gets NO name
    assert dn.lookup_name(ALICE_OFF_BY_ONE) is None
    assert dn.format_address(ALICE_OFF_BY_ONE, with_address=True) == "0x7099…79C9"
    # Wire map has exact lowercase keys only
    wire = dn.to_wire_map()
    assert wire[ALICE.lower()] == "Alice"
    assert ALICE_OFF_BY_ONE.lower() not in wire
    assert UNKNOWN.lower() not in wire


def test_names_summary_lines_router_title_and_authorises() -> None:
    from access_layer.app.display_names import DisplayNames
    from access_layer.app.session import _enrich_summary_lines, _enrich_text_addresses

    router_addr = "0x7a250d5630B4cF539739dF2C5dAcb4c659F2488D"
    dn = DisplayNames.build(address_book={"Alice": ALICE}, wallet_address=ACCOUNT, chain_id=1)

    lines = [
        f"Recipient: {ALICE} (from your address book)",
        f"Router: {router_addr}",
        f"From: {UNKNOWN} (typed by you)",
        f"To: {ALICE_OFF_BY_ONE} (typed by you)",
    ]
    enriched = _enrich_summary_lines(lines, dn)
    assert enriched[0] == f"Recipient: Alice ({ALICE}) (from your address book)"
    assert f"Uniswap V2 ({router_addr})" in enriched[1]
    assert enriched[2] == f"From: {UNKNOWN} (typed by you)"
    assert enriched[3] == f"To: {ALICE_OFF_BY_ONE} (typed by you)"

    # Signing card title & authorises keep the full address next to the name
    auth = f"This transaction transfers 0.01 ETH from your wallet to {ALICE}."
    enriched_auth = _enrich_text_addresses(auth, dn)
    assert enriched_auth == f"This transaction transfers 0.01 ETH from your wallet to Alice ({ALICE})."
    # Idempotent: does not double-label
    assert _enrich_text_addresses(enriched_auth, dn) == enriched_auth
    # Unknown & off-by-one untouched
    assert _enrich_text_addresses(f"Send to {UNKNOWN} and {ALICE_OFF_BY_ONE}", dn) == (
        f"Send to {UNKNOWN} and {ALICE_OFF_BY_ONE}"
    )
    # Does not touch 64-hex transaction hashes
    tx_hash = "0x" + "70997970c51812dc3a010c7d01b50e0d17dc79c8" + "0" * 24
    assert _enrich_text_addresses(f"Hash {tx_hash}", dn) == f"Hash {tx_hash}"
