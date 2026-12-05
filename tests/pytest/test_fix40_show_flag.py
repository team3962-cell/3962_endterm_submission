"""Tests for FIX40: optional `show` flag on plan nodes."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Optional

import pytest

from access_layer.app.messages import build_messages
from access_layer.core import FakeRpc, ModuleError, PolicyConfig, SignRequest, TokenCap, ToolContext
from access_layer.core.abi import SELECTORS, enc_uint
from access_layer.dag import DictEntry, Node, parse_dag, run_dag
from access_layer.front import plan
from access_layer.front.tagger import TaggedRequest

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
ALICE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
REPO_ROOT = (Path(__file__).resolve().parents[2] / "source")


def _make_rpc(
    txs: dict[str, dict[str, Any]],
    *,
    eth_balance_wei: int = 2 * 10**18,
) -> FakeRpc:
    def handler(method: str, params: list[Any]) -> Any:
        if method == "eth_chainId":
            return "0x1"
        if method == "eth_getBalance":
            return hex(eth_balance_wei)
        if method == "eth_getTransactionByHash":
            return txs.get(params[0])
        if method == "eth_getTransactionReceipt":
            if params[0] not in txs:
                return None
            return {"status": "0x1", "blockNumber": "0x1", "gasUsed": "0x5208"}
        if method == "eth_call":
            call_obj = params[0] if params else {}
            data = str(call_obj.get("data", "")).lower()
            if data.startswith(SELECTORS["balanceOf(address)"]):
                return "0x" + enc_uint(1000 * 10**6)
            return "0x" + enc_uint(0)
        if method == "eth_gasPrice":
            return hex(20 * 10**9)
        if method == "eth_estimateGas":
            return hex(21000)
        if method == "eth_getTransactionCount":
            return "0x1"
        if method == "eth_getCode":
            return "0x6000"
        raise AssertionError(f"unexpected RPC call: {method} {params!r}")

    return FakeRpc(handler)


def _record_submit(txs: dict[str, dict[str, Any]], recorded: list[tuple[str, SignRequest]] | None = None) -> Callable[[str, SignRequest], dict[str, Any]]:
    counter = 0

    def _submit(node_id: str, sr: SignRequest) -> dict[str, Any]:
        nonlocal counter
        counter += 1
        if recorded is not None:
            recorded.append((node_id, sr))
        tx_hash = f"0xcd{counter:062x}"
        if sr.tx is not None:
            txs[tx_hash] = {
                "from": ACCOUNT,
                "to": sr.tx["to"],
                "value": sr.tx["value"],
                "input": sr.tx["data"],
            }
        return {
            "id": f"run:{node_id}",
            "status": "success",
            "hash": tx_hash,
            "receipt": {"status": "success", "blockNumber": "1", "gasUsed": "21000"},
            "signature": None,
            "error": None,
            "account": ACCOUNT,
        }

    return _submit


def _policy() -> PolicyConfig:
    return PolicyConfig(
        caps={"ETH": TokenCap(per_request="5.0", per_recipient="5.0")},
        auto_approve_limit={},
    )


def test_parser_show_flag_valid_and_invalid():
    nodes = parse_dag(
        """
nodes:
  - {id: n1, type: tool, call: "get_bal(<currency_1>)", parents: [], show: true}
  - {id: n2, type: math, call: "math(<output_1> / 2)", parents: [n1], show: false}
  - {id: n3, type: cond, call: "math(<output_2> > 0)", parents: [n2]}
  - {id: n4, type: cond, call: "math(<output_2> <= 0)", parents: [n2], show: null}
