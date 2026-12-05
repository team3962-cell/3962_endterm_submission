"""4 Dec: a <number_i> (a number typed with no token next to it) is accepted wherever an amount is.

The static check used to refuse <number_i> in amount slots ("number not accepted for send.amount")
while accepting the same value one step later through math(<number_i>). These tests pin the new rule:
every signing tool's amount accepts <number_i>, nothing else was widened, and a <number_i> amount
gets the same caps, auto-approve rule and card as an <amount_i> of the same value.
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from access_layer.core import FakeRpc, ModuleError, PolicyConfig, TokenCap, ToolContext
from access_layer.dag import DictEntry, Node, check_dag, run_dag
from access_layer.policy import AutoApprover, check_plan_against_request
from access_layer.tools import TOOLS

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
ALICE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"

AMOUNT_TOOLS = (
    "send",
    "swap",
    "swap_and_send",
    "approve",
    "permit",
    "approve_permit2",
    "sign_permit2_permit",
    "set_permit2_allowance",
    "transferfrom",
    "permit2_transferfrom",
)

# One call per signing tool, with {amt} in the amount slot.
CALLS = {
    "send": "send(<crypto_address_1>, {amt}, <currency_1>)",
    "swap": "swap(<currency_1>, <currency_2>, {amt})",
    "swap_and_send": "swap_and_send(<currency_1>, <currency_2>, {amt}, <crypto_address_1>)",
    "approve": "approve(<currency_2>, <crypto_address_1>, {amt})",
    "permit": "permit(<currency_2>, <crypto_address_1>, {amt})",
    "approve_permit2": "approve_permit2(<currency_2>, {amt})",
    "sign_permit2_permit": "sign_permit2_permit(<currency_2>, <crypto_address_1>, {amt})",
    "set_permit2_allowance": "set_permit2_allowance(<currency_2>, <crypto_address_1>, {amt})",
    "transferfrom": "transferfrom(<currency_2>, <crypto_address_1>, 'me', {amt})",
    "permit2_transferfrom": "permit2_transferfrom(<currency_2>, <crypto_address_1>, 'me', {amt})",
}


def _entries(**extra: object) -> list[DictEntry]:
    base = {
        "<crypto_address_1>": ALICE,
        "<currency_1>": "ETH",
        "<currency_2>": "USDC",
        "<amount_1>": "2",
        "<amount_2>": "1",
        "<number_1>": "2",
    }
    base.update(extra)
    return [DictEntry(placeholder=k, value=v, origins={"user"}) for k, v in base.items()]


def _code(nodes: list[Node], entries: list[DictEntry] | None = None) -> str:
    with pytest.raises(ModuleError) as e:
        check_dag(nodes, entries if entries is not None else _entries())
    return e.value.code


# ---- the specs ----


def test_every_signing_amount_accepts_number_and_amount_alike() -> None:
    for name in AMOUNT_TOOLS:
        amount = {a.name: a for a in TOOLS.get(name).spec.args}["amount"]
        assert "number" in amount.accepted, name
        assert "amount" in amount.accepted, name


def test_number_not_added_to_other_arguments() -> None:
    # Only the ten signing amounts and the existing number slots (math, slippage, list_approvals count).
    existing = {("math", "expression"), ("swap", "slippage"), ("swap_and_send", "slippage"), ("list_approvals", "count")}
    widened = {(name, "amount") for name in AMOUNT_TOOLS} | {("get_exchange_Rate", "amount")}
    for name in TOOLS.names():
        for a in TOOLS.get(name).spec.args:
            if "number" in a.accepted:
                assert (name, a.name) in existing | widened, (name, a.name)


# ---- the static check ----


@pytest.mark.parametrize("tool_name", AMOUNT_TOOLS)
def test_number_accepted_in_each_amount_slot(tool_name: str) -> None:
    for amt in ("<number_1>", "<amount_1>"):
        nodes = [Node(id="n1", type="tool", call=CALLS[tool_name].format(amt=amt), parents=[])]
        check_dag(nodes, _entries())


@pytest.mark.parametrize(
    "call",
    [
        "get_exchange_Rate(<currency_1>, <currency_2>, {amt})",
        "get_exchange_Rate(<currency_1>, <currency_2>, {amt}, 'uniswap')",
    ],
)
def test_number_accepted_as_quote_amount(call: str) -> None:
    # 4 Dec follow-up: the quote amount takes <number_i> too (math(<number_i>) already let it through).
    for amt in ("<number_1>", "<amount_1>"):
        check_dag([Node(id="n1", type="tool", call=call.format(amt=amt), parents=[])], _entries())


def test_quote_with_exchange_only_still_binds_the_exchange() -> None:
    check_dag(
        [Node(id="n1", type="tool", call="get_exchange_Rate(<currency_1>, <currency_2>, 'uniswap')", parents=[])],
        _entries(),
    )


def test_quote_then_swap_with_a_number_amount_passes() -> None:
    nodes = [
        Node(id="n1", type="tool", call="get_exchange_Rate(<currency_2>, <currency_1>, <number_1>)", parents=[]),
        Node(id="n2", type="tool", call="swap(<currency_2>, <currency_1>, <number_1>)", parents=["n1"]),
    ]
    check_dag(nodes, _entries())


@pytest.mark.parametrize(
    "call",
    [
        "send(<number_1>, <amount_1>, <currency_1>)",  # recipient
        "send(<crypto_address_1>, <amount_1>, <number_1>)",  # token
        "approve(<currency_2>, <number_1>, <amount_1>)",  # spender
        "swap(<currency_1>, <currency_2>, <amount_1>, <amount_2>)",  # slippage stays number-only
    ],
)
def test_number_still_rejected_outside_amount_slots(call: str) -> None:
    assert _code([Node(id="n1", type="tool", call=call, parents=[])]) == "arg_type"


def test_math_still_cannot_launder_an_allowance_read_into_a_send_amount() -> None:
    nodes = [
        Node(id="n1", type="tool", call="allowance(<currency_2>, 'me', <crypto_address_1>)", parents=[]),
        Node(id="n2", type="math", call="math(<output_1> + <number_1>)", parents=["n1"]),
        Node(id="n3", type="tool", call="send(<crypto_address_1>, <output_2>, <currency_2>)", parents=["n2"]),
    ]
    with pytest.raises(ModuleError) as e:
        check_dag(nodes, _entries())
    assert e.value.code == "arg_type" and e.value.details.get("leaf") == "output:allowance"


def test_planner_written_amount_still_refused() -> None:
    nodes = [
        Node(id="n1", type="math", call="math(2)", parents=[]),
        Node(id="n2", type="tool", call="send(<crypto_address_1>, <output_1>, <currency_1>)", parents=["n1"]),
    ]
    assert _code(nodes) == "planner_only_amount"


# ---- caps before the first card ----

CAP_POLICY = PolicyConfig(
    caps={"ETH": TokenCap(per_request=Decimal("1"), per_recipient=Decimal("1"))},
    auto_approve_limit={"ETH": Decimal("0.5")},
)


@pytest.mark.parametrize("ph", ["<number_1>", "<amount_1>"])
def test_request_cap_counts_number_amount_like_typed_amount(ph: str) -> None:
    entries = _entries(**{"<amount_1>": "1.5", "<number_1>": "1.5"})
    nodes = [Node(id="n1", type="tool", call=f"send(<crypto_address_1>, {ph}, <currency_1>)", parents=[])]
    with pytest.raises(ModuleError) as e:
        check_plan_against_request(nodes, entries, f"send 1.5 to {ALICE} in ETH", policy=CAP_POLICY)
    assert e.value.code == "over_request_cap_total"


# ---- run time: caps, auto-approve and the card ----


def _ctx(run_id: str) -> ToolContext:
    rpc = FakeRpc(lambda method, params: hex(10**19) if method == "eth_getBalance" else "0x")
    return ToolContext(
        run_id=run_id,
        rpc=rpc,
        chain_id=31337,
        account=ACCOUNT,
        policy=CAP_POLICY,
        config={"auto_approver": AutoApprover(CAP_POLICY)},
    )


def _run_send(ph: str, value: str):
    entries = _entries(**{"<amount_1>": value, "<number_1>": value})
    nodes = [Node(id="n1", type="tool", call=f"send(<crypto_address_1>, {ph}, <currency_1>)", parents=[])]
    asked: list[dict] = []
    rep = run_dag(
        nodes,
        entries,
        _ctx(f"number-amount-{ph}-{value}"),
        approve=lambda n, s, sr: asked.append(s) or True,
        submit=lambda i, sr: {"status": "success", "hash": "0x" + "ab" * 32, "receipt": {}},
        verify_receipt=False,
    )
    return rep, asked


@pytest.mark.parametrize("value", ["0.2", "0.8", "3"])
def test_number_amount_runs_exactly_like_typed_amount(value: str) -> None:
    rep_num, asked_num = _run_send("<number_1>", value)
    rep_amt, asked_amt = _run_send("<amount_1>", value)
    assert rep_num.status == rep_amt.status
    assert rep_num.cancelled == rep_amt.cancelled and rep_num.cancel_reason == rep_amt.cancel_reason
    assert rep_num.auto_approved == rep_amt.auto_approved
    assert asked_num == asked_amt
    assert rep_num.summaries == rep_amt.summaries


def test_number_amount_over_cap_cancels_before_any_card() -> None:
    rep, asked = _run_send("<number_1>", "3")
    assert rep.cancelled is True and rep.cancel_reason == "over_request_cap"
    assert asked == []


def test_number_amount_card_says_typed_by_you() -> None:
    rep, asked = _run_send("<number_1>", "0.8")
    assert rep.status == {"n1": "ok"} and rep.auto_approved == []
    assert len(asked) == 1
    card = rep.summaries["n1"]
    assert card["title"] == "Send 0.8 ETH"
    assert card["sources"]["amount"] == "typed by you"


def test_number_amount_under_auto_limit_is_auto_approved_like_typed_amount() -> None:
    rep, asked = _run_send("<number_1>", "0.2")
    assert rep.status == {"n1": "ok"}
    assert rep.auto_approved == ["n1"] and asked == []
