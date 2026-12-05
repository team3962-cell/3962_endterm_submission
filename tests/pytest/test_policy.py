"""Unit tests for access_layer.policy (no network, chain, model, or wallet)."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

import pytest

from access_layer.core import (
    ALLOWED_ORIGINS,
    FakeRpc,
    ModuleError,
    PolicyConfig,
    SignRequest,
    TokenCap,
    ToolContext,
    ToolResult,
    ToolSpec,
)
from access_layer.core.abi import SELECTORS, enc_address, enc_address_array, enc_uint
from access_layer.policy import (
    AutoApprover,
    CapLedger,
    Value,
    approval_needed,
    current_allowance,
    from_dict_entry,
    from_literal,
    from_tool_result,
    source_label,
    spend_of,
    summarize,
    verify_mined,
)
from access_layer.tools import TOOLS
from access_layer.tools.base import PERMIT2

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
BOB = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
CAROL = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"
ROUTER = "0x7a250d5630B4cF539739dF2C5dAcb4c659F2488D"
USDC = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
WETH = "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"
DAI = "0x6B175474E89094C44Da98b954EedeAC495271d0F"
AAVE = "0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2"
TX_HASH = "0x" + "ab" * 32


@dataclass
class _Entry:
    value: object
    origins: set[str]


# --- trust.py ---

@pytest.mark.parametrize(
    ("origin", "expected_trusted"),
    [
        ("user", True),
        ("paste", True),
        ("address_book", True),
        ("doc", False),
        ("web", False),
        ("ens", False),
        ("chain", False),
    ],
)
def test_trust_from_dict_entry_all_origins(origin: str, expected_trusted: bool):
    v = from_dict_entry(_Entry(value="x", origins={origin}))
    assert v.value == "x"
    assert v.origins == frozenset({origin})
    assert v.trusted is expected_trusted


def test_trust_from_dict_entry_mixed_and_dict_mapping():
    v = from_dict_entry({"value": BOB, "origins": ["web", "address_book"]})
    assert v.origins == frozenset({"web", "address_book"})
    assert v.trusted is True

    with pytest.raises(ModuleError) as exc:
        from_dict_entry({"value": "x", "origins": set()})
    assert exc.value.module == "policy.trust" and exc.value.code == "bad_origin"


def test_trust_from_literal():
    v = from_literal("42")
    assert v == Value(value="42", origins=frozenset({"planner"}), trusted=True)
    assert source_label(v) == "built into the app"


def test_trust_from_tool_result_propagation():
    trusted_spec = ToolSpec(name="check_registry", description="ok", exec_class="read", output_trusted=True)
    untrusted_spec = ToolSpec(name="ens_resolve", description="no", exec_class="read", output_trusted=False)

    u_in = from_dict_entry(_Entry(value="bob", origins={"user"}))
    w_in = from_dict_entry(_Entry(value="10", origins={"web"}))

    # output_trusted=True + all trusted inputs -> trusted
    res_ok = ToolResult(tool="check_registry", value=BOB, origins={"address_book"})
    v_ok = from_tool_result(res_ok, trusted_spec, [u_in])
    assert v_ok.trusted is True
    assert v_ok.origins == frozenset({"address_book", "user"})

    # output_trusted=True + one untrusted input -> untrusted, mixed origins
    v_mixed = from_tool_result(res_ok, trusted_spec, [u_in, w_in])
    assert v_mixed.trusted is False
    assert v_mixed.origins == frozenset({"address_book", "user", "web"})

    # output_trusted=False + all trusted inputs -> untrusted
    res_ens = ToolResult(tool="ens_resolve", value=BOB, origins={"ens"})
    v_ens = from_tool_result(res_ens, untrusted_spec, [u_in])
    assert v_ens.trusted is False
    assert v_ens.origins == frozenset({"ens", "user"})


def test_trust_source_labels():
    expected = {
        "user": "typed by you",
        "paste": "pasted by you",
        "address_book": "from your address book",
        "doc": "from document",
        "web": "from a web page",
        "ens": "from an ENS lookup",
        "chain": "read from the chain",
    }
    assert set(expected) | {"planner"} == ALLOWED_ORIGINS
    assert "paste" in ALLOWED_ORIGINS
    for origin, phrase in expected.items():
        assert (
            source_label(Value(value="x", origins=frozenset({origin}), trusted=origin in {"user", "paste", "address_book"}))
            == phrase
        )

    combined = Value(value="x", origins=frozenset({"chain", "user", "paste", "web"}), trusted=True)
    assert source_label(combined) == "typed by you, pasted by you, from a web page, read from the chain"

    with pytest.raises(ModuleError) as exc:
        source_label(Value(value="x", origins=frozenset(), trusted=False))
    assert exc.value.module == "policy.trust" and exc.value.code == "bad_origin"


# --- caps.py ---

def _policy_with_caps() -> PolicyConfig:
    return PolicyConfig(
        caps={
            "USDC": TokenCap(per_request=Decimal("100"), per_recipient=Decimal("60")),
            "ETH": TokenCap(per_request=Decimal("2"), per_recipient=Decimal("1.5")),
        },
        auto_approve_limit={"USDC": Decimal("25")},
    )


def test_caps_no_cap_set():
    ledger = CapLedger(_policy_with_caps())
    with pytest.raises(ModuleError) as exc:
        ledger.check("DAI", Decimal("1"), BOB)
    assert exc.value.module == "policy.caps" and exc.value.code == "no_cap_set"


def test_caps_check_does_not_mutate_commit_does():
    ledger = CapLedger(_policy_with_caps())
    ledger.check("usdc", Decimal("50"), BOB)
    ledger.check("USDC", Decimal("50"), BOB)  # still 0 committed, so passes again

    ledger.commit("USDC", Decimal("50"), BOB)
    # case-insensitive recipient check: 50 + 15 = 65 > per_recipient (60)
    with pytest.raises(ModuleError) as exc_rec:
        ledger.check("USDC", Decimal("15"), BOB.lower())
    assert exc_rec.value.module == "policy.caps" and exc_rec.value.code == "over_recipient_cap"

    # different recipient 60 is within per_recipient (60) but 50 + 60 = 110 > per_request (100)
    with pytest.raises(ModuleError) as exc_req:
        ledger.check("USDC", Decimal("60"), CAROL)
    assert exc_req.value.module == "policy.caps" and exc_req.value.code == "over_request_cap"

    # 50 to Carol passes (50 <= 60 recipient, 50+50=100 <= 100 request)
    ledger.check("USDC", Decimal("50"), CAROL)
    ledger.commit("USDC", Decimal("50"), CAROL)

    with pytest.raises(ModuleError) as exc_after:
        ledger.check("USDC", Decimal("0.01"), CAROL)
    assert exc_after.value.code == "over_request_cap"


def test_spend_of_all_five_tools_and_unknown(monkeypatch: pytest.MonkeyPatch):
    import access_layer.policy._verify as _verify_mod

    monkeypatch.setattr(_verify_mod, "_clock", lambda: 100.0)
    sr_send = SignRequest(
        kind="transaction",
        chain_id=1,
        summary="send",
        tx={
            "to": USDC,
            "value": "0x0",
            "data": SELECTORS["transfer(address,uint256)"] + enc_address(BOB) + enc_uint(12_500_000),
        },
        display={"action": "send", "token": "USDC", "amount": "12.5", "recipient": BOB},
    )
    assert spend_of("send", {"to": BOB, "amount": "12.5", "token": "usdc"}, sr_send) == (
        "USDC",
        Decimal("12.5"),
        BOB,
    )

    sr_swap = SignRequest(
        kind="transaction",
        chain_id=1,
        summary="swap",
        tx={
            "to": ROUTER,
            "value": "0x0",
            "data": (
                SELECTORS["swapExactTokensForETH(uint256,uint256,address[],address,uint256)"]
                + enc_uint(40_000_000)
                + enc_uint(10**16)
                + enc_uint(0xa0)
                + enc_address(ACCOUNT)
                + enc_uint(1000)  # deadline within the swap window of the fixed clock (100)
                + enc_address_array([USDC, WETH])
            ),
        },
        display={"action": "swap", "from_token": "USDC", "to_token": "ETH", "amount_in": "40", "router": ROUTER},
    )
    assert spend_of("swap", {"from": "usdc", "to": "eth", "amount": "40"}, sr_swap) == (
        "USDC",
        Decimal("40"),
        ROUTER,
    )

    sr_swap_send = SignRequest(
        kind="transaction",
        chain_id=1,
        summary="swap_and_send",
        tx={
            "to": ROUTER,
            "value": hex(75 * 10**16),
            "data": (
                SELECTORS["swapExactETHForTokens(uint256,address[],address,uint256)"]
                + enc_uint(1000 * 10**18)
                + enc_uint(0x80)
                + enc_address(CAROL)
                + enc_uint(1000)  # deadline within the swap window of the fixed clock (100)
                + enc_address_array([WETH, DAI])
            ),
        },
        display={
            "action": "swap_and_send",
            "from_token": "ETH",
            "to_token": "DAI",
            "amount_in": "0.75",
            "recipient": CAROL,
            "router": ROUTER,
        },
    )
    assert spend_of(
        "swap_and_send",
        {"from": "eth", "to": "dai", "amount": "0.75", "to_address": CAROL},
        sr_swap_send,
    ) == ("ETH", Decimal("0.75"), CAROL)

    sr_approve = SignRequest(
        kind="transaction",
        chain_id=1,
        summary="approve",
        tx={
            "to": USDC,
            "value": "0x0",
            "data": SELECTORS["approve(address,uint256)"] + enc_address(ROUTER) + enc_uint(100_000_000),
        },
        display={"action": "approve", "token": "USDC", "spender": ROUTER, "amount": "100"},
    )
    assert spend_of("approve", {"token": "usdc", "spender": "uniswap_v2_router", "amount": "100"}, sr_approve) == (
        "USDC",
        Decimal("100"),
        ROUTER,
    )

    _permit_types = {
        "EIP712Domain": [
            {"name": "name", "type": "string"},
            {"name": "version", "type": "string"},
            {"name": "chainId", "type": "uint256"},
            {"name": "verifyingContract", "type": "address"},
        ],
        "Permit": [
            {"name": "owner", "type": "address"},
            {"name": "spender", "type": "address"},
            {"name": "value", "type": "uint256"},
            {"name": "nonce", "type": "uint256"},
            {"name": "deadline", "type": "uint256"},
        ],
    }
    sr_permit = SignRequest(
        kind="typed_data",
        chain_id=1,
        summary="permit",
        typed_data={
            "domain": {"name": "USD Coin", "version": "2", "chainId": 1, "verifyingContract": USDC},
            "types": _permit_types,
            "primaryType": "Permit",
            "message": {
                "owner": ACCOUNT,
                "spender": ROUTER,
                "value": "25000000",
                "nonce": "0",
                "deadline": "123",
            },
        },
        display={"action": "permit", "token": "USDC", "spender": ROUTER, "amount": "25"},
    )
    assert spend_of("permit", {"token": "usdc", "spender": "uniswap_v2_router", "amount": "25"}, sr_permit) == (
        "USDC",
        Decimal("25"),
        ROUTER,
    )

    with pytest.raises(ModuleError) as exc:
        spend_of("delegatecall", {}, None)
    assert exc.value.module == "policy.caps" and exc.value.code == "unknown_sign_tool"


# --- auto_approve.py ---

def _send_args(to_val: Value, amount_val: Value | None = None, token_val: Value | None = None) -> dict[str, Value]:
    return {
        "to": to_val,
        "amount": amount_val or Value(value="10", origins=frozenset({"user"}), trusted=True),
        "token": token_val or Value(value="USDC", origins=frozenset({"user"}), trusted=True),
    }


def test_auto_approve_passing_and_cumulative_limit():
    approver = AutoApprover(_policy_with_caps())
    args = _send_args(Value(value=BOB, origins=frozenset({"address_book"}), trusted=True))

    ok, reason = approver.eligible("send", args, "usdc", Decimal("15"))
    assert ok is True and reason == ""
    approver.commit("USDC", Decimal("15"))

    ok2, reason2 = approver.eligible("send", args, "USDC", Decimal("10"))
    assert ok2 is True and reason2 == ""
    approver.commit("USDC", Decimal("10"))

    # Cumulative 15 + 10 + 1 = 26 > 25
    ok3, reason3 = approver.eligible("send", args, "USDC", Decimal("1"))
    assert ok3 is False and reason3 == (
        "Over your no-click limit: limit 25 USDC, already sent this session 25, this step 1, over by 1."
    )


def test_auto_approve_failing_rules():
    approver = AutoApprover(_policy_with_caps())
    addr_book_to = Value(value=BOB, origins=frozenset({"address_book"}), trusted=True)

    # Rule 1 (FIX33): swap is eligible when args have allowed origins and are under limit
    ok1, r1 = approver.eligible("swap", {"from": _u("USDC"), "to": _u("ETH"), "amount": _u("5")}, "USDC", Decimal("5"))
    assert ok1 is True and r1 == ""

    # Rule 2a (FIX33): typed raw address (user origin) is allowed straight through
    ok2a, r2a = approver.eligible(
        "send",
        _send_args(Value(value=BOB, origins=frozenset({"user"}), trusted=True)),
        "USDC",
        Decimal("5"),
    )
    assert ok2a is True and r2a == ""

    # Rule 2b (FIX33): typed contact resolved via address book ({"address_book", "user"}) is allowed
    ok2b, r2b = approver.eligible(
        "send",
        _send_args(Value(value=BOB, origins=frozenset({"address_book", "user"}), trusted=True)),
        "USDC",
        Decimal("5"),
    )
    assert ok2b is True and r2b == ""

    # Rule 3: untrusted argument (e.g. amount from web)
    ok3, r3 = approver.eligible(
        "send",
        _send_args(addr_book_to, amount_val=Value(value="5", origins=frozenset({"web"}), trusted=False)),
        "USDC",
        Decimal("5"),
    )
    assert ok3 is False and "web" in r3

    # Rule 4: no auto-approve limit for token
    ok4, r4 = approver.eligible("send", _send_args(addr_book_to), "ETH", Decimal("0.1"))
    assert ok4 is False and "no no-click limit" in r4

    # Rule 5: single amount over limit
    ok5, r5 = approver.eligible("send", _send_args(addr_book_to), "USDC", Decimal("26"))
    assert ok5 is False and r5.startswith("Over your no-click limit:")


# --- summaries.py ---

def test_summaries_all_five_tools_and_full_addresses(monkeypatch: pytest.MonkeyPatch):
    import access_layer.policy._verify as _verify_mod

    monkeypatch.setattr(_verify_mod, "_clock", lambda: 1_899_999_000.0)
    u_tok = Value(value="USDC", origins=frozenset({"user"}), trusted=True)
    u_amt = Value(value="10", origins=frozenset({"user"}), trusted=True)
    ab_to = Value(value=BOB, origins=frozenset({"address_book"}), trusted=True)

    s_send = summarize(
        "send",
        {"to": ab_to, "amount": u_amt, "token": u_tok},
        SignRequest(
            kind="transaction",
            chain_id=1,
            summary="send",
            tx={
                "to": USDC,
                "value": "0x0",
                "data": SELECTORS["transfer(address,uint256)"] + enc_address(BOB) + enc_uint(10_000_000),
            },
            display={"recipient": BOB, "amount": "10", "token": "USDC", "token_address": USDC},
        ),
    )
    assert set(s_send) == {"title", "lines", "sources", "authorises"}
    assert s_send["sources"] == {
        "to": "from your address book",
        "amount": "typed by you",
        "token": "typed by you",
    }
    joined = "\n".join(s_send["lines"])
    assert BOB in joined and USDC in joined
    assert "..." not in joined and "..." not in s_send["authorises"]
    assert "UNTRUSTED" not in joined

    s_swap = summarize(
        "swap",
        {"from": u_tok, "to": Value(value="ETH", origins=frozenset({"user"}), trusted=True), "amount": u_amt},
        SignRequest(
            kind="transaction",
            chain_id=1,
            summary="swap",
            tx={
                "to": ROUTER,
                "value": "0x0",
                "data": (
                    SELECTORS["swapExactTokensForETH(uint256,uint256,address[],address,uint256)"]
                    + enc_uint(10_000_000)
                    + enc_uint(5 * 10**15)
                    + enc_uint(0xa0)
                    + enc_address(ACCOUNT)
                    + enc_uint(1900000000)
                    + enc_address_array([USDC, WETH])
                ),
            },
            display={
                "from_token": "USDC",
                "to_token": "ETH",
                "amount_in": "10",
                "min_amount_out": "0.005",
                "router": ROUTER,
                "recipient": ACCOUNT,
            },
        ),
    )
    assert ROUTER in "\n".join(s_swap["lines"]) and ACCOUNT in s_swap["authorises"]

    s_swap_send = summarize(
        "swap_and_send",
        {
            "from": u_tok,
            "to": Value(value="DAI", origins=frozenset({"user"}), trusted=True),
            "amount": u_amt,
            "to_address": ab_to,
        },
        SignRequest(
            kind="transaction",
            chain_id=1,
            summary="swap_and_send",
            tx={
                "to": ROUTER,
                "value": "0x0",
                "data": (
                    SELECTORS["swapExactTokensForTokens(uint256,uint256,address[],address,uint256)"]
                    + enc_uint(10_000_000)
                    + enc_uint(99 * 10**17)
                    + enc_uint(0xa0)
                    + enc_address(BOB)
                    + enc_uint(1900000000)
                    + enc_address_array([USDC, WETH, DAI])
                ),
            },
            display={
                "from_token": "USDC",
                "to_token": "DAI",
                "amount_in": "10",
                "min_amount_out": "9.9",
                "router": ROUTER,
                "recipient": BOB,
            },
        ),
    )
    assert BOB in "\n".join(s_swap_send["lines"]) and ROUTER in s_swap_send["authorises"]

    u_sp = Value(value=ROUTER, origins=frozenset({"user"}), trusted=True)
    s_approve = summarize(
        "approve",
        {"token": u_tok, "spender": u_sp, "amount": u_amt},
        SignRequest(
            kind="transaction",
            chain_id=1,
            summary="approve",
            tx={
                "to": USDC,
                "value": "0x0",
                "data": SELECTORS["approve(address,uint256)"] + enc_address(ROUTER) + enc_uint(10_000_000),
            },
            display={"token": "USDC", "token_address": USDC, "spender": ROUTER, "amount": "10"},
        ),
    )
    assert "on-chain" in s_approve["authorises"] and "until you change" in s_approve["authorises"]

    s_permit = summarize(
        "permit",
        {"token": u_tok, "spender": u_sp, "amount": u_amt},
        SignRequest(
            kind="typed_data",
            chain_id=1,
            summary="permit",
            typed_data={
                "domain": {"name": "USD Coin", "version": "2", "chainId": 1, "verifyingContract": USDC},
                "types": {
                    "EIP712Domain": [
                        {"name": "name", "type": "string"},
                        {"name": "version", "type": "string"},
                        {"name": "chainId", "type": "uint256"},
                        {"name": "verifyingContract", "type": "address"},
                    ],
                    "Permit": [
                        {"name": "owner", "type": "address"},
                        {"name": "spender", "type": "address"},
                        {"name": "value", "type": "uint256"},
                        {"name": "nonce", "type": "uint256"},
                        {"name": "deadline", "type": "uint256"},
                    ],
                },
                "primaryType": "Permit",
                "message": {
                    "owner": ACCOUNT,
                    "spender": ROUTER,
                    "value": "10000000",
                    "nonce": "0",
                    "deadline": "1900000000",
                },
            },
            display={"token": "USDC", "token_address": USDC, "spender": ROUTER, "amount": "10", "deadline": 1900000000},
        ),
    )
    assert "off-chain" in s_permit["authorises"] and "deadline" in s_permit["authorises"]


def test_summaries_untrusted_marking_and_unknown_tool():
    ens_to = Value(value=BOB, origins=frozenset({"ens"}), trusted=False)
    web_amt = Value(value="10", origins=frozenset({"web"}), trusted=False)
    u_tok = Value(value="USDC", origins=frozenset({"user"}), trusted=True)

    summary = summarize(
        "send",
        {"to": ens_to, "amount": web_amt, "token": u_tok},
        SignRequest(
            kind="transaction",
            chain_id=1,
            summary="send",
            tx={
                "to": USDC,
                "value": "0x0",
                "data": SELECTORS["transfer(address,uint256)"] + enc_address(BOB) + enc_uint(10_000_000),
            },
            display={"recipient": BOB, "amount": "10", "token": "USDC", "token_address": USDC},
        ),
    )
    amt_line = next(line for line in summary["lines"] if line.startswith("Amount:"))
    rec_line = next(line for line in summary["lines"] if line.startswith("Recipient:"))
    assert "UNTRUSTED" in amt_line and "from a web page" in amt_line
    assert "UNTRUSTED" in rec_line and "from an ENS lookup" in rec_line

    with pytest.raises(ModuleError) as exc:
        summarize("unknown_tool", {}, None)
    assert exc.value.module == "policy.summaries" and exc.value.code == "no_template"


# --- receipt.py ---

def _sr_tx(to: str = BOB, value: str = "0x0de0b6b3a7640000", data: str = "0x") -> SignRequest:
    return SignRequest(
        kind="transaction",
        chain_id=1,
        summary="tx",
        tx={"to": to, "value": value, "data": data},
    )


def _rpc_for_tx(tx_obj, receipt_obj) -> FakeRpc:
    def handler(method: str, params: list):
        if method == "eth_getTransactionByHash":
            return tx_obj
        if method == "eth_getTransactionReceipt":
            return receipt_obj
        raise AssertionError(f"unexpected RPC method {method}")

    return FakeRpc(handler)


def test_receipt_verify_mined_passing():
    sr = _sr_tx(to=BOB, value="0x0de0b6b3a7640000", data="0xA9059CBB")
    rpc = _rpc_for_tx(
        {
            "from": ACCOUNT.lower(),
            "to": BOB.lower(),
            "value": "0xde0b6b3a7640000",  # different hex leading-zero padding, same int
            "input": "0xa9059cbb",
        },
        {"status": "0x1"},
    )
    verify_mined(rpc, TX_HASH, sr, ACCOUNT)


def test_receipt_verify_mined_all_error_codes():
    sr_typed = SignRequest(
        kind="typed_data",
        chain_id=1,
        summary="permit",
        typed_data={"domain": {}, "types": {}, "primaryType": "Permit", "message": {}},
    )
    with pytest.raises(ModuleError) as e_typed:
        verify_mined(_rpc_for_tx(None, None), TX_HASH, sr_typed, ACCOUNT)
    assert e_typed.value.module == "policy.receipt" and e_typed.value.code == "not_a_transaction"

    sr = _sr_tx()
    with pytest.raises(ModuleError) as e_missing:
        verify_mined(_rpc_for_tx(None, {"status": "0x1"}), TX_HASH, sr, ACCOUNT)
    assert e_missing.value.code == "not_found"

    base_tx = {"from": ACCOUNT, "to": BOB, "value": "0x0de0b6b3a7640000", "input": "0x"}
    with pytest.raises(ModuleError) as e_rev:
        verify_mined(_rpc_for_tx(base_tx, {"status": "0x0"}), TX_HASH, sr, ACCOUNT)
    assert e_rev.value.code == "reverted"

    with pytest.raises(ModuleError) as e_sender:
        verify_mined(_rpc_for_tx({**base_tx, "from": CAROL}, {"status": "0x1"}), TX_HASH, sr, ACCOUNT)
    assert e_sender.value.code == "wrong_sender"

    with pytest.raises(ModuleError) as e_to:
        verify_mined(_rpc_for_tx({**base_tx, "to": CAROL}, {"status": "0x1"}), TX_HASH, sr, ACCOUNT)
    assert e_to.value.code == "wrong_to"

    with pytest.raises(ModuleError) as e_val:
        verify_mined(_rpc_for_tx({**base_tx, "value": "0x1"}, {"status": "0x1"}), TX_HASH, sr, ACCOUNT)
    assert e_val.value.code == "wrong_value"

    with pytest.raises(ModuleError) as e_data:
        verify_mined(_rpc_for_tx({**base_tx, "input": "0xdeadbeef"}, {"status": "0x1"}), TX_HASH, sr, ACCOUNT)
    assert e_data.value.code == "wrong_data"


# --- allowance.py ---

def _allowance_rpc(raw_allowance: int) -> FakeRpc:
    def handler(method: str, params: list):
        assert method == "eth_call"
        call_obj = params[0]
        assert call_obj["data"].startswith("0xdd62ed3e")
        return "0x" + format(raw_allowance, "064x")

    return FakeRpc(handler)


def test_allowance_current_and_approval_needed():
    rpc_enough = _allowance_rpc(500 * 10**6)
    assert current_allowance(rpc_enough, USDC, ACCOUNT, ROUTER) == 500 * 10**6

    swap_erc20 = ToolResult(
        tool="swap",
        value={},
        meta={
            "needs_allowance": {
                "token": "USDC",
                "token_address": USDC,
                "spender": ROUTER,
                "amount": str(250 * 10**6),
            }
        },
    )
    # Enough allowance -> None
    assert approval_needed(ToolContext(rpc=rpc_enough, chain_id=1, account=ACCOUNT), swap_erc20) is None

    # Too low (even if partial non-zero allowance exists) -> exact swap amount, never more
    rpc_low = _allowance_rpc(100 * 10**6)
    needed = approval_needed(ToolContext(rpc=rpc_low, chain_id=1, account=ACCOUNT), swap_erc20)
    assert needed == {"token": "USDC", "spender": ROUTER, "amount": Decimal("250")}

    # Native token swap (no needs_allowance) -> None, no RPC call
    rpc_fail = FakeRpc(lambda m, p: (_ for _ in ()).throw(AssertionError("should not call rpc")))
    swap_native = ToolResult(tool="swap", value={}, meta={})
    assert approval_needed(ToolContext(rpc=rpc_fail, chain_id=1, account=ACCOUNT), swap_native) is None


@pytest.mark.parametrize(
    "bad_meta",
    [
        {"token": "USDC", "token_address": None, "spender": ROUTER, "amount": "1000000"},
        {"token": "USDC", "spender": ROUTER, "amount": "1000000"},
        {"token": "USDC", "token_address": "0x1234", "spender": ROUTER, "amount": "1000000"},
        {"token": "USDC", "token_address": USDC, "spender": None, "amount": "1000000"},
        {"token": "USDC", "token_address": USDC, "amount": "1000000"},
        {"token": "USDC", "token_address": USDC, "spender": "not-an-addr", "amount": "1000000"},
        {"token": "USDC", "token_address": USDC, "spender": ROUTER},
        {"token": "USDC", "token_address": USDC, "spender": ROUTER, "amount": "0"},
        {"token": "USDC", "token_address": USDC, "spender": ROUTER, "amount": "abc"},
    ],
)
def test_allowance_missing_or_malformed_meta_fails_closed(bad_meta):
    rpc_fail = FakeRpc(lambda m, p: (_ for _ in ()).throw(AssertionError("should not call rpc")))
    swap_res = ToolResult(tool="swap", value={}, meta={"needs_allowance": bad_meta})
    with pytest.raises(ModuleError) as exc:
        approval_needed(ToolContext(rpc=rpc_fail, chain_id=1, account=ACCOUNT), swap_res)
    assert exc.value.module == "policy.allowance" and exc.value.code == "bad_allowance_meta"


def test_allowance_native_token_meta_returns_none_without_rpc():
    rpc_fail = FakeRpc(lambda m, p: (_ for _ in ()).throw(AssertionError("should not call rpc")))
    swap_native = ToolResult(
        tool="swap",
        value={},
        meta={"needs_allowance": {"token": "ETH", "token_address": None, "spender": ROUTER, "amount": "1"}},
    )
    assert approval_needed(ToolContext(rpc=rpc_fail, chain_id=1, account=ACCOUNT), swap_native) is None


def test_f14_spend_of_and_summarize_reject_mismatches():
    raw_send = {"to": BOB, "amount": "10", "token": "USDC"}
    val_send = {
        "to": Value(value=BOB, origins=frozenset({"address_book"}), trusted=True),
        "amount": Value(value="10", origins=frozenset({"user"}), trusted=True),
        "token": Value(value="USDC", origins=frozenset({"user"}), trusted=True),
    }
    valid_send_tx = {
        "to": USDC,
        "value": "0x0",
        "data": SELECTORS["transfer(address,uint256)"] + enc_address(BOB) + enc_uint(10_000_000),
    }

    # Missing display still succeeds using resolved args
    assert spend_of("send", raw_send, SignRequest(kind="transaction", chain_id=1, summary="s", tx=valid_send_tx)) == (
        "USDC",
        Decimal("10"),
        BOB,
    )

    bad_send_requests = [
        None,
        SignRequest(kind="transaction", chain_id=1, summary="s", tx=valid_send_tx, display={"amount": "1"}),
        SignRequest(kind="transaction", chain_id=1, summary="s", tx=valid_send_tx, display={"recipient": CAROL}),
        SignRequest(kind="transaction", chain_id=1, summary="s", tx=valid_send_tx, display={"token": "DAI"}),
        SignRequest(kind="transaction", chain_id=1, summary="s", tx={**valid_send_tx, "to": DAI}),
        SignRequest(kind="transaction", chain_id=1, summary="s", tx={**valid_send_tx, "value": "0x1"}),
        SignRequest(
            kind="transaction",
            chain_id=1,
            summary="s",
            tx={
                **valid_send_tx,
                "data": SELECTORS["transfer(address,uint256)"] + enc_address(CAROL) + enc_uint(10_000_000),
            },
        ),
        SignRequest(
            kind="transaction",
            chain_id=1,
            summary="s",
            tx={
                **valid_send_tx,
                "data": SELECTORS["transfer(address,uint256)"] + enc_address(BOB) + enc_uint(1_000_000),
            },
        ),
    ]
    for bad_sr in bad_send_requests:
        with pytest.raises(ModuleError) as e_cap:
            spend_of("send", raw_send, bad_sr)
        assert e_cap.value.module == "policy.caps" and e_cap.value.code == "request_mismatch"
        with pytest.raises(ModuleError) as e_sum:
            summarize("send", val_send, bad_sr)
        assert e_sum.value.module == "policy.summaries" and e_sum.value.code == "request_mismatch"

    # Protocol-name spender with omitted display["spender"] returns decoded 0x address, never protocol name
    sr_approve_no_disp = SignRequest(
        kind="transaction",
        chain_id=1,
        summary="approve",
        tx={"to": USDC, "value": "0x0", "data": SELECTORS["approve(address,uint256)"] + enc_address(ROUTER) + enc_uint(10_000_000)},
    )
    sym, amt, rec = spend_of("approve", {"token": "USDC", "spender": "uniswap_v2_router", "amount": "10"}, sr_approve_no_disp)
    assert (sym, amt, rec.lower()) == ("USDC", Decimal("10"), ROUTER.lower())

    # Approve address arg mismatch against calldata
    with pytest.raises(ModuleError) as e_app:
        spend_of("approve", {"token": "USDC", "spender": CAROL, "amount": "10"}, sr_approve_no_disp)
    assert e_app.value.code == "request_mismatch"

    # Permit domain / message mismatch
    bad_permit = SignRequest(
        kind="typed_data",
        chain_id=1,
        summary="permit",
        typed_data={
            "domain": {"name": "DAI", "version": "1", "chainId": 1, "verifyingContract": DAI},
            "types": {},
            "primaryType": "Permit",
            "message": {"owner": ACCOUNT, "spender": ROUTER, "value": "10000000", "deadline": "123"},
        },
    )
    with pytest.raises(ModuleError) as e_perm:
        spend_of("permit", {"token": "USDC", "spender": ROUTER, "amount": "10"}, bad_permit)
    assert e_perm.value.code == "request_mismatch"

    # Swap path mismatch and swap_and_send recipient mismatch
    bad_swap = SignRequest(
        kind="transaction",
        chain_id=1,
        summary="swap",
        tx={
            "to": ROUTER,
            "value": "0x0",
            "data": (
                SELECTORS["swapExactTokensForETH(uint256,uint256,address[],address,uint256)"]
                + enc_uint(10_000_000)
                + enc_uint(10**15)
                + enc_uint(0xa0)
                + enc_address(ACCOUNT)
                + enc_uint(1900000000)
                + enc_address_array([DAI, WETH])
            ),
        },
    )
    with pytest.raises(ModuleError) as e_sw:
        spend_of("swap", {"from": "USDC", "to": "ETH", "amount": "10"}, bad_swap)
    assert e_sw.value.code == "request_mismatch"

    bad_sas = SignRequest(
        kind="transaction",
        chain_id=1,
        summary="swap_and_send",
        tx={
            "to": ROUTER,
            "value": "0x0",
            "data": (
                SELECTORS["swapExactTokensForTokens(uint256,uint256,address[],address,uint256)"]
                + enc_uint(10_000_000)
                + enc_uint(9 * 10**18)
                + enc_uint(0xa0)
                + enc_address(CAROL)
                + enc_uint(1900000000)
                + enc_address_array([USDC, WETH, DAI])
            ),
        },
    )
    with pytest.raises(ModuleError) as e_sas:
        spend_of("swap_and_send", {"from": "USDC", "to": "DAI", "amount": "10", "to_address": BOB}, bad_sas)
    assert e_sas.value.code == "request_mismatch"


def test_f7_summarize_plain_decimal_amounts(monkeypatch: pytest.MonkeyPatch):
    import access_layer.policy._verify as _verify_mod

    monkeypatch.setattr(_verify_mod, "_clock", lambda: 1_899_999_000.0)  # swap deadline window
    u = lambda v: Value(value=v, origins=frozenset({"user"}), trusted=True)

    s_dust = summarize(
        "send",
        {"to": u(BOB), "amount": u("0.0000001"), "token": u("ETH")},
        SignRequest(
            kind="transaction",
            chain_id=1,
            summary="Send 0.0000001 ETH",
            tx={"to": BOB, "value": hex(100_000_000_000), "data": "0x"},
            display={"recipient": BOB, "amount": "0.0000001", "token": "ETH", "token_address": None},
        ),
    )
    assert "0.0000001 ETH" in s_dust["title"]
    assert "0.0000001 ETH" in "\n".join(s_dust["lines"])
    assert "0.0000001 ETH" in s_dust["authorises"]
    assert "1e-7" not in s_dust["title"].lower() and "1e-7" not in "\n".join(s_dust["lines"]).lower()

    s_trim = summarize(
        "send",
        {"to": u(BOB), "amount": u("10.5000"), "token": u("USDC")},
        SignRequest(
            kind="transaction",
            chain_id=1,
            summary="Send 10.5 USDC",
            tx={
                "to": USDC,
                "value": "0x0",
                "data": SELECTORS["transfer(address,uint256)"] + enc_address(BOB) + enc_uint(10_500_000),
            },
            display={"recipient": BOB, "amount": "10.5", "token": "USDC", "token_address": USDC},
        ),
    )
    assert s_trim["title"] == "Send 10.5 USDC"

    s_big = summarize(
        "swap",
        {"from": u("ETH"), "to": u("USDC"), "amount": u(Decimal("1E+10"))},
        SignRequest(
            kind="transaction",
            chain_id=1,
            summary="Swap 10000000000 ETH",
            tx={
                "to": ROUTER,
                "value": hex(10**28),
                "data": (
                    SELECTORS["swapExactETHForTokens(uint256,address[],address,uint256)"]
                    + enc_uint(1_000_000)
                    + enc_uint(0x80)
                    + enc_address(ACCOUNT)
                    + enc_uint(1900000000)
                    + enc_address_array([WETH, USDC])
                ),
            },
            display={
                "from_token": "ETH",
                "to_token": "USDC",
                "amount_in": "10000000000",
                "min_amount_out": "1",
                "router": ROUTER,
                "recipient": ACCOUNT,
            },
        ),
    )
    assert "10000000000 ETH" in s_big["title"]
    assert "1e+10" not in "\n".join(s_big["lines"]).lower()


# --- WP8: new sign tools, amount_sum, auto-approve origins, receipt ---

def _tool_rpc(erc20_allowance: int = 10**12, permit2_nonce: int = 3) -> FakeRpc:
    def handler(method: str, params: list):
        if method == "eth_getCode":
            return "0x6000"
        if method == "eth_call":
            data = (params[0].get("data") or "").lower()
            if data.startswith(SELECTORS["allowance(address,address)"]):
                return "0x" + enc_uint(erc20_allowance)
            if data.startswith(SELECTORS["allowance(address,address,address)"]):
                return "0x" + enc_uint(0) + enc_uint(0) + enc_uint(permit2_nonce)
            if data.startswith(SELECTORS["nonces(address)"]):
                return "0x" + enc_uint(7)
        raise AssertionError(f"unexpected RPC {method}: {params}")

    return FakeRpc(handler)


def _u(val: object) -> Value:
    return Value(value=val, origins=frozenset({"user"}), trusted=True)


def test_wp8_transferfrom_verify_summary_and_caps():
    rpc = _tool_rpc(erc20_allowance=100 * 10**6)
    ctx = ToolContext(rpc=rpc, chain_id=1, account=ACCOUNT)

    # 1) Third-party destination: charges full amount to `to`
    res_third = TOOLS.get("transferfrom").run(
        {"token": "USDC", "from": BOB, "to": CAROL, "amount": "25"}, ctx
    )
    sr_third = res_third.sign_request
    assert spend_of("transferfrom", {"token": "usdc", "from": BOB, "to": CAROL, "amount": "25"}, sr_third) == (
        "USDC",
        Decimal("25"),
        CAROL,
    )
    s_third = summarize(
        "transferfrom",
        {"token": _u("USDC"), "from": _u(BOB), "to": _u(CAROL), "amount": _u("25")},
        sr_third,
    )
    assert s_third["title"] == f"Pull 25 USDC from {BOB}"
    joined_third = "\n".join(s_third["lines"])
    assert USDC in joined_third and BOB in joined_third and CAROL in joined_third and "25 USDC" in joined_third
    assert s_third["authorises"] == (
        f"This transaction moves 25 USDC out of {BOB}'s wallet to {CAROL}, "
        f"using an allowance {BOB} gave you."
    )

    ledger = CapLedger(_policy_with_caps())
    sym, amt, rec = spend_of("transferfrom", {"token": "USDC", "from": BOB, "to": CAROL, "amount": "25"}, sr_third)
    ledger.commit(sym, amt, rec)
    assert ledger._by_token["USDC"] == Decimal("25")
    assert ledger._by_recipient[("USDC", CAROL.lower())] == Decimal("25")

    # 2) Destination 'me' (connected account): charges 0 even on uncapped token, shows "your account"
    rpc_dai = _tool_rpc(erc20_allowance=50 * 10**18)
    ctx_dai = ToolContext(rpc=rpc_dai, chain_id=1, account=ACCOUNT)
    res_me = TOOLS.get("transferfrom").run(
        {"token": "DAI", "from": BOB, "to": "me", "amount": "10"}, ctx_dai
    )
    sr_me = res_me.sign_request
    sym_me, amt_me, rec_me = spend_of(
        "transferfrom", {"token": "DAI", "from": BOB, "to": "me", "amount": "10"}, sr_me, account=ACCOUNT
    )
    assert (sym_me, amt_me, rec_me.lower()) == ("DAI", Decimal("0"), ACCOUNT.lower())
    ledger.check(sym_me, amt_me, rec_me)
    ledger.commit(sym_me, amt_me, rec_me)  # uncapped DAI passes with 0

    s_me = summarize(
        "transferfrom",
        {"token": _u("DAI"), "from": _u(BOB), "to": _u("me"), "amount": _u("10")},
        sr_me,
        account=ACCOUNT,
    )
    assert s_me["title"] == f"Pull 10 DAI from {BOB}"
    to_line = next(line for line in s_me["lines"] if line.startswith("To:"))
    assert "your account" in to_line and ACCOUNT in to_line
    assert "your account" in s_me["authorises"] and f"out of {BOB}'s wallet" in s_me["authorises"]

    # 3) Mismatches fail with request_mismatch
    for bad_args in [
        {"token": "DAI", "from": BOB, "to": CAROL, "amount": "25"},
        {"token": "USDC", "from": ACCOUNT, "to": CAROL, "amount": "25"},
        {"token": "USDC", "from": BOB, "to": ACCOUNT, "amount": "25"},
        {"token": "USDC", "from": BOB, "to": CAROL, "amount": "10"},
    ]:
        with pytest.raises(ModuleError) as exc:
            spend_of("transferfrom", bad_args, sr_third)
        assert exc.value.code == "request_mismatch"

    bad_val_sr = sr_third.model_copy(update={"tx": {**sr_third.tx, "value": "0x1"}})
    with pytest.raises(ModuleError) as exc_val:
        spend_of("transferfrom", {"token": "USDC", "from": BOB, "to": CAROL, "amount": "25"}, bad_val_sr)
    assert exc_val.value.code == "request_mismatch"


def test_wp8_revoke_allowance_verify_summary_and_uncapped_zero_exception():
    ctx = ToolContext(chain_id=1, account=ACCOUNT)
    res = TOOLS.get("revoke_allowance").run({"token": "DAI", "spender": "uniswap"}, ctx)
    sr = res.sign_request

    sym, amt, rec = spend_of("revoke_allowance", {"token": "dai", "spender": "uniswap"}, sr)
    assert (sym, amt, rec.lower()) == ("DAI", Decimal("0"), ROUTER.lower())

    # Allowed on uncapped token DAI
    ledger = CapLedger(_policy_with_caps())
    ledger.check(sym, amt, rec)
    ledger.commit(sym, amt, rec)

    # Negative amount still rejected by CapLedger
    with pytest.raises(ModuleError) as exc_neg:
        ledger.check("DAI", Decimal("-1"), rec)
    assert exc_neg.value.module == "policy.caps" and exc_neg.value.code == "bad_amount"

    s = summarize("revoke_allowance", {"token": _u("DAI"), "spender": _u("uniswap")}, sr)
    assert s["title"] == "Revoke DAI allowance"
    joined = "\n".join(s["lines"])
    assert DAI in joined and ROUTER in joined and "[uniswap]" in joined and "Chain ID: 1" in joined
    assert s["authorises"] == (
        f"This transaction sets {ROUTER}'s allowance for your DAI to zero. It cannot move funds."
    )

    # Non-zero calldata amount rejected
    nonzero_sr = sr.model_copy(
        update={
            "tx": {
                **sr.tx,
                "data": SELECTORS["approve(address,uint256)"] + enc_address(ROUTER) + enc_uint(1),
            }
        }
    )
    with pytest.raises(ModuleError) as exc_nz:
        spend_of("revoke_allowance", {"token": "DAI", "spender": "uniswap"}, nonzero_sr)
    assert exc_nz.value.code == "request_mismatch"

    # Mismatched token or spender rejected
    for bad_args in [
        {"token": "USDC", "spender": "uniswap"},
        {"token": "DAI", "spender": CAROL},
    ]:
        with pytest.raises(ModuleError) as exc_m:
            spend_of("revoke_allowance", bad_args, sr)
        assert exc_m.value.code == "request_mismatch"


def test_wp8_approve_permit2_verify_summary_and_caps():
    ctx = ToolContext(chain_id=1, account=ACCOUNT)
    res = TOOLS.get("approve_permit2").run({"token": "USDC", "amount": "40"}, ctx)
    sr = res.sign_request

    sym, amt, rec = spend_of("approve_permit2", {"token": "usdc", "amount": "40"}, sr)
    assert (sym, amt, rec.lower()) == ("USDC", Decimal("40"), PERMIT2.lower())

    ledger = CapLedger(_policy_with_caps())
    ledger.commit(sym, amt, rec)
    assert ledger._by_token["USDC"] == Decimal("40")
    assert ledger._by_recipient[("USDC", PERMIT2.lower())] == Decimal("40")

    s = summarize("approve_permit2", {"token": _u("USDC"), "amount": _u("40")}, sr)
    assert s["title"] == "Approve 40 USDC to Permit2"
    joined = "\n".join(s["lines"])
    assert USDC in joined and PERMIT2 in joined and "40 USDC" in joined
    assert s["authorises"] == (
        "This on-chain transaction lets the Permit2 contract move up to 40 USDC. "
        "Nothing can use it until you also give a specific spender a Permit2 allowance "
        "(a Permit2 permit signature or a Permit2 allowance transaction)."
    )

    # Wrong token, wrong amount, or non-PERMIT2 spender in calldata rejected
    for bad_args in [{"token": "DAI", "amount": "40"}, {"token": "USDC", "amount": "41"}]:
        with pytest.raises(ModuleError) as exc_arg:
            spend_of("approve_permit2", bad_args, sr)
        assert exc_arg.value.code == "request_mismatch"

    wrong_spender_sr = sr.model_copy(
        update={
            "tx": {
                **sr.tx,
                "data": SELECTORS["approve(address,uint256)"] + enc_address(CAROL) + enc_uint(40_000_000),
            }
        }
    )
    with pytest.raises(ModuleError) as exc_sp:
        spend_of("approve_permit2", {"token": "USDC", "amount": "40"}, wrong_spender_sr)
    assert exc_sp.value.code == "request_mismatch"


def test_wp8_sign_permit2_permit_verify_summary_caps_and_deadlines(monkeypatch):
    fixed_now = 1_700_000_000
    monkeypatch.setattr("access_layer.policy._verify._clock", lambda: fixed_now)

    rpc = _tool_rpc(permit2_nonce=5)
    ctx = ToolContext(rpc=rpc, chain_id=1, account=ACCOUNT, config={"deadline_ts": fixed_now + 1800})
    res = TOOLS.get("sign_permit2_permit").run(
        {"token": "USDC", "spender": "uniswap", "amount": "30"}, ctx
    )
    sr = res.sign_request

    sym, amt, rec = spend_of("sign_permit2_permit", {"token": "usdc", "spender": "uniswap", "amount": "30"}, sr)
    assert (sym, amt, rec.lower()) == ("USDC", Decimal("30"), ROUTER.lower())

    ledger = CapLedger(_policy_with_caps())
    ledger.commit(sym, amt, rec)
    assert ledger._by_token["USDC"] == Decimal("30")
    assert ledger._by_recipient[("USDC", ROUTER.lower())] == Decimal("30")

    s = summarize(
        "sign_permit2_permit",
        {"token": _u("USDC"), "spender": _u("uniswap"), "amount": _u("30")},
        sr,
    )
    assert s["title"] == "Permit2 permit: 30 USDC"
    joined = "\n".join(s["lines"])
    assert USDC in joined and ROUTER in joined and "[uniswap]" in joined
    assert f"Expiration: {fixed_now + 1800}" in joined
    assert s["authorises"] == (
        f"This off-chain signature lets {ROUTER} move up to 30 USDC through Permit2 until {fixed_now + 1800}."
    )

    # Mismatched args fail
    for bad_args in [
        {"token": "DAI", "spender": "uniswap", "amount": "30"},
        {"token": "USDC", "spender": CAROL, "amount": "30"},
        {"token": "USDC", "spender": "uniswap", "amount": "31"},
    ]:
        with pytest.raises(ModuleError) as exc_arg:
            spend_of("sign_permit2_permit", bad_args, sr)
        assert exc_arg.value.code == "request_mismatch"

    # Wrong verifyingContract, wrong chainId, wrong domain.name, expiration != sigDeadline
    td = sr.typed_data
    bad_requests = [
        sr.model_copy(
            update={"typed_data": {**td, "domain": {**td["domain"], "verifyingContract": CAROL}}}
        ),
        sr.model_copy(
            update={"typed_data": {**td, "domain": {**td["domain"], "chainId": 10}}}
        ),
        sr.model_copy(
            update={"typed_data": {**td, "domain": {**td["domain"], "name": "Other"}}}
        ),
        sr.model_copy(
            update={
                "typed_data": {
                    **td,
                    "message": {**td["message"], "sigDeadline": str(fixed_now + 1801)},
                }
            }
        ),
    ]
    for bad_sr in bad_requests:
        with pytest.raises(ModuleError) as exc_td:
            spend_of("sign_permit2_permit", {"token": "USDC", "spender": "uniswap", "amount": "30"}, bad_sr)
        assert exc_td.value.code == "request_mismatch"

    # Expiration past the technical limit or in the past -> bad_deadline
    for bad_exp in [fixed_now + 2**47 + 1, fixed_now - 1]:
        bad_ctx = ToolContext(rpc=rpc, chain_id=1, account=ACCOUNT, config={"deadline_ts": bad_exp})
        bad_res = TOOLS.get("sign_permit2_permit").run(
            {"token": "USDC", "spender": "uniswap", "amount": "30"}, bad_ctx
        )
        with pytest.raises(ModuleError) as exc_dl:
            spend_of(
                "sign_permit2_permit",
                {"token": "USDC", "spender": "uniswap", "amount": "30"},
                bad_res.sign_request,
            )
        assert exc_dl.value.code == "bad_deadline"


def test_wp8_unlimited_rejected_in_policy(monkeypatch):
    fixed_now = 1_700_000_000
    monkeypatch.setattr("access_layer.policy._verify._clock", lambda: fixed_now)

    # Permit2 2**160 - 1 rejected even when tool allows < 2**160
    rpc = _tool_rpc(permit2_nonce=1)
    ctx = ToolContext(rpc=rpc, chain_id=1, account=ACCOUNT, config={"deadline_ts": fixed_now + 600})
    max_p2_human = str(ctx.tokens.from_base_units(2**160 - 1, ctx.tokens.get("USDC", 1)))
    # the tool itself now rejects this amount, so build a valid request and raise its amount
    with pytest.raises(ModuleError) as exc_tool:
        TOOLS.get("sign_permit2_permit").run(
            {"token": "USDC", "spender": "uniswap", "amount": max_p2_human}, ctx
        )
    assert exc_tool.value.code == "unlimited_rejected"
    res_p2 = TOOLS.get("sign_permit2_permit").run(
        {"token": "USDC", "spender": "uniswap", "amount": "1"}, ctx
    )
    res_p2.sign_request.typed_data["message"]["details"]["amount"] = str(2**160 - 1)
    with pytest.raises(ModuleError) as exc_p2:
        spend_of(
            "sign_permit2_permit",
            {"token": "USDC", "spender": "uniswap", "amount": max_p2_human},
            res_p2.sign_request,
        )
    assert exc_p2.value.code == "unlimited_rejected"

    # ERC-20 >= 2**255 rejected on approve_permit2 and transferfrom
    huge_erc20_human = str(ctx.tokens.from_base_units(2**255, ctx.tokens.get("USDC", 1)))
    sr_ap2 = SignRequest(
        kind="transaction",
        chain_id=1,
        summary="approve_permit2",
        tx={
            "to": USDC,
            "value": "0x0",
            "data": SELECTORS["approve(address,uint256)"] + enc_address(PERMIT2) + enc_uint(2**255),
        },
        display={"action": "approve_permit2", "token": "USDC", "spender": PERMIT2, "amount": huge_erc20_human},
    )
    with pytest.raises(ModuleError) as exc_ap2:
        spend_of("approve_permit2", {"token": "USDC", "amount": huge_erc20_human}, sr_ap2)
    assert exc_ap2.value.code == "unlimited_rejected"

    sr_tf = SignRequest(
        kind="transaction",
        chain_id=1,
        summary="transferfrom",
        tx={
            "to": USDC,
            "value": "0x0",
            "data": SELECTORS["transferFrom(address,address,uint256)"]
            + enc_address(BOB)
            + enc_address(CAROL)
            + enc_uint(2**255),
        },
        display={"action": "transferfrom", "token": "USDC", "from": BOB, "to": CAROL, "amount": huge_erc20_human},
    )
    with pytest.raises(ModuleError) as exc_tf:
        spend_of("transferfrom", {"token": "USDC", "from": BOB, "to": CAROL, "amount": huge_erc20_human}, sr_tf)
    assert exc_tf.value.code == "unlimited_rejected"


def test_wp8_doc_label():
    doc_spec = ToolSpec(name="doc_search", description="read doc", exec_class="read", output_trusted=False)
    doc_in = from_dict_entry({"value": "<doc_1>", "origins": {"doc"}})
    doc_res = ToolResult(
        tool="doc_search",
        value=Decimal("15"),
        origins={"doc"},
        meta={"source": "<doc_1>", "type": "amount"},
    )
    amt_val = from_tool_result(doc_res, doc_spec, [doc_in])
    assert amt_val.meta == {"source": "<doc_1>", "type": "amount"}

    ctx = ToolContext(chain_id=1, account=ACCOUNT)
    sr = TOOLS.get("send").run({"to": BOB, "amount": "15", "token": "USDC"}, ctx).sign_request
    s = summarize(
        "send",
        {
            "to": Value(value=BOB, origins=frozenset({"doc"}), trusted=False),
            "amount": amt_val,
            "token": _u("USDC"),
        },
        sr,
    )
    assert s["sources"]["to"] == "from document"
    assert s["sources"]["amount"] == "from document"
    amt_idx = next(i for i, line in enumerate(s["lines"]) if line.startswith("Amount:"))
    assert "from document" in s["lines"][amt_idx] and "[UNTRUSTED]" in s["lines"][amt_idx]
    assert not any(line.startswith("Sum of:") for line in s["lines"])


def test_wp8_auto_approve_rejects_new_tools_and_untrusted_origins():
    approver = AutoApprover(_policy_with_caps())
    ab_to = Value(value=BOB, origins=frozenset({"address_book"}), trusted=True)

    for tool_name, args in [
        ("transferfrom", {"token": _u("USDC"), "from": _u(BOB), "to": ab_to, "amount": _u("5")}),
        ("revoke_allowance", {"token": _u("USDC"), "spender": _u("uniswap")}),
    ]:
        expected_amt = Decimal("0") if tool_name == "revoke_allowance" else Decimal("5")
        ok, reason = approver.eligible(tool_name, args, "USDC", expected_amt)
        assert ok is True and reason == ""

    # FIX48 C8: allowance-granting Permit2 tools never auto-approve
    for tool_name, args in [
        ("approve_permit2", {"token": _u("USDC"), "amount": _u("5")}),
        ("sign_permit2_permit", {"token": _u("USDC"), "spender": _u("uniswap"), "amount": _u("5")}),
    ]:
        ok, reason = approver.eligible(tool_name, args, "USDC", Decimal("5"))
        assert ok is False and "approval" in reason.lower()

    for origin in ("doc", "web"):
        ok_rec, _ = approver.eligible(
            "send",
            _send_args(Value(value=BOB, origins=frozenset({origin}), trusted=False)),
            "USDC",
            Decimal("5"),
        )
        assert ok_rec is False

        ok_amt, _ = approver.eligible(
            "send",
            _send_args(ab_to, amount_val=Value(value="5", origins=frozenset({origin}), trusted=False)),
            "USDC",
            Decimal("5"),
        )
        assert ok_amt is False


def test_wp8_receipt_verify_mined_accepts_new_tx_tools(monkeypatch):
    fixed_now = 1_700_000_000
    monkeypatch.setattr("access_layer.policy._verify._clock", lambda: fixed_now)

    rpc_tools = _tool_rpc(erc20_allowance=100 * 10**6, permit2_nonce=2)
    ctx = ToolContext(rpc=rpc_tools, chain_id=1, account=ACCOUNT, config={"deadline_ts": fixed_now + 600})

    for sr in [
        TOOLS.get("transferfrom").run({"token": "USDC", "from": BOB, "to": CAROL, "amount": "5"}, ctx).sign_request,
        TOOLS.get("revoke_allowance").run({"token": "USDC", "spender": "uniswap"}, ctx).sign_request,
        TOOLS.get("approve_permit2").run({"token": "USDC", "amount": "5"}, ctx).sign_request,
    ]:
        rpc_mined = _rpc_for_tx(
            {"from": ACCOUNT, "to": sr.tx["to"], "value": sr.tx["value"], "input": sr.tx["data"]},
            {"status": "0x1"},
        )
        verify_mined(rpc_mined, TX_HASH, sr, ACCOUNT)

        rpc_bad_data = _rpc_for_tx(
            {"from": ACCOUNT, "to": sr.tx["to"], "value": sr.tx["value"], "input": "0xdeadbeef"},
            {"status": "0x1"},
        )
        with pytest.raises(ModuleError) as exc:
            verify_mined(rpc_bad_data, TX_HASH, sr, ACCOUNT)
        assert exc.value.code == "wrong_data"

    sr_p2 = TOOLS.get("sign_permit2_permit").run(
        {"token": "USDC", "spender": "uniswap", "amount": "5"}, ctx
    ).sign_request
    with pytest.raises(ModuleError) as exc_td:
        verify_mined(_rpc_for_tx(None, None), TX_HASH, sr_p2, ACCOUNT)
    assert exc_td.value.code == "not_a_transaction"


def test_fix2_transferfrom_to_me_requires_and_verifies_account():
    rpc = _tool_rpc(erc20_allowance=100 * 10**18)
    ctx = ToolContext(rpc=rpc, chain_id=1, account=ACCOUNT)
    sr_me = TOOLS.get("transferfrom").run(
        {"token": "DAI", "from": BOB, "to": "me", "amount": "10"}, ctx
    ).sign_request

    # Missing account fails closed with missing_account
    with pytest.raises(ModuleError) as e_spend_miss:
        spend_of("transferfrom", {"token": "DAI", "from": BOB, "to": "me", "amount": "10"}, sr_me)
    assert e_spend_miss.value.module == "policy.caps" and e_spend_miss.value.code == "missing_account"

    with pytest.raises(ModuleError) as e_sum_miss:
        summarize(
            "transferfrom",
            {"token": _u("DAI"), "from": _u(BOB), "to": _u("me"), "amount": _u("10")},
            sr_me,
        )
    assert e_sum_miss.value.module == "policy.summaries" and e_sum_miss.value.code == "missing_account"

    # Mismatched account fails with request_mismatch
    with pytest.raises(ModuleError) as e_spend_bad:
        spend_of(
            "transferfrom",
            {"token": "DAI", "from": BOB, "to": "me", "amount": "10"},
            sr_me,
            account=CAROL,
        )
    assert e_spend_bad.value.module == "policy.caps" and e_spend_bad.value.code == "request_mismatch"

    with pytest.raises(ModuleError) as e_sum_bad:
        summarize(
            "transferfrom",
            {"token": _u("DAI"), "from": _u(BOB), "to": _u("me"), "amount": _u("10")},
            sr_me,
            account=CAROL,
        )
    assert e_sum_bad.value.module == "policy.summaries" and e_sum_bad.value.code == "request_mismatch"

    # Other tools continue working without account
    sr_send = TOOLS.get("send").run({"to": BOB, "amount": "1", "token": "USDC"}, ctx).sign_request
    assert spend_of("send", {"to": BOB, "amount": "1", "token": "USDC"}, sr_send) == ("USDC", Decimal("1"), BOB)


def test_fix7a_math_does_not_propagate_amount_sum_metadata():
    doc_spec = ToolSpec(name="doc_search", description="", exec_class="read", output_trusted=False)
    doc_res = ToolResult(
        tool="doc_search",
        value=Decimal("15"),
        trusted=False,
        origins={"doc"},
        meta={"source": "<doc_1>", "type": "amount"},
    )
    doc_val = from_tool_result(doc_res, doc_spec, [])
    assert doc_val.meta == {"source": "<doc_1>", "type": "amount"}

    math_spec = TOOLS.get("math").spec
    id_res = ToolResult(tool="math", value=Decimal("15"), trusted=True, meta={"mode": "math"})
    id_val = from_tool_result(id_res, math_spec, [doc_val])
    assert id_val.trusted is False and id_val.origins == {"doc"}
    assert "items" not in id_val.meta
    assert "derived_from_sum" not in id_val.meta

    mul_res = ToolResult(tool="math", value=Decimal("30"), trusted=True, meta={"mode": "math"})
    mul_val = from_tool_result(mul_res, math_spec, [doc_val, Value(value="2", origins={"user"}, trusted=True)])
    assert mul_val.trusted is False and mul_val.origins == {"doc", "user"}
    assert "items" not in mul_val.meta
    assert "derived_from_sum" not in mul_val.meta

    sr = SignRequest(
        kind="transaction",
        chain_id=1,
        summary="send",
        tx={"to": USDC, "value": "0x0", "data": SELECTORS["transfer(address,uint256)"] + enc_address(BOB) + enc_uint(30_000_000)},
        display={"recipient": BOB, "amount": "30", "token": "USDC", "token_address": USDC},
    )
    summary = summarize(
        "send",
        {
            "to": Value(value=BOB, origins={"address_book"}, trusted=True),
            "amount": mul_val,
            "token": Value(value="USDC", origins={"user"}, trusted=True),
        },
        sr,
    )
    joined = "\n".join(summary["lines"])
    assert "Derived from a sum" not in joined
    assert "Sum of:" not in joined


def test_fix3a_custom_token_list_in_spend_of_and_summarize():
    from access_layer.core import Token, TokenList

    arb_addr = "0x912CE59144191C1204E64559FE8253a0e49E6548"
    custom = TokenList([Token(symbol="ARB", chain_id=1, address=arb_addr, decimals=18)])
    sr_send = SignRequest(
        kind="transaction",
        chain_id=1,
        summary="send",
        tx={"to": arb_addr, "value": "0x0", "data": SELECTORS["transfer(address,uint256)"] + enc_address(BOB) + enc_uint(5 * 10**18)},
        display={"recipient": BOB, "amount": "5", "token": "ARB", "token_address": arb_addr},
    )

    with pytest.raises(ModuleError):
        spend_of("send", {"to": BOB, "amount": "5", "token": "ARB"}, sr_send)

    assert spend_of("send", {"to": BOB, "amount": "5", "token": "ARB"}, sr_send, tokens=custom) == (
        "ARB",
        Decimal("5"),
        BOB,
    )
    s = summarize(
        "send",
        {
            "to": Value(value=BOB, origins={"user"}, trusted=True),
            "amount": Value(value="5", origins={"user"}, trusted=True),
            "token": Value(value="ARB", origins={"user"}, trusted=True),
        },
        sr_send,
        tokens=custom,
    )
    assert arb_addr in "\n".join(s["lines"])


def test_fix3a_transferfrom_same_from_to_and_explicit_to_self():
    rpc = _tool_rpc(erc20_allowance=100 * 10**18)
    ctx_bob = ToolContext(rpc=rpc, chain_id=1, account=ACCOUNT)
    sr_explicit_self = TOOLS.get("transferfrom").run(
        {"token": "DAI", "from": BOB, "to": ACCOUNT.lower(), "amount": "10"}, ctx_bob
    ).sign_request

    # Resolved to == account (even when not literal 'me') charges zero cap & says your account
    assert spend_of(
        "transferfrom",
        {"token": "DAI", "from": BOB, "to": ACCOUNT, "amount": "10"},
        sr_explicit_self,
        account=ACCOUNT,
    ) == ("DAI", Decimal(0), ACCOUNT)
    s_self = summarize(
        "transferfrom",
        {
            "token": Value(value="DAI", origins={"user"}, trusted=True),
            "from": Value(value=BOB, origins={"user"}, trusted=True),
            "to": Value(value=ACCOUNT, origins={"ens"}, trusted=False),
            "amount": Value(value="10", origins={"user"}, trusted=True),
        },
        sr_explicit_self,
        account=ACCOUNT,
    )
    assert f"your account ({ACCOUNT})" in "\n".join(s_self["lines"]).lower() or f"your account ({ACCOUNT.lower()})" in "\n".join(s_self["lines"]).lower()

    # Hand-crafted from == to rejected in policy
    sr_same = SignRequest(
        kind="transaction",
        chain_id=1,
        summary="transferfrom",
        tx={
            "to": USDC,
            "value": "0x0",
            "data": SELECTORS["transferFrom(address,address,uint256)"] + enc_address(BOB) + enc_address(BOB) + enc_uint(5_000_000),
        },
        display={"action": "transferfrom", "token": "USDC", "from": BOB, "to": BOB, "amount": "5"},
    )
    with pytest.raises(ModuleError) as exc_same:
        spend_of("transferfrom", {"token": "USDC", "from": BOB, "to": BOB, "amount": "5"}, sr_same)
    assert exc_same.value.module == "policy.caps" and exc_same.value.code == "request_mismatch"


def test_fix3a_permit_owner_and_deadline_bounds(monkeypatch: pytest.MonkeyPatch):
    import access_layer.policy._verify as _verify_mod

    monkeypatch.setattr(_verify_mod, "_clock", lambda: 1_700_000_000.0)

    def _permit_sr(owner: str = ACCOUNT, dl: int = 1_700_000_600) -> SignRequest:
        return SignRequest(
            kind="typed_data",
            chain_id=1,
            summary="permit",
            typed_data={
                "domain": {"name": "USD Coin", "version": "2", "chainId": 1, "verifyingContract": USDC},
                "types": {
                    "EIP712Domain": [
                        {"name": "name", "type": "string"},
                        {"name": "version", "type": "string"},
                        {"name": "chainId", "type": "uint256"},
                        {"name": "verifyingContract", "type": "address"},
                    ],
                    "Permit": [
                        {"name": "owner", "type": "address"},
                        {"name": "spender", "type": "address"},
                        {"name": "value", "type": "uint256"},
                        {"name": "nonce", "type": "uint256"},
                        {"name": "deadline", "type": "uint256"},
                    ],
                },
                "primaryType": "Permit",
                "message": {
                    "owner": owner,
                    "spender": ROUTER,
                    "value": "25000000",
                    "nonce": "0",
                    "deadline": str(dl),
                },
            },
            display={"action": "permit", "token": "USDC", "spender": ROUTER, "amount": "25"},
        )

    args = {"token": "USDC", "spender": "uniswap_v2_router", "amount": "25"}
    # Valid owner & deadline passes
    assert spend_of("permit", args, _permit_sr(), account=ACCOUNT) == ("USDC", Decimal("25"), ROUTER)

    # Wrong owner when account given -> request_mismatch
    with pytest.raises(ModuleError) as e_own:
        spend_of("permit", args, _permit_sr(owner=BOB), account=ACCOUNT)
    assert e_own.value.module == "policy.caps" and e_own.value.code == "request_mismatch"

    # Past deadline or past the technical limit -> bad_deadline
    for bad_dl in (1_699_999_999, 1_700_000_000 + 2**47 + 1):
        with pytest.raises(ModuleError) as e_dl:
            spend_of("permit", args, _permit_sr(dl=bad_dl), account=ACCOUNT)
        assert e_dl.value.module == "policy.caps" and e_dl.value.code == "bad_deadline"

    # Permit2 display.owner mismatch when account given -> request_mismatch
    rpc = _tool_rpc(permit2_nonce=3)
    sr_p2 = TOOLS.get("sign_permit2_permit").run(
        {"token": "USDC", "spender": "uniswap", "amount": "5"},
        ToolContext(rpc=rpc, chain_id=1, account=ACCOUNT, config={"deadline_ts": 1_700_000_600}),
    ).sign_request
    sr_p2_bad = SignRequest(
        kind=sr_p2.kind,
        chain_id=sr_p2.chain_id,
        summary=sr_p2.summary,
        typed_data=sr_p2.typed_data,
        display={**sr_p2.display, "owner": BOB},
    )
    with pytest.raises(ModuleError) as e_p2:
        spend_of("sign_permit2_permit", {"token": "USDC", "spender": "uniswap", "amount": "5"}, sr_p2_bad, account=ACCOUNT)
    assert e_p2.value.module == "policy.caps" and e_p2.value.code == "request_mismatch"


def test_fix4a_raw_spender_trust_and_unknown_contract_warning(monkeypatch: pytest.MonkeyPatch):
    import access_layer.policy._verify as _verify_mod

    fixed_now = 1_700_000_000
    monkeypatch.setattr(_verify_mod, "_clock", lambda: float(fixed_now))

    rpc = _tool_rpc(permit2_nonce=3)
    ctx = ToolContext(rpc=rpc, chain_id=1, account=ACCOUNT, config={"deadline_ts": fixed_now + 600})

    sr_app_raw = TOOLS.get("approve").run({"token": "USDC", "spender": BOB, "amount": "5"}, ctx).sign_request
    sr_perm_raw = TOOLS.get("permit").run({"token": "USDC", "spender": BOB, "amount": "5"}, ctx).sign_request
    sr_p2_raw = TOOLS.get("sign_permit2_permit").run({"token": "USDC", "spender": BOB, "amount": "5"}, ctx).sign_request

    for tool_name, sr in [
        ("approve", sr_app_raw),
        ("permit", sr_perm_raw),
        ("sign_permit2_permit", sr_p2_raw),
    ]:
        # Trusted origins (user, address_book, or user+address_book) pass and include raw-spender warning line
        for ok_origins in (frozenset({"user"}), frozenset({"address_book"}), frozenset({"user", "address_book"})):
            args = {
                "token": _u("USDC"),
                "spender": Value(value=BOB, origins=ok_origins, trusted=True),
                "amount": _u("5"),
            }
            assert spend_of(tool_name, args, sr, account=ACCOUNT) == ("USDC", Decimal("5"), BOB)
            s = summarize(tool_name, args, sr, account=ACCOUNT)
            joined = "\n".join(s["lines"])
            assert BOB in joined
            assert "Spender is not in the known-contract list" in s["lines"]

        # Document / web / ENS spenders are accepted (caps still count them) and the card marks them UNTRUSTED
        for doc_val in (
            Value(value=BOB, origins=frozenset({"doc"}), trusted=False),
            Value(value=BOB, origins=frozenset({"web"}), trusted=False),
            Value(value=BOB, origins=frozenset({"user", "doc"}), trusted=False),
        ):
            doc_args = {"token": _u("USDC"), "spender": doc_val, "amount": _u("5")}
            assert spend_of(tool_name, doc_args, sr, account=ACCOUNT) == ("USDC", Decimal("5"), BOB)
            s_doc = summarize(tool_name, doc_args, sr, account=ACCOUNT)
            sp_line_doc = next(line for line in s_doc["lines"] if line.startswith("Spender:"))
            assert BOB in sp_line_doc and "[UNTRUSTED]" in sp_line_doc

    # Known table spender omits "Spender is not in the known-contract list"
    sr_app_tbl = TOOLS.get("approve").run({"token": "USDC", "spender": "aave", "amount": "5"}, ctx).sign_request
    s_tbl = summarize(
        "approve",
        {"token": _u("USDC"), "spender": _u("aave"), "amount": _u("5")},
        sr_app_tbl,
        account=ACCOUNT,
    )
    assert "Spender is not in the known-contract list" not in s_tbl["lines"]





def test_fix6_planner_origin_rules():
    from access_layer.dag import DictEntry as DE

    assert "planner" in ALLOWED_ORIGINS
    assert from_literal(Decimal(5)).origins == frozenset({"planner"})
    assert from_literal("yes").trusted is True
    # planner alone has no label of its own; mixed values keep the label they had without it
    only = Value(value=5, origins=frozenset({"planner"}), trusted=True)
    assert source_label(only) == "built into the app"
    mixed = Value(value=5, origins=frozenset({"user", "planner"}), trusted=True)
    assert source_label(mixed) == "typed by you"
    chain_mixed = Value(value=5, origins=frozenset({"chain", "planner"}), trusted=False)
    assert source_label(chain_mixed) == "read from the chain"
    # origins combine by union through a tool result
    spec = ToolSpec(name="math", description="m", exec_class="compute", output_trusted=True)
    out = from_tool_result(ToolResult(tool="math", value=2, origins=set()), spec, [mixed, from_literal(2)])
    assert out.origins == frozenset({"user", "planner"}) and out.trusted is True
    # a Dict entry can never claim the planner origin
    with pytest.raises(ModuleError) as exc:
        from_dict_entry({"value": "x", "origins": {"planner"}})
    assert exc.value.code == "bad_origin"
    with pytest.raises(ModuleError) as exc2:
        DE(placeholder="<amount_1>", value=1, origins={"planner"})
    assert exc2.value.code == "bad_origin"


def test_fix7a_reset_allowance_verification_caps_auto_approve_and_summary():
    rpc = _tool_rpc(erc20_allowance=5_000_000)
    ctx = ToolContext(rpc=rpc, chain_id=1, account=ACCOUNT)
    res = TOOLS.get("approve").run({"token": "USDT", "spender": "aave", "amount": "25"}, ctx)
    reset_sr = res.reset_sign_request
    assert reset_sr is not None

    args = {"token": _u("USDT"), "spender": _u("aave")}
    sym, amt, recip = spend_of("reset_allowance", args, reset_sr, account=ACCOUNT)
    assert (sym, amt, recip) == ("USDT", Decimal("0"), AAVE)

    # Zero cap charge even when per-recipient cap is already exhausted
    pol = PolicyConfig(
        caps={"USDT": TokenCap(per_request=Decimal("10"), per_recipient=Decimal("10"))},
        auto_approve_limit={"USDT": Decimal("10")},
    )
    ledger = CapLedger(pol)
    ledger.commit("USDT", Decimal("10"), AAVE)
    ledger.check(sym, amt, recip)
    ledger.commit(sym, amt, recip)

    # Eligible under FIX33 (reset_allowance counts 0 against limit)
    approver = AutoApprover(pol)
    ok, reason = approver.eligible("reset_allowance", args, sym, amt)
    assert ok is True and reason == ""

    # Summary explains reset to zero first and why
    s = summarize("reset_allowance", args, reset_sr, account=ACCOUNT)
    assert s["title"] == "Reset USDT allowance to zero first"
    joined = "\n".join(s["lines"])
    assert "This token requires the old allowance to be cleared before a new one is set" in s["lines"]
    assert "USDT" in joined and "aave" in joined

    # Tampered calldata (non-zero amount) is rejected
    bad_reset = SignRequest(
        kind="transaction",
        chain_id=1,
        summary="reset",
        tx={
            "to": reset_sr.tx["to"],
            "value": "0x0",
            "data": SELECTORS["approve(address,uint256)"] + enc_address(AAVE) + enc_uint(1),
        },
        display=dict(reset_sr.display),
    )
    with pytest.raises(ModuleError) as exc_nz:
        spend_of("reset_allowance", args, bad_reset, account=ACCOUNT)
    assert exc_nz.value.code == "request_mismatch"


def test_fix8a_paste_origin_trusted_spender_auto_approve_and_summary():
    # Spender with origin {"paste"} is accepted by _verify / spend_of
    paste_spender = Value(value=BOB, origins=frozenset({"paste"}), trusted=True)
    paste_tok = Value(value="USDC", origins=frozenset({"paste"}), trusted=True)
    paste_amt = Value(value="5", origins=frozenset({"paste"}), trusted=True)
    sr_app = SignRequest(
        kind="transaction",
        chain_id=1,
        summary="approve",
        tx={
            "to": USDC,
            "value": "0x0",
            "data": SELECTORS["approve(address,uint256)"] + enc_address(BOB) + enc_uint(5_000_000),
        },
        display={"action": "approve", "token": "USDC", "amount": "5", "spender": BOB},
    )
    assert spend_of("approve", {"token": paste_tok, "spender": paste_spender, "amount": paste_amt}, sr_app) == (
        "USDC",
        Decimal("5"),
        BOB,
    )
    s_app = summarize("approve", {"token": paste_tok, "spender": paste_spender, "amount": paste_amt}, sr_app)
    assert s_app["sources"]["spender"] == "pasted by you"
    assert all("[UNTRUSTED]" not in line for line in s_app["lines"])

    # AutoApprover (FIX48 C7): pasted amounts/tokens and pasted recipient addresses always require a click;
    # only user-typed / address_book values auto-approve under limit.
    approver = AutoApprover(_policy_with_caps())
    ab_rec = Value(value=BOB, origins=frozenset({"address_book"}), trusted=True)
    ok_paste, reason_paste = approver.eligible(
        "send", {"to": ab_rec, "amount": paste_amt, "token": paste_tok}, "USDC", Decimal("5")
    )
    assert ok_paste is False and "pasted" in reason_paste.lower()
    ok_raw, reason_raw = approver.eligible(
        "send", {"to": paste_spender, "amount": paste_amt, "token": paste_tok}, "USDC", Decimal("5")
    )
    assert ok_raw is False
    assert "pasted address" in reason_raw

    # Send summary labels pasted values as "pasted by you" without [UNTRUSTED]
    sr_send = SignRequest(
        kind="transaction",
        chain_id=1,
        summary="send",
        tx={
            "to": USDC,
            "value": "0x0",
            "data": SELECTORS["transfer(address,uint256)"] + enc_address(BOB) + enc_uint(5_000_000),
        },
        display={"action": "send", "token": "USDC", "amount": "5", "recipient": BOB},
    )
    s_send = summarize("send", {"to": paste_spender, "amount": paste_amt, "token": paste_tok}, sr_send)
    assert s_send["sources"] == {"to": "pasted by you", "amount": "pasted by you", "token": "pasted by you"}
    assert all("[UNTRUSTED]" not in line for line in s_send["lines"])


def test_fix10_max_permit_deadline_seconds_bounds_permit_and_permit2(monkeypatch):
    from access_layer.dag import DictEntry, Node, run_dag

    fixed_now = 1_700_000_000
    monkeypatch.setattr("access_layer.policy._verify._clock", lambda: fixed_now)
    rpc = _tool_rpc(permit2_nonce=9)

    def _build_requests(deadline_ts: int) -> tuple[SignRequest, SignRequest]:
        ctx = ToolContext(rpc=rpc, chain_id=1, account=ACCOUNT, config={"deadline_ts": deadline_ts})
        sr_p = TOOLS.get("permit").run({"token": "USDC", "spender": "uniswap", "amount": "10"}, ctx).sign_request
        sr_p2 = TOOLS.get("sign_permit2_permit").run(
            {"token": "USDC", "spender": "uniswap", "amount": "10"}, ctx
        ).sign_request
        assert sr_p is not None and sr_p2 is not None
        return sr_p, sr_p2

    raw_args = {"token": "USDC", "spender": "uniswap", "amount": "10"}
    val_args = {"token": _u("USDC"), "spender": _u("uniswap"), "amount": _u("10")}

    # 1) Default (no user-facing limit, 4 Dec 2026): accepts up to 2**47 s, rejects beyond and past
    one_year = 2**47
    sr_at_24h, sr_p2_at_24h = _build_requests(fixed_now + one_year)
    assert spend_of("permit", raw_args, sr_at_24h)[1] == Decimal("10")
    assert spend_of("sign_permit2_permit", raw_args, sr_p2_at_24h)[1] == Decimal("10")

    sr_over_24h, sr_p2_over_24h = _build_requests(fixed_now + one_year + 1)
    sr_past, sr_p2_past = _build_requests(fixed_now - 1)
    for tname, bad_sr in (
        ("permit", sr_over_24h),
        ("sign_permit2_permit", sr_p2_over_24h),
        ("permit", sr_past),
        ("sign_permit2_permit", sr_p2_past),
    ):
        with pytest.raises(ModuleError) as exc_cap:
            spend_of(tname, raw_args, bad_sr)
        assert exc_cap.value.code == "bad_deadline"
        with pytest.raises(ModuleError) as exc_sum:
            summarize(tname, val_args, bad_sr)
        assert exc_sum.value.code == "bad_deadline"

    # 2) Larger setting (4 days) admits 3 days ahead, still rejects past
    three_days = 3 * 86400
    four_days = 4 * 86400
    sr_3d, sr_p2_3d = _build_requests(fixed_now + three_days)
    for tname, ok_sr in (("permit", sr_3d), ("sign_permit2_permit", sr_p2_3d)):
        assert spend_of(tname, raw_args, ok_sr, max_permit_deadline_seconds=four_days)[1] == Decimal("10")
        assert summarize(tname, val_args, ok_sr, max_permit_deadline_seconds=four_days)["title"]
    for tname, bad_sr in (("permit", sr_past), ("sign_permit2_permit", sr_p2_past)):
        with pytest.raises(ModuleError) as exc_past:
            spend_of(tname, raw_args, bad_sr, max_permit_deadline_seconds=four_days)
        assert exc_past.value.code == "bad_deadline"

    # 3) Smaller setting (1 hour = 3600s) refuses 2 hours (7200s) ahead
    sr_2h, sr_p2_2h = _build_requests(fixed_now + 7200)
    for tname, bad_sr in (("permit", sr_2h), ("sign_permit2_permit", sr_p2_2h)):
        with pytest.raises(ModuleError) as exc_short_cap:
            spend_of(tname, raw_args, bad_sr, max_permit_deadline_seconds=3600)
        assert exc_short_cap.value.code == "bad_deadline"
        with pytest.raises(ModuleError) as exc_short_sum:
            summarize(tname, val_args, bad_sr, max_permit_deadline_seconds=3600)
        assert exc_short_sum.value.code == "bad_deadline"

    # 4) PolicyConfig.max_permit_deadline_seconds flows through dag.executor (run_dag)
    entries = [
        DictEntry(placeholder="<currency_1>", value="USDC", origins={"user"}),
        DictEntry(placeholder="<amount_1>", value="10", origins={"user"}),
    ]
    caps = {"USDC": TokenCap(per_request=Decimal("100"), per_recipient=Decimal("100"))}
    for tname in ("permit", "sign_permit2_permit"):
        nodes = [Node(id="n1", type="tool", call=f"{tname}(<currency_1>, 'uniswap', <amount_1>)", parents=[])]
        rep_ok = run_dag(
            nodes,
            entries,
            ToolContext(
                rpc=rpc,
                chain_id=1,
                account=ACCOUNT,
                run_id=f"run-ok-{tname}",
                policy=PolicyConfig(caps=caps, max_permit_deadline_seconds=four_days),
                config={"deadline_ts": fixed_now + three_days},
            ),
            verify_receipt=False,
            approve=lambda *_args: True,
            submit=lambda _nid, _sr: {"status": "success", "signature": "0x" + "11" * 65},
        )
        assert rep_ok.status["n1"] == "ok"

        rep_bad = run_dag(
            nodes,
            entries,
            ToolContext(
                rpc=rpc,
                chain_id=1,
                account=ACCOUNT,
                run_id=f"run-bad-{tname}",
                # A policy file's lower maximum no longer narrows it; past the technical limit is still refused.
                policy=PolicyConfig(caps=caps, max_permit_deadline_seconds=3600),
                config={"deadline_ts": fixed_now + one_year + 7200},
            ),
            verify_receipt=False,
            approve=lambda *_args: True,
            submit=lambda _nid, _sr: {"status": "success", "signature": "0x" + "11" * 65},
        )
        assert rep_bad.errors and rep_bad.errors[0]["code"] == "bad_deadline"


def test_fix16_strict_typed_data_types_for_permit_and_permit2(monkeypatch: pytest.MonkeyPatch):
    import access_layer.policy._verify as _verify_mod

    fixed_now = 1_700_000_000
    monkeypatch.setattr(_verify_mod, "_clock", lambda: float(fixed_now))
    ctx = ToolContext(rpc=_tool_rpc(permit2_nonce=5), chain_id=1, account=ACCOUNT, config={"deadline_ts": fixed_now + 600})

    # 1. permit strict types + primaryType
    sr_perm = TOOLS.get("permit").run({"token": "USDC", "spender": "uniswap", "amount": "10"}, ctx).sign_request
    raw_perm = {"token": "USDC", "spender": "uniswap", "amount": "10"}
    assert spend_of("permit", raw_perm, sr_perm, account=ACCOUNT) == ("USDC", Decimal("10"), ROUTER)

    ptd = sr_perm.typed_data
    bad_perm_tds = [
        {**ptd, "primaryType": "EIP712Domain"},
        {**ptd, "types": {}},
        {**ptd, "types": {**ptd["types"], "Permit": list(reversed(ptd["types"]["Permit"]))}},
        {**ptd, "types": {**ptd["types"], "Permit": ptd["types"]["Permit"][:-1] + [{"name": "deadline", "type": "bytes32"}]}},
        {**ptd, "types": {**ptd["types"], "Extra": [{"name": "x", "type": "uint256"}]}},
    ]
    for bad_td in bad_perm_tds:
        bad_sr = sr_perm.model_copy(update={"typed_data": bad_td})
        with pytest.raises(ModuleError) as exc:
            spend_of("permit", raw_perm, bad_sr, account=ACCOUNT)
        assert exc.value.code == "request_mismatch"

    # 2. sign_permit2_permit strict types + nonce checks
    sr_p2 = TOOLS.get("sign_permit2_permit").run({"token": "USDC", "spender": "uniswap", "amount": "10"}, ctx).sign_request
    raw_p2 = {"token": "USDC", "spender": "uniswap", "amount": "10"}
    assert spend_of("sign_permit2_permit", raw_p2, sr_p2, account=ACCOUNT) == ("USDC", Decimal("10"), ROUTER)

    p2td = sr_p2.typed_data
    bad_p2_srs = [
        sr_p2.model_copy(update={"typed_data": {**p2td, "types": {}}}),
        sr_p2.model_copy(update={"typed_data": {**p2td, "primaryType": "PermitDetails"}}),
        sr_p2.model_copy(update={"typed_data": {**p2td, "types": {**p2td["types"], "Extra": []}}}),
        sr_p2.model_copy(
            update={
                "typed_data": {
                    **p2td,
                    "message": {**p2td["message"], "details": {**p2td["message"]["details"], "nonce": str(2**48)}},
                }
            }
        ),
        sr_p2.model_copy(
            update={
                "typed_data": {
                    **p2td,
                    "message": {**p2td["message"], "details": {**p2td["message"]["details"], "nonce": "-1"}},
                }
            }
        ),
        sr_p2.model_copy(
            update={
                "typed_data": {
                    **p2td,
                    "message": {**p2td["message"], "details": {**p2td["message"]["details"], "nonce": "abc"}},
                }
            }
        ),
        sr_p2.model_copy(update={"display": {**sr_p2.display, "nonce": 999}}),
    ]
    for bad_sr in bad_p2_srs:
        with pytest.raises(ModuleError) as exc_p2:
            spend_of("sign_permit2_permit", raw_p2, bad_sr, account=ACCOUNT)
        assert exc_p2.value.code == "request_mismatch"


def test_fix16_auto_approve_blocked_by_branch_causes():
    approver = AutoApprover(_policy_with_caps())
    args = {
        "to": Value(value=BOB, origins=frozenset({"address_book"}), trusted=True),
        "amount": Value(value="5", origins=frozenset({"user"}), trusted=True),
        "token": Value(value="USDC", origins=frozenset({"user"}), trusted=True),
    }
    ok_plain, _ = approver.eligible("send", args, "USDC", Decimal("5"))
    assert ok_plain is True

    ok_caused, reason = approver.eligible(
        "send",
        args,
        "USDC",
        Decimal("5"),
        branch_causes=[{"source_name": "document1.pdf", "answer": "yes", "description": "approved?", "quote": "Approved by CFO."}],
    )
    assert ok_caused is False and "rule 6" not in reason.lower() and "document or web" in reason.lower()


def test_fix16_summarize_three_level_provenance_and_branch_causes():
    sr = SignRequest(
        kind="transaction",
        chain_id=1,
        summary="send",
        tx={
            "to": USDC,
            "value": "0x0",
            "data": SELECTORS["transfer(address,uint256)"] + enc_address(BOB) + enc_uint(50_000_000),
        },
        display={"recipient": BOB, "amount": "50", "token": "USDC", "token_address": USDC},
    )
    args = {
        "to": Value(value=BOB, origins=frozenset({"address_book"}), trusted=True),
        "token": Value(value="USDC", origins=frozenset({"user"}), trusted=True),
        "amount": Value(
            value=Decimal("50"),
            origins=frozenset({"chain", "planner"}),
            trusted=False,
            meta={"calculated": True, "balance_tokens": ("USDC",), "math_expr": "100 / 2"},
        ),
    }
    s_bal = summarize(
        "send",
        args,
        sr,
        branch_causes=[
            {
                "source_name": "document1.pdf",
                "answer": "yes",
                "description": "is invoice approved?",
                "quote": "Manager approved payment of half balance.",
            }
        ],
    )
    assert s_bal["sources"]["amount"] == "calculated from your USDC balance (100 / 2)"
    assert s_bal["lines"][0] == "Amount: 50 USDC (calculated from your USDC balance (100 / 2)) [CALCULATED]"
    assert "[UNTRUSTED]" not in s_bal["lines"][0]
    assert 'This step runs because document1.pdf answered "yes" to: is invoice approved? [UNTRUSTED]' in s_bal["lines"]
    assert 'Quoted from the document: "Manager approved payment of half balance." [UNTRUSTED]' in s_bal["lines"]

    # Calculated from user request (no balance_tokens) must say "calculated from your request", never "typed by you"
    args_req = {
        **args,
        "amount": Value(
            value=Decimal("50"),
            origins=frozenset({"user", "planner"}),
            trusted=True,
            meta={"calculated": True, "math_expr": "25 * 2"},
        ),
    }
    s_req = summarize("send", args_req, sr)
    assert s_req["sources"]["amount"] == "calculated from your request (25 * 2)"
    assert s_req["lines"][0] == "Amount: 50 USDC (calculated from your request (25 * 2)) [CALCULATED]"

    # External origin combined with calculated still marks [UNTRUSTED]
    args_doc = {
        **args,
        "amount": Value(
            value=Decimal("50"),
            origins=frozenset({"doc", "planner"}),
            trusted=False,
            meta={"calculated": True, "math_expr": "25 * 2"},
        ),
    }
    s_doc = summarize("send", args_doc, sr)
    assert "[UNTRUSTED]" in s_doc["lines"][0]
    assert "[CALCULATED]" not in s_doc["lines"][0]


def test_fix18_ens_spender_policy_verification_and_summaries(monkeypatch: pytest.MonkeyPatch):
    import access_layer.policy._verify as _verify_mod

    fixed_now = 1_700_000_000
    monkeypatch.setattr(_verify_mod, "_clock", lambda: float(fixed_now))

    rpc = _tool_rpc(permit2_nonce=3)
    ctx = ToolContext(rpc=rpc, chain_id=1, account=ACCOUNT, config={"deadline_ts": fixed_now + 600})

    sr_app = TOOLS.get("approve").run({"token": "USDC", "spender": BOB, "amount": "5"}, ctx).sign_request
    sr_perm = TOOLS.get("permit").run({"token": "USDC", "spender": BOB, "amount": "5"}, ctx).sign_request
    sr_p2 = TOOLS.get("sign_permit2_permit").run({"token": "USDC", "spender": BOB, "amount": "5"}, ctx).sign_request

    # AutoApprover with limits that would otherwise allow it
    pol = PolicyConfig(
        caps={"USDC": TokenCap(per_request=Decimal("1000"), per_recipient=Decimal("1000"))},
        auto_approve_limit={"USDC": Decimal("1000")},
    )
    approver = AutoApprover(pol)

    for tool_name, sr in [
        ("approve", sr_app),
        ("permit", sr_perm),
        ("sign_permit2_permit", sr_p2),
    ]:
        # 1. ENS name typed by user, pasted, or in address book is accepted in policy
        for ok_origins in (
            frozenset({"ens", "user"}),
            frozenset({"ens", "paste"}),
            frozenset({"ens", "address_book"}),
            frozenset({"ens", "user", "address_book"}),
        ):
            ens_spender = Value(
                value=BOB,
                origins=ok_origins,
                trusted=False,
                meta={"ens": "vitalik.eth"},
            )
            args = {"token": _u("USDC"), "spender": ens_spender, "amount": _u("5")}
            assert spend_of(tool_name, args, sr, account=ACCOUNT) == ("USDC", Decimal("5"), BOB)

            # Never auto-approved, whatever the limits say (ENS spender)
            ok, reason = approver.eligible(tool_name, args, "USDC", Decimal("5"))
            assert ok is False and "ens" in reason.lower()

            # Summary lines
            s = summarize(tool_name, args, sr, account=ACCOUNT)
            assert s["sources"]["spender"] == "resolved from the ENS name vitalik.eth"

            spender_line = next(line for line in s["lines"] if line.startswith("Spender:"))
            assert BOB in spender_line
            assert "(resolved from the ENS name vitalik.eth)" in spender_line
            assert "[CALCULATED]" in spender_line
            assert "[UNTRUSTED]" not in spender_line

            assert "Spender is not in the known-contract list" in s["lines"]

        # 2. ENS name without meta still formats cleanly with neutral calculated badge
        ens_no_meta = Value(
            value=BOB,
            origins=frozenset({"ens", "user"}),
            trusted=False,
        )
        s_no_meta = summarize(tool_name, {"token": _u("USDC"), "spender": ens_no_meta, "amount": _u("5")}, sr, account=ACCOUNT)
        sp_line_no_meta = next(line for line in s_no_meta["lines"] if line.startswith("Spender:"))
        assert BOB in sp_line_no_meta and "[CALCULATED]" in sp_line_no_meta and "[UNTRUSTED]" not in sp_line_no_meta

        # 3. ENS name or address from a document or web page is accepted and counted by the caps
        for doc_origins in (
            frozenset({"ens", "doc"}),
            frozenset({"ens", "web"}),
            frozenset({"ens", "user", "doc"}),
            frozenset({"ens"}),
            frozenset({"doc"}),
            frozenset({"web"}),
        ):
            doc_spender = Value(
                value=BOB,
                origins=doc_origins,
                trusted=False,
                meta={"ens": "vitalik.eth"},
            )
            doc_args = {"token": _u("USDC"), "spender": doc_spender, "amount": _u("5")}
            assert spend_of(tool_name, doc_args, sr, account=ACCOUNT) == ("USDC", Decimal("5"), BOB)
            s_doc = summarize(tool_name, doc_args, sr, account=ACCOUNT)
            assert any(line.startswith("Spender:") and BOB in line for line in s_doc["lines"])


def test_fix20_multi_step_math_summary_and_12_step_cap():
    ctx = ToolContext(rpc=FakeRpc(lambda *_: "0x0"), chain_id=1, account=ACCOUNT)

    # 1. Single math step keeps inline expression and omits line_math
    sr_one = TOOLS.get("send").run({"to": BOB, "amount": "0.1", "token": "ETH"}, ctx).sign_request
    val_one = Value(
        value=Decimal("0.1"),
        origins=frozenset({"chain", "planner"}),
        trusted=True,
        meta={
            "calculated": True,
            "balance_tokens": ("ETH",),
            "math_expr": "1 / 10",
            "math_trace": ("n2: 1 / 10",),
        },
    )
    s_one = summarize("send", {"to": _u(BOB), "amount": val_one, "token": _u("ETH")}, sr_one, account=ACCOUNT)
    assert "(1 / 10)" in s_one["lines"][0]
    assert "line_math" not in s_one

    # 2. Multi-step math attaches ordered steps to line_math and keeps line clean without inline expr
    steps_two = ("n2: 9999.989958 / 100000", "n4: 0.09999989958 * 2")
    amt_two = Decimal("0.19999979916")
    sr_two = TOOLS.get("send").run({"to": BOB, "amount": str(amt_two), "token": "ETH"}, ctx).sign_request
    val_two = Value(
        value=amt_two,
        origins=frozenset({"chain", "planner"}),
        trusted=True,
        meta={
            "calculated": True,
            "balance_tokens": ("ETH",),
            "math_trace": steps_two,
        },
    )
    s_two = summarize("send", {"to": _u(BOB), "amount": val_two, "token": _u("ETH")}, sr_two, account=ACCOUNT)
    assert s_two["lines"][0] == "Amount: 0.19999979916 ETH (calculated from your ETH balance) [CALCULATED]"
    assert s_two["line_math"] == {"0": list(steps_two)}

    # 3. Non-balance chain origin keeps "calculated from your request" wording
    val_chain = Value(
        value=amt_two,
        origins=frozenset({"chain", "planner"}),
        trusted=True,
        meta={"calculated": True, "math_trace": steps_two},
    )
    s_chain = summarize("send", {"to": _u(BOB), "amount": val_chain, "token": _u("ETH")}, sr_two, account=ACCOUNT)
    assert s_chain["lines"][0] == "Amount: 0.19999979916 ETH (calculated from your request) [CALCULATED]"
    assert s_chain["line_math"] == {"0": list(steps_two)}

    # 4. Exactly 12 steps keeps all 12 without an omission entry
    steps_12 = tuple(f"n{i + 2}: {i + 1} + 1" for i in range(12))
    val_12 = Value(
        value=amt_two,
        origins=frozenset({"user", "planner"}),
        trusted=True,
        meta={"calculated": True, "math_trace": steps_12},
    )
    s_12 = summarize("send", {"to": _u(BOB), "amount": val_12, "token": _u("ETH")}, sr_two, account=ACCOUNT)
    assert s_12["line_math"]["0"] == list(steps_12)

    # 5. > 12 steps caps at 12 entries total with the last entry stating how many were left out
    steps_15 = tuple(f"n{i + 2}: {i + 1} + 1" for i in range(15))
    val_15 = Value(
        value=amt_two,
        origins=frozenset({"user", "planner"}),
        trusted=True,
        meta={"calculated": True, "math_trace": steps_15},
    )
    s_15 = summarize("send", {"to": _u(BOB), "amount": val_15, "token": _u("ETH")}, sr_two, account=ACCOUNT)
    capped = s_15["line_math"]["0"]
    assert len(capped) == 12
    assert capped[:11] == list(steps_15[:11])
    assert "4" in capped[-1] and "left out" in capped[-1]


def test_fix24_policy_accepts_rounded_down_and_rejects_unrounded_plus_one_base_unit():
    from access_layer.tools.base import CalculatedDecimal

    ctx = ToolContext(rpc=FakeRpc(lambda *_: "0x0"), chain_id=1, account=ACCOUNT)
    computed_eth = CalculatedDecimal("0.99977978155925143775")
    expected_wei = 999779781559251437  # floor(0.99977978155925143775 * 10**18)

    sr_ok = TOOLS.get("send").run({"to": BOB, "amount": computed_eth, "token": "ETH"}, ctx).sign_request
    assert sr_ok is not None
    assert int(sr_ok.tx["value"], 16) == expected_wei

    val_calc = Value(
        value=computed_eth,
        origins=frozenset({"chain", "user"}),
        trusted=False,
        meta={
            "calculated": True,
            "balance_tokens": ("ETH",),
            "math_trace": ("n2: 9999.77978155925143775 / 1000", "n3: 9.99977978155925143775 - 9"),
        },
    )
    args_calc = {"to": _u(BOB), "amount": val_calc, "token": _u("ETH")}

    # 1. Policy accepts the exact rounded-down request and summary includes the rounding note line
    sym, spend_amt, rec = spend_of("send", args_calc, sr_ok, account=ACCOUNT)
    assert (sym, spend_amt, rec) == ("ETH", Decimal("0.999779781559251437"), BOB)

    summary = summarize("send", args_calc, sr_ok, account=ACCOUNT)
    assert summary["title"] == "Send 0.999779781559251437 ETH"
    assert summary["lines"][0] == "Amount: 0.999779781559251437 ETH (calculated from your ETH balance) [CALCULATED]"
    assert summary["lines"][1] == "Rounded down to 18 decimal places from 0.99977978155925143775"
    assert summary["line_math"] == {"0": ["n2: 9999.77978155925143775 / 1000", "n3: 9.99977978155925143775 - 9"]}

    # 2. Request carrying floor(computed * 10^decimals) + 1 base unit (rounded up) is rejected
    plus_one_wei = expected_wei + 1
    sr_plus_one_tx_only = sr_ok.model_copy(
        deep=True,
        update={"tx": {**sr_ok.tx, "value": hex(plus_one_wei)}},
    )
    sr_plus_one_full = sr_ok.model_copy(
        deep=True,
        update={
            "tx": {**sr_ok.tx, "value": hex(plus_one_wei)},
            "display": {
                **sr_ok.display,
                "amount": "0.999779781559251438",
                "amount_base_units": str(plus_one_wei),
            },
        },
    )
    sr_minus_one = sr_ok.model_copy(
        deep=True,
        update={"tx": {**sr_ok.tx, "value": hex(expected_wei - 1)}},
    )
    for bad_sr in (sr_plus_one_tx_only, sr_plus_one_full, sr_minus_one):
        with pytest.raises(ModuleError) as exc_cap:
            spend_of("send", args_calc, bad_sr, account=ACCOUNT)
        assert exc_cap.value.module == "policy.caps" and exc_cap.value.code == "request_mismatch"
        with pytest.raises(ModuleError) as exc_sum:
            summarize("send", args_calc, bad_sr, account=ACCOUNT)
        assert exc_sum.value.module == "policy.summaries" and exc_sum.value.code == "request_mismatch"

    # 3. Non-calculated Value with 20 decimals is still rejected by policy even if SignRequest has rounded value
    val_uncalc = Value(
        value=Decimal("0.99977978155925143775"),
        origins=frozenset({"user"}),
        trusted=True,
    )
    args_uncalc = {"to": _u(BOB), "amount": val_uncalc, "token": _u("ETH")}
    with pytest.raises(ModuleError) as exc_uncalc:
        spend_of("send", args_uncalc, sr_ok, account=ACCOUNT)
    assert exc_uncalc.value.code == "request_mismatch"


def test_example_send_eth_policy_caps_stablecoins() -> None:
    from pathlib import Path
    from access_layer.runner import load_policy_file

    policy_path = (Path(__file__).resolve().parents[2] / "source") / "examples" / "send_eth" / "policy.json"
    policy = load_policy_file(policy_path)
    ledger = CapLedger(policy)
    ledger.check("USDC", Decimal("1"), BOB)
    # Only ETH and USDC are listed by default; any other token is refused until the user adds it
    # and sets its caps in Settings (fail closed, no default cap).
    for symbol in ("USDT", "DAI", "WETH"):
        with pytest.raises(ModuleError) as exc:
            ledger.check(symbol, Decimal("1"), BOB)
        assert exc.value.code == "no_cap_set"


def test_hc14_paste_addresses_not_auto_approved() -> None:
    approver = AutoApprover(_policy_with_caps())
    paste_addr = Value(value=BOB, origins=frozenset({"paste"}), trusted=True)
    user_amt = Value(value="5", origins=frozenset({"user"}), trusted=True)
    tok = Value(value="USDC", origins=frozenset({"user"}), trusted=True)

    for tool_name, args in [
        ("send", {"to": paste_addr, "amount": user_amt, "token": tok}),
        ("swap_and_send", {"from": tok, "to": Value("ETH", frozenset({"user"}), True), "amount": user_amt, "to_address": paste_addr}),
        ("transferfrom", {"token": tok, "from": paste_addr, "to": Value(ACCOUNT, frozenset({"address_book"}), True), "amount": user_amt}),
    ]:
        ok, reason = approver.eligible(tool_name, args, "USDC", Decimal("5"))
        assert ok is False, tool_name
        assert "pasted address" in reason

    # FIX48 C7: pasted amount/token with an address_book recipient also requires a click
    ok_ab, reason_ab = approver.eligible(
        "send",
        {
            "to": Value(BOB, frozenset({"address_book"}), True),
            "amount": Value("5", frozenset({"paste"}), True),
            "token": Value("USDC", frozenset({"paste"}), True),
        },
        "USDC",
        Decimal("5"),
    )
    assert ok_ab is False and "pasted" in reason_ab.lower()


def test_fl025_let_spend_allows_approve_while_bare_spend_still_refused() -> None:
    from access_layer.dag import DictEntry, Node
    from access_layer.policy import check_plan_against_request

    policy = PolicyConfig(
        caps={
            "ETH": TokenCap(per_request="1.0", per_recipient="1.0"),
            "USDC": TokenCap(per_request="100", per_recipient="100"),
        }
    )
    address_book = {"Alice": BOB}

    entries_approve = [
        DictEntry(placeholder="<amount_1>", value="20", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="USDC", origins={"user"}),
    ]
    nodes_approve = [
        Node(id="n1", type="tool", call="approve(<currency_1>, 'uniswap', <amount_1>)", parents=[]),
    ]
    for phrase in (
        "Let Uniswap spend up to 20 USDC for me.",
        "Authorize Uniswap to spend 20 USDC.",
        "Configure Uniswap to spend my 20 USDC.",
        "Authorize Uniswap to spend on my behalf 20 USDC.",
        "Let Uniswap spend 20 USDC.",
    ):
        check_plan_against_request(
            nodes_approve,
            entries_approve,
            phrase,
            policy=policy,
            address_book=address_book,
        )

    entries_bare = [
        DictEntry(placeholder="<amount_1>", value="0.5", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
        DictEntry(placeholder="<name_1>", value="Alice", origins={"user"}),
    ]
    nodes_bare = [
        Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[]),
        Node(id="n2", type="tool", call="send(<output_1>, <amount_1>, <currency_1>)", parents=["n1"]),
        Node(id="n3", type="tool", call="approve(<currency_1>, 'uniswap', <amount_1>)", parents=["n2"]),
    ]
    with pytest.raises(ModuleError) as exc_info:
        check_plan_against_request(
            nodes_bare,
            entries_bare,
            "Spend 0.5 ETH on Alice",
            policy=policy,
            address_book=address_book,
        )
    assert exc_info.value.module == "policy.plan_request"
    assert exc_info.value.code == "action_not_requested"


def test_fl026_mutually_exclusive_branches_duplicate_and_cap_checks() -> None:
    from access_layer.dag import DictEntry, Node
    from access_layer.policy import check_plan_against_request
    from access_layer.policy.plan_request import (
        _check_duplicate_action,
        _check_over_request_cap_total,
        _complementary_cond_pairs_and_ancestors,
        _node_map_and_calls,
    )

    policy = PolicyConfig(caps={"ETH": TokenCap(per_request="1.0", per_recipient="1.0")})
    address_book = {"Alice": BOB, "Bob": CAROL}
    entries = [
        DictEntry(placeholder="<amount_1>", value="0.6", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
        DictEntry(placeholder="<name_1>", value="Alice", origins={"user"}),
    ]
    branch_nodes = [
        Node(id="n1", type="tool", call="get_bal('ETH')", parents=[]),
        Node(id="n2", type="cond", call="math(<output_1> > 1)", parents=["n1"]),
        Node(id="n3", type="cond", call="math(<output_1> <= 1)", parents=["n1"]),
        Node(id="n4", type="tool", call="send(<name_1>, <amount_1>, <currency_1>)", parents=["n2"]),
        Node(id="n5", type="tool", call="send(<name_1>, <amount_1>, <currency_1>)", parents=["n3"]),
    ]
    by_id, calls = _node_map_and_calls(branch_nodes)
    anc, pairs = _complementary_cond_pairs_and_ancestors(branch_nodes, calls)
    assert pairs == [("n2", "n3")]
    _check_over_request_cap_total(branch_nodes, entries, by_id, calls, policy, address_book, anc, pairs)
    _check_duplicate_action(branch_nodes, entries, calls, address_book, anc, pairs)
    check_plan_against_request(
        branch_nodes,
        entries,
        "If my ETH balance is above 1, send 0.6 ETH to Alice, otherwise send 0.6 ETH to Alice.",
        policy=policy,
        address_book=address_book,
    )

    # Identical sends on the SAME branch (0.4 ETH each -> under cap) still fail duplicate_action
    same_branch_dup_entries = [
        DictEntry(placeholder="<amount_1>", value="0.4", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
        DictEntry(placeholder="<name_1>", value="Alice", origins={"user"}),
    ]
    same_branch_nodes = [
        Node(id="n1", type="tool", call="get_bal('ETH')", parents=[]),
        Node(id="n2", type="cond", call="math(<output_1> > 1)", parents=["n1"]),
        Node(id="n3", type="cond", call="math(<output_1> <= 1)", parents=["n1"]),
        Node(id="n4", type="tool", call="send(<name_1>, <amount_1>, <currency_1>)", parents=["n2"]),
        Node(id="n5", type="tool", call="send(<name_1>, <amount_1>, <currency_1>)", parents=["n2"]),
    ]
    with pytest.raises(ModuleError) as dup_exc:
        check_plan_against_request(
            same_branch_nodes,
            same_branch_dup_entries,
            "Send 0.4 ETH to Alice.",
            policy=policy,
            address_book=address_book,
        )
    assert dup_exc.value.module == "policy.plan_request"
    assert dup_exc.value.code == "duplicate_action"

    # Same-branch sends totaling 1.2 ETH still fail over_request_cap_total (and _check_duplicate_action if identical)
    sb_by_id, sb_calls = _node_map_and_calls(same_branch_nodes)
    sb_anc, sb_pairs = _complementary_cond_pairs_and_ancestors(same_branch_nodes, sb_calls)
    with pytest.raises(ModuleError) as sb_dup_exc:
        _check_duplicate_action(same_branch_nodes, entries, sb_calls, address_book, sb_anc, sb_pairs)
    assert sb_dup_exc.value.code == "duplicate_action"
    with pytest.raises(ModuleError) as cap_exc:
        check_plan_against_request(
            same_branch_nodes,
            entries,
            "Send 0.6 ETH to Alice.",
            policy=policy,
            address_book=address_book,
        )
    assert cap_exc.value.module == "policy.plan_request"
    assert cap_exc.value.code == "over_request_cap_total"

    # Distinct same-branch sends totaling 1.2 ETH also fail over_request_cap_total
    same_branch_two_recip = [
        Node(id="n1", type="tool", call="get_bal('ETH')", parents=[]),
        Node(id="n2", type="cond", call="math(<output_1> > 1)", parents=["n1"]),
        Node(id="n3", type="cond", call="math(<output_1> <= 1)", parents=["n1"]),
        Node(id="n4", type="tool", call="send(<name_1>, <amount_1>, <currency_1>)", parents=["n2"]),
        Node(id="n5", type="tool", call="send(<name_2>, <amount_1>, <currency_1>)", parents=["n2"]),
    ]
    entries_two = [*entries, DictEntry(placeholder="<name_2>", value="Bob", origins={"user"})]
    with pytest.raises(ModuleError) as cap_two_exc:
        check_plan_against_request(
            same_branch_two_recip,
            entries_two,
            "Send 0.6 ETH to Alice and Bob.",
            policy=policy,
            address_book=address_book,
        )
    assert cap_two_exc.value.module == "policy.plan_request"
    assert cap_two_exc.value.code == "over_request_cap_total"


def test_fl030_math_paste_preserves_pasted_by_you_label() -> None:
    ctx = ToolContext(rpc=FakeRpc(lambda *_: "0x0"), chain_id=1, account=ACCOUNT)
    sr = TOOLS.get("send").run({"to": BOB, "amount": "5", "token": "USDC"}, ctx).sign_request
    assert sr is not None

    paste_in = Value(value=Decimal("5"), origins=frozenset({"paste"}), trusted=True)
    math_out = from_tool_result(
        ToolResult(tool="math", value=Decimal("5"), trusted=True, origins=set()),
        TOOLS.get("math").spec,
        [paste_in],
    )
    assert math_out.origins == frozenset({"paste"})
    assert math_out.meta.get("calculated") is True

    args = {
        "to": _u(BOB),
        "amount": math_out,
        "token": _u("USDC"),
    }
    summary = summarize("send", args, sr, account=ACCOUNT)
    assert "pasted by you" in summary["sources"]["amount"]
    assert "pasted by you" in summary["lines"][0]
    assert "[CALCULATED]" in summary["lines"][0]

    math_with_expr = Value(
        value=Decimal("5"),
        origins=frozenset({"paste", "planner"}),
        trusted=True,
        meta={"calculated": True, "math_expr": "10 / 2"},
    )
    summary_expr = summarize("send", {**args, "amount": math_with_expr}, sr, account=ACCOUNT)
    assert summary_expr["sources"]["amount"] == "calculated from your request (10 / 2; pasted by you)"
    assert (
        summary_expr["lines"][0]
        == "Amount: 5 USDC (calculated from your request (10 / 2; pasted by you)) [CALCULATED]"
    )


def test_send_to_me_spend_of_and_summary() -> None:
    ctx = ToolContext(rpc=FakeRpc(lambda *_: "0x0"), chain_id=1, account=ACCOUNT)
    sr = TOOLS.get("send").run({"to": "me", "amount": "1", "token": "ETH"}, ctx).sign_request
    assert sr is not None

    args = {
        "to": Value("me", frozenset({"planner"}), True),
        "amount": _u("1"),
        "token": _u("ETH"),
    }
    assert spend_of("send", args, sr, account=ACCOUNT) == ("ETH", Decimal("1"), ACCOUNT)

    summary = summarize("send", args, sr, account=ACCOUNT)
    rec_line = next(line for line in summary["lines"] if line.startswith("Recipient:"))
    assert f"your account ({ACCOUNT})" in rec_line
    assert f"your account ({ACCOUNT})" in summary["authorises"]

    with pytest.raises(ModuleError) as exc:
        spend_of("send", args, sr)
    assert exc.value.code == "missing_account"