"""
    )
    assert nodes[0].show is True
    assert nodes[1].show is False
    assert nodes[2].show is None
    assert nodes[3].show is None

    for bad_val in ('"yes"', '"true"', "1", "0", '"null"'):
        bad_yaml = f'nodes:\n  - {{id: n1, type: tool, call: "get_bal(<currency_1>)", parents: [], show: {bad_val}}}\n'
        with pytest.raises(ModuleError) as exc_info:
            parse_dag(bad_yaml)
        assert exc_info.value.code == "bad_node"


def test_balance_then_send_half_with_show_true():
    txs: dict[str, dict[str, Any]] = {}
    rpc = _make_rpc(txs, eth_balance_wei=int(Decimal("2.0") * 10**18))
    entries = [
        DictEntry(placeholder="<currency_1>", value="ETH", origins=frozenset({"user"})),
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins=frozenset({"address_book"})),
    ]
    nodes = [
        Node(id="n1", type="tool", call="get_bal(<currency_1>)", parents=[], show=True),
        Node(id="n2", type="math", call="math(<output_1> / 2)", parents=["n1"]),
        Node(id="n3", type="tool", call="send(<crypto_address_1>, <output_2>, <currency_1>)", parents=["n2"]),
    ]
    ctx = ToolContext(rpc=rpc, account=ACCOUNT, chain_id=1, policy=_policy(), run_id="run-1")
    report = run_dag(nodes, entries, ctx, approve=lambda *_: True, submit=_record_submit(txs))

    msgs = build_messages(nodes, report, entries, {"Alice": ALICE})
    assert len(msgs) == 2
    assert msgs[0]["kind"] == "answer"
    assert msgs[0]["step"] == "n1"
    assert msgs[0]["text"] == "You have 2 ETH in your wallet."
    assert msgs[1]["kind"] == "action"
    assert msgs[1]["step"] == "n3"
    assert "Done! I sent 1 ETH" in msgs[1]["text"]
    assert "Alice" in msgs[1]["text"]


def test_plan_without_flags_matches_fix39():
    txs: dict[str, dict[str, Any]] = {}
    rpc = _make_rpc(txs, eth_balance_wei=int(Decimal("2.0") * 10**18))
    entries = [
        DictEntry(placeholder="<currency_1>", value="ETH", origins=frozenset({"user"})),
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins=frozenset({"address_book"})),
    ]
    nodes = [
        Node(id="n1", type="tool", call="get_bal(<currency_1>)", parents=[]),
        Node(id="n2", type="math", call="math(<output_1> / 2)", parents=["n1"]),
        Node(id="n3", type="tool", call="send(<crypto_address_1>, <output_2>, <currency_1>)", parents=["n2"]),
    ]
    ctx = ToolContext(rpc=rpc, account=ACCOUNT, chain_id=1, policy=_policy(), run_id="run-1")
    report = run_dag(nodes, entries, ctx, approve=lambda *_: True, submit=_record_submit(txs))

    msgs = build_messages(nodes, report, entries, {"Alice": ALICE})
    assert len(msgs) == 1
    assert msgs[0]["kind"] == "action"
    assert msgs[0]["step"] == "n3"


def test_show_false_on_unused_leaf_still_shown():
    rpc = _make_rpc({}, eth_balance_wei=int(Decimal("1.5") * 10**18))
    entries = [DictEntry(placeholder="<currency_1>", value="ETH", origins=frozenset({"user"}))]
    nodes = [Node(id="n1", type="tool", call="get_bal(<currency_1>)", parents=[], show=False)]
    ctx = ToolContext(rpc=rpc, account=ACCOUNT, chain_id=1, policy=_policy(), run_id="run-1")
    report = run_dag(nodes, entries, ctx)

    msgs = build_messages(nodes, report, entries, {})
    assert len(msgs) == 1
    assert msgs[0]["kind"] == "answer"
    assert msgs[0]["step"] == "n1"
    assert "1.5 ETH" in msgs[0]["text"]


def test_no_duplicates_with_show_true_on_signing_and_leaf():
    txs: dict[str, dict[str, Any]] = {}
    rpc = _make_rpc(txs, eth_balance_wei=int(Decimal("1.5") * 10**18))
    entries = [
        DictEntry(placeholder="<currency_1>", value="ETH", origins=frozenset({"user"})),
        DictEntry(placeholder="<amount_1>", value="0.5", origins=frozenset({"user"})),
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins=frozenset({"address_book"})),
    ]
    nodes = [
        Node(id="n1", type="tool", call="get_bal(<currency_1>)", parents=[], show=True),
        Node(id="n2", type="tool", call="send(<crypto_address_1>, <amount_1>, <currency_1>)", parents=[], show=True),
    ]
    ctx = ToolContext(rpc=rpc, account=ACCOUNT, chain_id=1, policy=_policy(), run_id="run-1")
    report = run_dag(nodes, entries, ctx, approve=lambda *_: True, submit=_record_submit(txs))

    msgs = build_messages(nodes, report, entries, {"Alice": ALICE})
    assert len(msgs) == 2
    assert [m["step"] for m in msgs] == ["n1", "n2"]
    assert msgs[0]["kind"] == "answer"
    assert msgs[1]["kind"] == "action"


def test_show_false_on_send_still_shown():
    txs: dict[str, dict[str, Any]] = {}
    rpc = _make_rpc(txs)
    entries = [
        DictEntry(placeholder="<amount_1>", value="0.1", origins=frozenset({"user"})),
        DictEntry(placeholder="<currency_1>", value="ETH", origins=frozenset({"user"})),
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins=frozenset({"address_book"})),
    ]
    nodes = [
        Node(id="n1", type="tool", call="send(<crypto_address_1>, <amount_1>, <currency_1>)", parents=[], show=False),
    ]
    ctx = ToolContext(rpc=rpc, account=ACCOUNT, chain_id=1, policy=_policy(), run_id="run-1")
    report = run_dag(nodes, entries, ctx, approve=lambda *_: True, submit=_record_submit(txs))

    msgs = build_messages(nodes, report, entries, {"Alice": ALICE})
    assert len(msgs) == 1
    assert msgs[0]["kind"] == "action"
    assert "Done! I sent 0.1 ETH to Alice" in msgs[0]["text"]


def test_show_true_on_cond_and_ask_user_produces_no_message():
    rpc = _make_rpc({}, eth_balance_wei=int(Decimal("3.0") * 10**18))
    entries = [
        DictEntry(placeholder="<currency_1>", value="ETH", origins=frozenset({"user"})),
        DictEntry(placeholder="<number_1>", value="1", origins=frozenset({"user"})),
    ]
    nodes = [
        Node(id="n1", type="tool", call="get_bal(<currency_1>)", parents=[], show=True),
        Node(id="n2", type="cond", call="math(<output_1> > <number_1>)", parents=["n1"], show=True),
        Node(id="n3", type="cond", call="math(<output_1> <= <number_1>)", parents=["n1"], show=True),
        Node(id="n4", type="tool", call='ask_user("Continue?")', parents=["n2"], show=True),
    ]
    ctx = ToolContext(rpc=rpc, account=ACCOUNT, chain_id=1, policy=_policy(), run_id="run-1", ask_user=lambda _q: "yes")
    report = run_dag(nodes, entries, ctx)

    msgs = build_messages(nodes, report, entries, {})
    assert len(msgs) == 1
    assert msgs[0]["step"] == "n1"
    assert msgs[0]["kind"] == "answer"


def test_show_flag_never_changes_execution():
    entries = [
        DictEntry(placeholder="<currency_1>", value="ETH", origins=frozenset({"user"})),
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins=frozenset({"address_book"})),
    ]
    nodes_plain = [
        Node(id="n1", type="tool", call="get_bal(<currency_1>)", parents=[]),
        Node(id="n2", type="math", call="math(<output_1> / 2)", parents=["n1"]),
        Node(id="n3", type="tool", call="send(<crypto_address_1>, <output_2>, <currency_1>)", parents=["n2"]),
    ]
    nodes_flagged = [
        Node(id="n1", type="tool", call="get_bal(<currency_1>)", parents=[], show=True),
        Node(id="n2", type="math", call="math(<output_1> / 2)", parents=["n1"], show=True),
        Node(id="n3", type="tool", call="send(<crypto_address_1>, <output_2>, <currency_1>)", parents=["n2"], show=False),
    ]

    txs1: dict[str, dict[str, Any]] = {}
    reqs1: list[tuple[str, SignRequest]] = []
    rep1 = run_dag(
        nodes_plain,
        entries,
        ToolContext(rpc=_make_rpc(txs1), account=ACCOUNT, chain_id=1, policy=_policy(), run_id="run-a"),
        approve=lambda *_: True,
        submit=_record_submit(txs1, reqs1),
    )

    txs2: dict[str, dict[str, Any]] = {}
    reqs2: list[tuple[str, SignRequest]] = []
    rep2 = run_dag(
        nodes_flagged,
        entries,
        ToolContext(rpc=_make_rpc(txs2), account=ACCOUNT, chain_id=1, policy=_policy(), run_id="run-b"),
        approve=lambda *_: True,
        submit=_record_submit(txs2, reqs2),
    )

    assert rep1.order == rep2.order
    assert rep1.status == rep2.status
    assert [(sid, sr.tx, sr.typed_data) for sid, sr in reqs1] == [
        (sid, sr.tx, sr.typed_data) for sid, sr in reqs2
    ]


def test_planner_accepts_dag_with_show_flag():
    entries = [
        DictEntry(placeholder="<currency_1>", value="ETH", origins=frozenset({"user"})),
        DictEntry(placeholder="<name_1>", value="Alice", origins=frozenset({"user"})),
    ]
    turns = iter([
        'action: lookup\ncalls:\n  - "check_registry(<name_1>)"',
        (
            'action: dag\n'
            'thought: "Show ETH balance and send half to <name_1>."\n'
            'nodes:\n'
            '  - {id: n1, type: tool, call: "get_bal(<currency_1>)", parents: [], show: true}\n'
            '  - {id: n2, type: math, call: "math(<output_1> / 2)", parents: [n1]}\n'
            '  - {id: n3, type: tool, call: "send(<crypto_address_1>, <output_2>, <currency_1>)", parents: [n2]}'
        ),
    ])
    tagged = TaggedRequest(
        text="<user>Tell me my <currency_1> balance, then send half of it to <name_1>.</user>",
        entries=entries,
    )
    res = plan(
        tagged,
        {"Alice": ALICE},
        lambda _msgs: next(turns),
        lambda _q, opts: opts[0],
    )
    assert len(res.nodes) == 3
    assert res.nodes[0].show is True
    assert res.nodes[1].show is None
    assert res.nodes[2].show is None


def test_prompt_contains_show_flag_and_balance_then_send_example():
    one_model = (REPO_ROOT / "prompts" / "one_model.txt").read_text(encoding="utf-8")
    assert "show: true" in one_model
    assert "get_bal(<currency_1>)" in one_model
    assert "half of it" in one_model or "half" in one_model

    one_head = (REPO_ROOT / "prompts" / "parts" / "one_head.txt").read_text(encoding="utf-8")
    assert "show: true" in one_head
    assert "get_bal(<currency_1>)" in one_head
