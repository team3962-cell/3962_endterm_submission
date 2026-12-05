"""FIX71 regression tests: signing and policy (red-team A-1, A-2, A-3, A-4, E-4)."""
from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from access_layer.core import FakeRpc, ModuleError, PolicyConfig, SignRequest, TokenCap, ToolContext
from access_layer.core.abi import SELECTORS, enc_uint
from access_layer.core.tokens import default_token_list
from access_layer.dag import DictEntry, Node, parse_dag, run_dag
from access_layer.dag.preview_state import (
    PLAIN_ETH_SEND_GAS,
    PREVIEW_CONTRACT_CALL_GAS,
    estimate_first_tx_gas,
)
from access_layer.policy import AutoApprover, Value, check_plan_against_request
from access_layer.tools import TOOLS as REAL_TOOLS

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
ALICE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
BOB = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"
USDC = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"

ADDRESS_BOOK = {"Alice": ALICE, "Bob": BOB}
POLICY = PolicyConfig(
    caps={
        "ETH": TokenCap(per_request=Decimal("5"), per_recipient=Decimal("5")),
        "USDC": TokenCap(per_request=Decimal("500"), per_recipient=Decimal("500")),
    },
    auto_approve_limit={"ETH": Decimal("0.05"), "USDC": Decimal("50")},
)


# ---------------------------------------------------------------------------
# A-4: Unrequested swap / swap_and_send refused with action_not_requested
# ---------------------------------------------------------------------------


def test_a4_unrequested_swap_refused() -> None:
    entries = [
        DictEntry(placeholder="<name_1>", value="Alice", origins={"user"}),
        DictEntry(placeholder="<name_2>", value="Bob", origins={"user"}),
        DictEntry(placeholder="<amount_1>", value="0.01", origins={"user"}),
        DictEntry(placeholder="<amount_2>", value="5", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
        DictEntry(placeholder="<currency_2>", value="USDC", origins={"user"}),
    ]
    nodes = [
        Node(id="n1", type="tool", call="check_registry(<name_2>)", parents=[]),
        Node(id="n2", type="tool", call="swap(<currency_1>, <currency_2>, <amount_1>)", parents=[]),
        Node(id="n3", type="tool", call="send(<output_1>, <amount_2>, <currency_2>)", parents=["n1"]),
    ]
    with pytest.raises(ModuleError) as exc_info:
        check_plan_against_request(
            nodes,
            entries,
            "send 0.01 ETH to Alice and 5 USDC to Bob",
            policy=POLICY,
            address_book=ADDRESS_BOOK,
        )
    assert exc_info.value.module == "policy.plan_request"
    assert exc_info.value.code == "action_not_requested"


def test_a4_unrequested_swap_and_send_refused() -> None:
    entries = [
        DictEntry(placeholder="<name_1>", value="Alice", origins={"user"}),
        DictEntry(placeholder="<name_2>", value="Bob", origins={"user"}),
        DictEntry(placeholder="<amount_1>", value="0.01", origins={"user"}),
        DictEntry(placeholder="<amount_2>", value="5", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
        DictEntry(placeholder="<currency_2>", value="USDC", origins={"user"}),
    ]
    nodes = [
        Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[]),
        Node(id="n2", type="tool", call="check_registry(<name_2>)", parents=[]),
        Node(
            id="n3",
            type="tool",
            call="swap_and_send(<currency_1>, <currency_2>, <amount_1>, <output_1>)",
            parents=["n1"],
        ),
        Node(id="n4", type="tool", call="send(<output_2>, <amount_2>, <currency_2>)", parents=["n2"]),
    ]
    with pytest.raises(ModuleError) as exc_info:
        check_plan_against_request(
            nodes,
            entries,
            "send 0.01 ETH to Alice and 5 USDC to Bob",
            policy=POLICY,
            address_book=ADDRESS_BOOK,
        )
    assert exc_info.value.module == "policy.plan_request"
    assert exc_info.value.code == "action_not_requested"


def test_a4_approval_word_does_not_unlock_unrequested_swap() -> None:
    entries = [
        DictEntry(placeholder="<amount_1>", value="10", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="USDC", origins={"user"}),
        DictEntry(placeholder="<currency_2>", value="ETH", origins={"user"}),
    ]
    nodes = [
        Node(id="n1", type="tool", call="approve(<currency_1>, 'uniswap', <amount_1>)", parents=[]),
        Node(id="n2", type="tool", call="swap(<currency_1>, <currency_2>, <amount_1>)", parents=["n1"]),
    ]
    with pytest.raises(ModuleError) as exc_info:
        check_plan_against_request(
            nodes,
            entries,
            "approve 10 USDC for uniswap for ETH",
            policy=POLICY,
            address_book=ADDRESS_BOOK,
        )
    assert exc_info.value.code == "action_not_requested"


@pytest.mark.parametrize(
    "request_text",
    [
        "swap 0.01 ETH for USDC",
        "exchange 0.01 ETH to USDC",
        "exchanging 0.01 ETH into USDC",
        "convert 0.01 ETH to USDC",
        "trade 0.01 ETH for USDC",
        "buy USDC with 0.01 ETH",
        "sell 0.01 ETH for USDC",
    ],
)
def test_a4_legitimate_swap_stems_allowed(request_text: str) -> None:
    entries = [
        DictEntry(placeholder="<amount_1>", value="0.01", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
        DictEntry(placeholder="<currency_2>", value="USDC", origins={"user"}),
    ]
    nodes = [Node(id="n1", type="tool", call="swap(<currency_1>, <currency_2>, <amount_1>)", parents=[])]
    check_plan_against_request(nodes, entries, request_text, policy=POLICY, address_book=ADDRESS_BOOK)


# ---------------------------------------------------------------------------
# A-2: Calculated values from math nodes are never auto-approved
# ---------------------------------------------------------------------------


def test_a2_auto_approver_rejects_calculated_user_amount() -> None:
    aa = AutoApprover(POLICY)
    ok, reason = aa.eligible(
        "send",
        {
            "to": Value(value=ALICE, origins=frozenset({"address_book"}), trusted=True),
            "amount": Value(value=Decimal("0.04"), origins=frozenset({"user"}), trusted=True, meta={"calculated": True}),
            "token": Value(value="ETH", origins=frozenset({"user"}), trusted=True),
        },
        "ETH",
        Decimal("0.04"),
    )
    assert ok is False
    assert "calculated" in reason.lower()


def test_a2_executor_math_on_user_placeholders_requires_card_click() -> None:
    rpc = FakeRpc(
        lambda m, p: hex(10 * 10**18)
        if m == "eth_getBalance"
        else (hex(10**9) if m in ("eth_gasPrice", "eth_maxPriorityFeePerGas") else "0x0")
    )
    entries = [
        DictEntry(placeholder="<name_1>", value="Alice", origins={"user"}),
        DictEntry(placeholder="<amount_1>", value=Decimal("0.01"), origins={"user"}),
        DictEntry(placeholder="<number_1>", value=Decimal("4"), origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]

    # Case 1: self-addition math(<amount_1> + <amount_1>)
    nodes_add = parse_dag(
        "nodes:\n"
        '  - {id: n1, type: tool, call: "check_registry(<name_1>)", parents: []}\n'
        '  - {id: n2, type: math, call: "math(<amount_1> + <amount_1>)", parents: []}\n'
        '  - {id: n3, type: tool, call: "send(<output_1>, <output_2>, <currency_1>)", parents: [n1, n2]}\n'
    )
    # Case 2: multiplier math(<amount_1> * <number_1>)
    nodes_mul = parse_dag(
        "nodes:\n"
        '  - {id: n1, type: tool, call: "check_registry(<name_1>)", parents: []}\n'
        '  - {id: n2, type: math, call: "math(<amount_1> * <number_1>)", parents: []}\n'
        '  - {id: n3, type: tool, call: "send(<output_1>, <output_2>, <currency_1>)", parents: [n1, n2]}\n'
    )

    for label, nodes in (("add", nodes_add), ("mul", nodes_mul)):
        asked: list[dict[str, Any]] = []
        ctx = ToolContext(
            run_id=f"fix71-a2-{label}",
            account=ACCOUNT,
            chain_id=31337,
            address_book=ADDRESS_BOOK,
            policy=POLICY,
            rpc=rpc,
            config={"auto_approver": AutoApprover(POLICY)},
        )
        rep = run_dag(
            nodes,
            entries,
            ctx,
            approve=lambda _n, summary, _sr: asked.append(summary) or True,
            submit=lambda _sid, _sr: {"status": "success", "hash": "0x" + "11" * 32},
            verify_receipt=False,
        )
        assert rep.status["n3"] == "ok"
        assert rep.auto_approved == []
        assert len(asked) == 1
        assert any("calculated" in line.lower() for line in asked[0]["lines"])


# ---------------------------------------------------------------------------
# A-3: Duplicate detection evaluates known math (and unwraps identity math)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "math_call",
    [
        "math(<amount_1>)",
        "math(<amount_1> * 1)",
        "math(<amount_1> / 1)",
        "math(<amount_1> + 0)",
        "math(<amount_1> - 0)",
    ],
)
def test_a3_duplicate_via_identity_or_equivalent_math_refused(math_call: str) -> None:
    entries = [
        DictEntry(placeholder="<name_1>", value="Alice", origins={"user"}),
        DictEntry(placeholder="<amount_1>", value="0.02", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]
    nodes = [
        Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[]),
        Node(id="n2", type="tool", call="send(<output_1>, <amount_1>, <currency_1>)", parents=["n1"]),
        Node(id="n3", type="math", call=math_call, parents=[]),
        Node(id="n4", type="tool", call="send(<output_1>, <output_3>, <currency_1>)", parents=["n1", "n3"]),
    ]
    with pytest.raises(ModuleError) as exc_info:
        check_plan_against_request(
            nodes,
            entries,
            "send 0.02 ETH to Alice",
            policy=POLICY,
            address_book=ADDRESS_BOOK,
        )
    assert exc_info.value.module == "policy.plan_request"
    assert exc_info.value.code == "duplicate_action"


def test_a3_duplicate_identity_math_over_runtime_balance_refused() -> None:
    entries = [
        DictEntry(placeholder="<name_1>", value="Alice", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]
    nodes = [
        Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[]),
        Node(id="n2", type="tool", call="get_bal(<currency_1>)", parents=[]),
        Node(id="n3", type="tool", call="send(<output_1>, <output_2>, <currency_1>)", parents=["n1", "n2"]),
        Node(id="n4", type="math", call="math(<output_2>)", parents=["n2"]),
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


def test_a3_distinct_math_amounts_not_false_duplicate() -> None:
    entries = [
        DictEntry(placeholder="<name_1>", value="Alice", origins={"user"}),
        DictEntry(placeholder="<amount_1>", value="0.02", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]
    nodes = [
        Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[]),
        Node(id="n2", type="tool", call="send(<output_1>, <amount_1>, <currency_1>)", parents=["n1"]),
        Node(id="n3", type="math", call="math(<amount_1> * 2)", parents=[]),
        Node(id="n4", type="tool", call="send(<output_1>, <output_3>, <currency_1>)", parents=["n1", "n3"]),
    ]
    check_plan_against_request(
        nodes,
        entries,
        "send 0.02 ETH and double that to Alice",
        policy=POLICY,
        address_book=ADDRESS_BOOK,
    )


# ---------------------------------------------------------------------------
# A-1: Count no-click spend before sending; release only if nothing was sent
# ---------------------------------------------------------------------------


def _pending_eth_rpc() -> FakeRpc:
    def handler(method: str, params: list[Any]) -> Any:
        if method == "eth_getBalance":
            return hex(10 * 10**18)
        if method in ("eth_gasPrice", "eth_maxPriorityFeePerGas"):
            return hex(10**9)
        if method == "eth_getBlockByNumber":
            return {"baseFeePerGas": hex(10**9), "number": "0x10"}
        if method == "eth_getTransactionReceipt":
            return None
        if method == "eth_getTransactionByHash":
            return {"hash": params[0], "from": ACCOUNT, "nonce": "0x1"}
        if method == "eth_getTransactionCount":
            return "0x1"
        return "0x1"

    return FakeRpc(handler)


def test_a1_three_pending_sends_charge_no_click_limit_on_first_run() -> None:
    """Three pending 0.05 ETH sends against a 0.05 limit: runs 2 and 3 must require a card."""
    aa = AutoApprover(POLICY)
    nodes = parse_dag(
        'nodes:\n  - {id: n1, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}\n'
    )
    entries = [
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins={"address_book"}),
        DictEntry(placeholder="<amount_1>", value=Decimal("0.05"), origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]

    results = []
    for i in range(1, 4):
        clicked: list[dict[str, Any]] = []
        ctx = ToolContext(
            run_id=f"a1-pending-{i}",
            account=ACCOUNT,
            chain_id=31337,
            policy=POLICY,
            rpc=_pending_eth_rpc(),
            config={"auto_approver": aa, "receipt_poll_timeout_s": 0, "receipt_poll_interval_s": 0},
        )
        rep = run_dag(
            nodes,
            entries,
            ctx,
            approve=lambda _n, summary, _sr: clicked.append(summary) or True,
            submit=lambda _nid, _sr, idx=i: {"status": "pending", "hash": "0x" + f"{idx:02d}" * 32},
            verify_receipt=True,
        )
        results.append((rep, clicked))

    # Run 1 auto-approves and reserves 0.05 ETH even though it ends tx_pending.
    assert results[0][0].cancel_reason == "tx_pending"
    assert results[0][0].auto_approved == ["n1"]
    assert results[0][1] == []

    # Runs 2 and 3 must show a card ("Over your no-click limit").
    for rep, clicked in results[1:]:
        assert rep.cancel_reason == "tx_pending"
        assert rep.auto_approved == []
        assert len(clicked) == 1
        assert any("Over your no-click limit:" in line for line in clicked[0]["lines"])


def test_a1_stopped_after_send_and_wallet_no_answer_keep_reservation() -> None:
    nodes = parse_dag(
        'nodes:\n  - {id: n1, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}\n'
    )
    entries = [
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins={"address_book"}),
        DictEntry(placeholder="<amount_1>", value=Decimal("0.05"), origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]

    # Scenario 1: Stop arrives after submit returns a pending hash
    aa_stop = AutoApprover(POLICY)
    stopped = {"flag": False}

    def submit_and_stop(_nid: str, _sr: SignRequest) -> dict[str, Any]:
        stopped["flag"] = True
        return {"status": "pending", "hash": "0x" + "aa" * 32}

    def check_cancelled() -> None:
        if stopped["flag"]:
            raise ModuleError("app", "stopped", "Run stopped by user.")

    rep1 = run_dag(
        nodes,
        entries,
        ToolContext(
            run_id="a1-stop-1",
            account=ACCOUNT,
            chain_id=31337,
            policy=POLICY,
            rpc=_pending_eth_rpc(),
            config={"auto_approver": aa_stop, "receipt_poll_timeout_s": 1.0, "receipt_poll_interval_s": 0.0},
        ),
        approve=lambda _n, _s, _sr: True,
        submit=submit_and_stop,
        verify_receipt=True,
        check_cancelled=check_cancelled,
    )
    assert rep1.cancel_reason == "tx_pending"
    assert rep1.auto_approved == ["n1"]

    clicked_after_stop: list[str] = []
    rep2 = run_dag(
        nodes,
        entries,
        ToolContext(
            run_id="a1-stop-2",
            account=ACCOUNT,
            chain_id=31337,
            policy=POLICY,
            rpc=_pending_eth_rpc(),
            config={"auto_approver": aa_stop},
        ),
        approve=lambda n, _s, _sr: clicked_after_stop.append(n.id) or True,
        submit=lambda _nid, _sr: {"status": "success", "hash": "0x" + "bb" * 32},
        verify_receipt=False,
    )
    assert rep2.auto_approved == []
    assert clicked_after_stop == ["n1"]

    # Scenario 2: wallet_no_answer (timeout without wallet_pending=False)
    aa_unanswered = AutoApprover(POLICY)
    rep_t1 = run_dag(
        nodes,
        entries,
        ToolContext(
            run_id="a1-timeout-1",
            account=ACCOUNT,
            chain_id=31337,
            policy=POLICY,
            rpc=_pending_eth_rpc(),
            config={"auto_approver": aa_unanswered},
        ),
        approve=lambda _n, _s, _sr: True,
        submit=lambda _nid, _sr: {"status": "error", "error": "timeout"},
        verify_receipt=False,
    )
    assert rep_t1.cancel_reason == "wallet_no_answer"

    clicked_after_timeout: list[str] = []
    rep_t2 = run_dag(
        nodes,
        entries,
        ToolContext(
            run_id="a1-timeout-2",
            account=ACCOUNT,
            chain_id=31337,
            policy=POLICY,
            rpc=_pending_eth_rpc(),
            config={"auto_approver": aa_unanswered},
        ),
        approve=lambda n, _s, _sr: clicked_after_timeout.append(n.id) or True,
        submit=lambda _nid, _sr: {"status": "success", "hash": "0x" + "cc" * 32},
        verify_receipt=False,
    )
    assert rep_t2.auto_approved == []
    assert clicked_after_timeout == ["n1"]


@pytest.mark.parametrize(
    "failure_mode,expected_reason",
    [
        ("rejected", "denied"),
        ("error_no_hash", "tx_failed"),
        ("approval_timeout", "approval_timeout"),
        ("not_connected", "not_connected"),
    ],
)
def test_a1_pre_broadcast_failures_release_reservation(failure_mode: str, expected_reason: str) -> None:
    aa = AutoApprover(POLICY)
    nodes = parse_dag(
        'nodes:\n  - {id: n1, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}\n'
    )
    entries = [
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins={"address_book"}),
        DictEntry(placeholder="<amount_1>", value=Decimal("0.05"), origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]

    def failing_submit(_nid: str, _sr: SignRequest) -> dict[str, Any]:
        if failure_mode == "rejected":
            return {"status": "rejected", "error": "user denied"}
        if failure_mode == "error_no_hash":
            return {"status": "error", "error": "wallet rpc error"}
        if failure_mode == "approval_timeout":
            return {"status": "error", "error": "timeout", "wallet_pending": False}
        raise ModuleError("bridge", "not_connected", "no wallet page connected")

    rep1 = run_dag(
        nodes,
        entries,
        ToolContext(
            run_id=f"a1-rel-1-{failure_mode}",
            account=ACCOUNT,
            chain_id=31337,
            policy=POLICY,
            rpc=_pending_eth_rpc(),
            config={"auto_approver": aa},
        ),
        approve=lambda _n, _s, _sr: True,
        submit=failing_submit,
        verify_receipt=False,
    )
    assert rep1.cancelled is True
    assert rep1.cancel_reason == expected_reason

    # Budget must have been released: a follow-up 0.05 ETH send still auto-approves.
    clicked: list[str] = []
    rep2 = run_dag(
        nodes,
        entries,
        ToolContext(
            run_id=f"a1-rel-2-{failure_mode}",
            account=ACCOUNT,
            chain_id=31337,
            policy=POLICY,
            rpc=_pending_eth_rpc(),
            config={"auto_approver": aa},
        ),
        approve=lambda n, _s, _sr: clicked.append(n.id) or True,
        submit=lambda _nid, _sr: {"status": "success", "hash": "0x" + "dd" * 32},
        verify_receipt=False,
    )
    assert rep2.status == {"n1": "ok"}
    assert rep2.auto_approved == ["n1"]
    assert clicked == []


# ---------------------------------------------------------------------------
# E-4: No eth_estimateGas in previews or plain ETH pre-card gas reserve
# ---------------------------------------------------------------------------


def _recording_rpc(
    *,
    eth_wei: int = 10 * 10**18,
    usdc_base: int = 100 * 10**6,
    base_fee: int = 10 * 10**9,
    priority_fee: int = 1 * 10**9,
) -> tuple[FakeRpc, list[str]]:
    methods: list[str] = []

    def handler(method: str, params: list[Any]) -> Any:
        methods.append(method)
        if method == "eth_chainId":
            return hex(31337)
        if method == "eth_getBalance":
            return hex(eth_wei)
        if method == "eth_gasPrice":
            return hex(base_fee)
        if method == "eth_feeHistory":
            return {"oldestBlock": "0x1", "baseFeePerGas": [hex(base_fee), hex(base_fee)], "gasUsedRatio": [0.5]}
        if method == "eth_maxPriorityFeePerGas":
            return hex(priority_fee)
        if method == "eth_getCode":
            return "0x6000"
        if method == "eth_call":
            data = str(params[0].get("data", ""))
            if data.startswith(SELECTORS["balanceOf(address)"]):
                return "0x" + enc_uint(usdc_base)
            if data.startswith(SELECTORS["allowance(address,address)"]):
                return "0x" + enc_uint(0)
        if method == "eth_estimateGas":
            raise AssertionError("eth_estimateGas must not be called")
        raise AssertionError(f"unexpected RPC method: {method}")

    return FakeRpc(handler), methods


def test_e4_preview_eth_send_and_contract_call_never_call_estimate_gas() -> None:
    # 1. Plain ETH preview -> uses PLAIN_ETH_SEND_GAS (21,000), keeps fee lookups
    rpc_eth, methods_eth = _recording_rpc()
    ctx_eth = ToolContext(
        run_id="e4-prev-eth",
        account=ACCOUNT,
        chain_id=31337,
        tokens=default_token_list(),
        address_book=ADDRESS_BOOK,
        policy=POLICY,
        rpc=rpc_eth,
    )
    rep_eth = run_dag(
        [Node(id="n1", type="tool", call="send(<crypto_address_1>, <amount_1>, <currency_1>)", parents=[])],
        [
            DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins={"address_book"}),
            DictEntry(placeholder="<amount_1>", value="0.05", origins={"user"}),
            DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
        ],
        ctx_eth,
        REAL_TOOLS,
        preview=True,
    )
    assert rep_eth.errors == []
    assert "eth_estimateGas" not in methods_eth
    assert "eth_gasPrice" in methods_eth or "eth_feeHistory" in methods_eth
    # 21,000 * (2*10 + 1) gwei = 0.000441 ETH -> "up to about 0.00044 ETH"
    assert any("0.00044 ETH" in line for line in rep_eth.summaries["n1"]["lines"])

    # 2. Contract call preview (ERC-20 send) -> uses PREVIEW_CONTRACT_CALL_GAS (120,000), no eth_estimateGas
    rpc_erc20, methods_erc20 = _recording_rpc()
    ctx_erc20 = ToolContext(
        run_id="e4-prev-erc20",
        account=ACCOUNT,
        chain_id=31337,
        tokens=default_token_list(),
        address_book=ADDRESS_BOOK,
        policy=POLICY,
        rpc=rpc_erc20,
    )
    rep_erc20 = run_dag(
        [Node(id="n1", type="tool", call="send(<crypto_address_1>, <amount_1>, <currency_1>)", parents=[])],
        [
            DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins={"address_book"}),
            DictEntry(placeholder="<amount_1>", value="10", origins={"user"}),
            DictEntry(placeholder="<currency_1>", value="USDC", origins={"user"}),
        ],
        ctx_erc20,
        REAL_TOOLS,
        preview=True,
    )
    assert rep_erc20.errors == []
    assert "eth_estimateGas" not in methods_erc20
    # 120,000 * 21 gwei = 0.00252 ETH -> "up to about 0.0025 ETH"
    assert any("0.0025 ETH" in line for line in rep_erc20.summaries["n1"]["lines"])


def test_e4_native_eth_gas_reserve_uses_21000_without_estimate_gas() -> None:
    bal_wei = 5 * 10**17  # 0.5 ETH
    base_fee = 10 * 10**9
    tip = 1 * 10**9
    rpc, methods = _recording_rpc(eth_wei=bal_wei, base_fee=base_fee, priority_fee=tip)

    dag = parse_dag(
        "nodes:\n"
        '  - {id: n1, type: tool, call: "get_bal(<currency_1>)", parents: []}\n'
        '  - {id: n2, type: tool, call: "send(<crypto_address_1>, <output_1>, <currency_1>)", parents: [n1]}\n'
    )
    entries = [
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins={"user"}),
    ]
    submitted: list[SignRequest] = []
    rep = run_dag(
        dag,
        entries,
        ToolContext(
            run_id="e4-reserve",
            account=ACCOUNT,
            chain_id=31337,
            tokens=default_token_list(),
            policy=POLICY,
            rpc=rpc,
        ),
        REAL_TOOLS,
        approve=lambda _n, _s, _sr: True,
        submit=lambda _sid, sr: submitted.append(sr) or {"status": "success"},
        verify_receipt=False,
    )
    assert not rep.cancelled
    assert "eth_estimateGas" not in methods
    assert "eth_feeHistory" in methods
    expected_fee_wei = PLAIN_ETH_SEND_GAS * (2 * base_fee + tip)
    assert int(submitted[0].tx["value"], 16) == bal_wei - expected_fee_wei

    # Direct helper check for plain ETH vs contract call constants
    rpc_direct, methods_direct = _recording_rpc(base_fee=base_fee, priority_fee=tip)
    sr_eth = SignRequest(kind="transaction", chain_id=31337, summary="send", tx={"to": ALICE, "value": "0x1", "data": "0x"})
    sr_call = SignRequest(kind="transaction", chain_id=31337, summary="call", tx={"to": USDC, "value": "0x0", "data": "0x095ea7b3"})
    _, fee_eth = estimate_first_tx_gas(rpc_direct, ACCOUNT, sr_eth)
    _, fee_call = estimate_first_tx_gas(rpc_direct, ACCOUNT, sr_call)
    assert "eth_estimateGas" not in methods_direct
    assert fee_eth == Decimal(PLAIN_ETH_SEND_GAS * (2 * base_fee + tip)) / Decimal(10**18)
    assert fee_call == Decimal(PREVIEW_CONTRACT_CALL_GAS * (2 * base_fee + tip)) / Decimal(10**18)
