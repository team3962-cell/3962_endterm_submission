"""Tests for FIX39 part A: deterministic chat messages and contact/explain planner rules."""
from __future__ import annotations

import logging
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Optional

import pytest

from access_layer.app import AppSession
from access_layer.app.messages import build_messages
from access_layer.bridge import BridgePrompt
from access_layer.core import FakeRpc, ModuleError, PolicyConfig, SignRequest, TokenCap, ToolContext
from access_layer.core.abi import SELECTORS, enc_uint
from access_layer.dag import DictEntry, Node, run_dag
from access_layer.front import plan, tag_request
from access_layer.front.tagger import TaggedRequest

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
ALICE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
USDT_MAINNET = "0xdAC17F958D2ee523a2206206994597C13D831ec7"
UNISWAP_V2_ROUTER = "0x7a250d5630B4cF539739dF2C5dAcb4c659F2488D"
REPO_ROOT = (Path(__file__).resolve().parents[2] / "source")


class _FakeBridge:
    def __init__(
        self,
        prompts: list[BridgePrompt],
        *,
        on_submit: Optional[Callable[[str, str, SignRequest], dict[str, Any]]] = None,
    ) -> None:
        self._prompts = list(prompts)
        self.on_submit = on_submit
        self.statuses: list[tuple[str, str, dict[str, Any]]] = []
        self.questions: list[tuple[str, str, list[str]]] = []
        self.submitted: list[tuple[str, str, SignRequest]] = []
        self.run_records: list[tuple[str, dict[str, Any]]] = []
        self.ended: list[str] = []
        self.forgotten: list[str] = []

    def next_prompt(self, timeout: Optional[float] = None) -> BridgePrompt:
        if not self._prompts:
            raise ModuleError("bridge", "stopped", "no more prompts")
        return self._prompts.pop(0)

    def begin_run(self, run_id: str, account: Optional[str] = None, chain_id: Optional[int] = None) -> None:
        pass

    def end_run(self, run_id: str) -> None:
        self.ended.append(run_id)

    def cancel_reason(self, run_id: str) -> Optional[tuple[str, str]]:
        return None

    def send_status(self, run_id: str, phase: str, detail: Optional[dict[str, Any]] = None) -> None:
        self.statuses.append((run_id, phase, detail or {}))

    def ask_question(self, run_id: str, text: str, options: list[str]) -> Optional[str]:
        self.questions.append((run_id, text, list(options)))
        return options[0] if options else None

    def ask_text(self, run_id: str, text: str) -> Optional[str]:
        return None

    def submit(self, run_id: str, node_id: str, sign_request: SignRequest) -> dict[str, Any]:
        self.submitted.append((run_id, node_id, sign_request))
        if self.on_submit is not None:
            return self.on_submit(run_id, node_id, sign_request)
        return {
            "id": f"{run_id}:{node_id}",
            "status": "success",
            "hash": "0x" + "ab" * 32,
            "receipt": {"status": "success", "blockNumber": "1", "gasUsed": "21000"},
            "signature": None,
            "error": None,
            "account": ACCOUNT,
        }

    def send_run_record(self, run_id: str, record: dict[str, Any]) -> None:
        self.run_records.append((run_id, record))

    def forget_run(self, run_id: str) -> None:
        self.forgotten.append(run_id)


def _make_rpc(
    txs: dict[str, dict[str, Any]],
    *,
    chain_id_hex: str = "0x7a69",
    eth_balance_wei: int = 10 * 10**18,
    usdt_allowance: int = 0,
) -> FakeRpc:
    def handler(method: str, params: list[Any]) -> Any:
        if method == "eth_chainId":
            return chain_id_hex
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
            if data.startswith(SELECTORS["allowance(address,address)"]):
                return "0x" + enc_uint(usdt_allowance)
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


def _record_submit(txs: dict[str, dict[str, Any]]) -> Callable[[str, str, SignRequest], dict[str, Any]]:
    counter = 0

    def _submit(run_id: str, node_id: str, sr: SignRequest) -> dict[str, Any]:
        nonlocal counter
        counter += 1
        tx_hash = f"0xab{counter:062x}"
        if sr.tx is not None:
            txs[tx_hash] = {
                "from": ACCOUNT,
                "to": sr.tx["to"],
                "value": sr.tx["value"],
                "input": sr.tx["data"],
            }
        return {
            "id": f"{run_id}:{node_id}",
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
        caps={
            "ETH": TokenCap(per_request="5.0", per_recipient="5.0"),
            "USDT": TokenCap(per_request="500.0", per_recipient="500.0"),
        },
        auto_approve_limit={},
    )


def test_send_done_action_message_with_contact_and_hash():
    txs: dict[str, dict[str, Any]] = {}
    rpc = _make_rpc(txs)
    entries = [
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins=frozenset({"address_book"})),
        DictEntry(placeholder="<amount_1>", value="0.01", origins=frozenset({"user"})),
        DictEntry(placeholder="<currency_1>", value="ETH", origins=frozenset({"user"})),
    ]
    nodes = [Node(id="n1", type="tool", call="send(<crypto_address_1>, <amount_1>, <currency_1>)", parents=[])]
    ctx = ToolContext(rpc=rpc, account=ACCOUNT, chain_id=31337, policy=_policy(), run_id="run-1")
    report = run_dag(nodes, entries, ctx, approve=lambda *_: True, submit=lambda sid, sr: _record_submit(txs)("r1", sid, sr))

    msgs = build_messages(nodes, report, entries, {"Alice": ALICE})
    assert len(msgs) == 1
    m = msgs[0]
    assert m["kind"] == "action"
    assert m["step"] == "n1"
    assert m["source"] is None
    assert m["untrusted"] is False
    assert "Done! I sent 0.01 ETH to Alice" in m["text"]
    assert "0x7099" in m["text"] and "79C8" in m["text"]
    assert ALICE not in m["text"]
    assert "Transaction 0xab" in m["text"]


def test_get_bal_alone_and_feeding_send():
    txs: dict[str, dict[str, Any]] = {}
    rpc = _make_rpc(txs, eth_balance_wei=int(Decimal("1.25") * 10**18))
    entries = [
        DictEntry(placeholder="<currency_1>", value="ETH", origins=frozenset({"user"})),
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins=frozenset({"address_book"})),
    ]
    ctx = ToolContext(rpc=rpc, account=ACCOUNT, chain_id=31337, policy=_policy(), run_id="run-1")

    bal_only = [Node(id="n1", type="tool", call="get_bal(<currency_1>)", parents=[])]
    rep1 = run_dag(bal_only, entries, ctx)
    msgs1 = build_messages(bal_only, rep1, entries, {"Alice": ALICE})
    assert len(msgs1) == 1
    assert msgs1[0]["kind"] == "answer"
    assert msgs1[0]["text"] == "You have 1.25 ETH in your wallet."

    bal_to_send = [
        Node(id="n1", type="tool", call="get_bal(<currency_1>)", parents=[]),
        Node(id="n2", type="math", call="math(<output_1> / 2)", parents=["n1"]),
        Node(id="n3", type="tool", call="send(<crypto_address_1>, <output_2>, <currency_1>)", parents=["n2"]),
    ]
    rep2 = run_dag(bal_to_send, entries, ctx, approve=lambda *_: True, submit=lambda sid, sr: _record_submit(txs)("r2", sid, sr))
    msgs2 = build_messages(bal_to_send, rep2, entries, {"Alice": ALICE})
    assert len(msgs2) == 1
    assert msgs2[0]["kind"] == "action"
    assert msgs2[0]["step"] == "n3"


def test_check_registry_leaf_message_and_planner_rules():
    rpc = _make_rpc({})
    entries = [DictEntry(placeholder="<name_1>", value="Alice", origins=frozenset({"user"}))]
    nodes = [Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[])]
    ctx = ToolContext(rpc=rpc, account=ACCOUNT, chain_id=31337, policy=_policy(), address_book={"Alice": ALICE}, run_id="run-1")
    report = run_dag(nodes, entries, ctx)
    msgs = build_messages(nodes, report, entries, {"Alice": ALICE})
    assert len(msgs) == 1
    assert msgs[0]["kind"] == "answer"
    assert "Alice" in msgs[0]["text"]
    assert ALICE in msgs[0]["text"]

    # Planner accepts lookup followed by single-leaf check_registry(<name_1>)
    turns = iter([
        'action: lookup\ncalls:\n  - "check_registry(<name_1>)"',
        'action: dag\nthought: "Return Alice address."\nnodes:\n  - {id: n1, type: tool, call: "check_registry(<name_1>)", parents: []}',
    ])
    tagged_q = TaggedRequest(text="<user>What is <name_1>'s address?</user>", entries=entries)
    res = plan(
        tagged_q,
        {"Alice": ALICE},
        lambda _msgs: next(turns),
        lambda _q, opts: opts[0],
    )
    assert len(res.nodes) == 1
    assert res.nodes[0].call == "check_registry(<name_1>)"

    # Planner still refuses check_registry feeding a send
    bad_dag_feed = (
        'action: dag\nthought: "bad"\nnodes:\n'
        '  - {id: n1, type: tool, call: "check_registry(<name_1>)", parents: []}\n'
        '  - {id: n2, type: tool, call: "send(<output_1>, <amount_1>, <currency_1>)", parents: ["n1"]}'
    )
    bad_entries = [
        DictEntry(placeholder="<name_1>", value="Alice", origins=frozenset({"user"})),
        DictEntry(placeholder="<amount_1>", value="1", origins=frozenset({"user"})),
        DictEntry(placeholder="<currency_1>", value="ETH", origins=frozenset({"user"})),
    ]
    with pytest.raises(ModuleError):
        plan(
            TaggedRequest(text="<user>send <amount_1> <currency_1> to <name_1></user>", entries=bad_entries),
            {"Alice": ALICE},
            lambda _m: bad_dag_feed,
            lambda _q, opts: opts[0],
        )

    # Planner still refuses check_registry with a parent
    bad_dag_parent = (
        'action: dag\nthought: "bad"\nnodes:\n'
        '  - {id: n1, type: tool, call: "get_bal(<currency_1>)", parents: []}\n'
        '  - {id: n2, type: tool, call: "check_registry(<name_1>)", parents: ["n1"]}'
    )
    with pytest.raises(ModuleError):
        plan(
            TaggedRequest(text="<user>check bal and <name_1></user>", entries=bad_entries),
            {"Alice": ALICE},
            lambda _m: bad_dag_parent,
            lambda _q, opts: opts[0],
        )


def test_websearch_and_doc_search_text_leaf_messages():
    rpc = _make_rpc({})
    ctx = ToolContext(
        rpc=rpc,
        account=ACCOUNT,
        chain_id=31337,
        policy=_policy(),
        run_id="run-1",
        attachments={"<doc_1>": "Invoice total is 42 USDC."},
        search=lambda _q: "Ethereum is a decentralized smart contract platform.",
        fetch_url=lambda _u: "Ethereum is a decentralized smart contract platform.",
        extract=lambda text, _desc, _t: text,
    )
    web_nodes = [Node(id="n1", type="tool", call='websearch("what is ethereum", \'text\', "explain ethereum")', parents=[])]
    rep_web = run_dag(web_nodes, [], ctx)
    msgs_web = build_messages(web_nodes, rep_web, [], {})
    assert len(msgs_web) == 1
    assert msgs_web[0]["kind"] == "answer"
    assert msgs_web[0]["source"] == "web"
    assert msgs_web[0]["untrusted"] is True
    assert msgs_web[0]["text"].startswith("Here's what I found on the web: ")

    doc_nodes = [Node(id="n1", type="tool", call='doc_search(<doc_1>, \'text\', "summary of invoice")', parents=[])]
    rep_doc = run_dag(doc_nodes, [], ctx)
    msgs_doc = build_messages(doc_nodes, rep_doc, [], {})
    assert len(msgs_doc) == 1
    assert msgs_doc[0]["kind"] == "answer"
    assert msgs_doc[0]["source"] == "document"
    assert msgs_doc[0]["untrusted"] is True
    assert msgs_doc[0]["text"] and not msgs_doc[0]["text"].startswith("Your document says:")


def test_preview_and_approve_usdt_with_existing_allowance():
    txs: dict[str, dict[str, Any]] = {}
    rpc = _make_rpc(txs, chain_id_hex="0x7a69", usdt_allowance=5 * 10**6)
    entries = [
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins=frozenset({"address_book"})),
        DictEntry(placeholder="<amount_1>", value="0.01", origins=frozenset({"user"})),
        DictEntry(placeholder="<currency_1>", value="ETH", origins=frozenset({"user"})),
    ]
    ctx = ToolContext(rpc=rpc, account=ACCOUNT, chain_id=31337, policy=_policy(), run_id="run-1")
    send_nodes = [Node(id="n1", type="tool", call="send(<crypto_address_1>, <amount_1>, <currency_1>)", parents=[])]
    rep_prev = run_dag(send_nodes, entries, ctx, preview=True)
    msgs_prev = build_messages(send_nodes, rep_prev, entries, {"Alice": ALICE})
    assert len(msgs_prev) == 1
    assert msgs_prev[0]["text"].startswith("Here's what would happen: I'd send 0.01 ETH to Alice")

    # Approve on mainnet USDT with an existing non-zero allowance -> n1.reset + n1 -> ONE message
    approve_entries = [
        DictEntry(placeholder="<currency_1>", value="USDT", origins=frozenset({"user"})),
        DictEntry(placeholder="<amount_1>", value="20", origins=frozenset({"user"})),
    ]
    approve_nodes = [Node(id="n1", type="tool", call="approve(<currency_1>, 'uniswap_v2_router', <amount_1>)", parents=[])]
    rep_app = run_dag(
        approve_nodes,
        approve_entries,
        ctx,
        approve=lambda *_: True,
        submit=lambda sid, sr: _record_submit(txs)("r_app", sid, sr),
    )
    assert "n1.reset" in rep_app.status
    msgs_app = build_messages(approve_nodes, rep_app, approve_entries, {})
    assert len(msgs_app) == 1
    assert msgs_app[0]["step"] == "n1"
    assert "approved" in msgs_app[0]["text"].lower()
    assert "resetting the old allowance to zero first" in msgs_app[0]["text"]


def test_denied_signing_step_message():
    rpc = _make_rpc({})
    entries = [
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins=frozenset({"address_book"})),
        DictEntry(placeholder="<amount_1>", value="0.01", origins=frozenset({"user"})),
        DictEntry(placeholder="<currency_1>", value="ETH", origins=frozenset({"user"})),
    ]
    nodes = [Node(id="n1", type="tool", call="send(<crypto_address_1>, <amount_1>, <currency_1>)", parents=[])]
    ctx = ToolContext(rpc=rpc, account=ACCOUNT, chain_id=31337, policy=_policy(), run_id="run-1")
    rep = run_dag(nodes, entries, ctx, approve=lambda *_: False, submit=lambda *_: {"status": "rejected"})
    msgs = build_messages(nodes, rep, entries, {"Alice": ALICE})
    assert len(msgs) == 1
    assert msgs[0]["kind"] == "action"
    assert msgs[0]["text"] == "I didn't send it because you said no."


def test_done_detail_has_messages_and_privacy_in_logs_and_run_record(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    rpc = _make_rpc({})
    bridge = _FakeBridge([BridgePrompt(id="p1", text="What is Alice's address?", account=ACCOUNT, chain_id=31337)])
    turns = iter([
        'action: lookup\ncalls:\n  - "check_registry(<name_1>)"',
        'action: dag\nthought: "Return Alice address."\nnodes:\n  - {id: n1, type: tool, call: "check_registry(<name_1>)", parents: []}',
    ])
    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=plan,
        llm=lambda _m: next(turns),
        rpc=rpc,
        address_book={"Alice": ALICE},
        policy=_policy(),
        run_record_dir=str(tmp_path),
    )
    with caplog.at_level(logging.INFO, logger="access_layer"):
        session.run_once()

    done_events = [d for _rid, phase, d in bridge.statuses if phase == "done"]
    assert len(done_events) == 1
    messages = done_events[0].get("messages")
    assert isinstance(messages, list) and len(messages) == 1
    msg_text = messages[0]["text"]
    assert ALICE in msg_text

    # Run record file and captured logs must NOT contain message text or full contact address
    record_files = list(tmp_path.glob("*.json"))
    assert len(record_files) == 1
    rec_raw = record_files[0].read_text(encoding="utf-8")
    assert msg_text not in rec_raw
    assert ALICE.lower() not in rec_raw.lower()
    assert msg_text not in caplog.text
    assert ALICE.lower() not in caplog.text


def test_mixed_contact_question_and_send():
    # 1. Planner accepts [check_registry(<name_1>) leaf, send(<crypto_address_1>, <amount_1>, <currency_1>)]
    entries = [
        DictEntry(placeholder="<name_1>", value="Alice", origins=frozenset({"user"})),
        DictEntry(placeholder="<amount_1>", value="1", origins=frozenset({"user"})),
        DictEntry(placeholder="<currency_1>", value="ETH", origins=frozenset({"user"})),
    ]
    mixed_turns = iter([
        'action: lookup\ncalls:\n  - "check_registry(<name_1>)"',
        (
            'action: dag\nthought: "Show Alice address and send 1 ETH."\nnodes:\n'
            '  - {id: n1, type: tool, call: "check_registry(<name_1>)", parents: []}\n'
            '  - {id: n2, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}'
        ),
    ])
    tagged_mixed = TaggedRequest(
        text="<user>is <name_1> in my address book, tell me the address, then send her <amount_1> <currency_1></user>",
        entries=entries,
    )
    res = plan(
        tagged_mixed,
        {"Alice": ALICE},
        lambda _msgs: next(mixed_turns),
        lambda _q, opts: opts[0],
    )
    assert [n.id for n in res.nodes] == ["n1", "n2"]

    # 2. Full AppSession run: 1 ETH is within 1.0 cap and over 0.05 auto_approve_limit -> Approve card
    txs: dict[str, dict[str, Any]] = {}
    rpc = _make_rpc(txs)
    policy = PolicyConfig(
        caps={"ETH": TokenCap(per_request="1.0", per_recipient="1.0")},
        auto_approve_limit={"ETH": "0.05"},
    )
    bridge = _FakeBridge(
        [BridgePrompt(id="p1", text="is Alice in my address book, tell me the address, then send her 1 ETH", account=ACCOUNT, chain_id=31337)],
        on_submit=_record_submit(txs),
    )
    session_turns = iter([
        'action: lookup\ncalls:\n  - "check_registry(<name_1>)"',
        (
            'action: dag\nthought: "Show Alice address and send 1 ETH."\nnodes:\n'
            '  - {id: n1, type: tool, call: "check_registry(<name_1>)", parents: []}\n'
            '  - {id: n2, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}'
        ),
    ])
    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=plan,
        llm=lambda _m: next(session_turns),
        rpc=rpc,
        address_book={"Alice": ALICE},
        policy=policy,
    )
    session.run_once()

    assert len(bridge.submitted) == 1
    done_events = [d for _rid, phase, d in bridge.statuses if phase == "done"]
    assert len(done_events) == 1
    send_rows = [r for r in done_events[0]["rows"] if r["id"] == "n2"]
    assert len(send_rows) == 1
    assert send_rows[0]["auto_approved"] is False
    assert send_rows[0]["approval"] == "approved by you"
    messages = done_events[0]["messages"]
    assert len(messages) == 2
    assert messages[0]["kind"] == "answer"
    assert messages[0]["text"] == f"Alice is in your address book ({ALICE})."
    assert messages[1]["kind"] == "action"
    assert messages[1]["text"].startswith("Done! I sent 1 ETH to Alice (0x7099…79C8).")
    assert "Transaction 0xab" in messages[1]["text"]

    # 3. Same request with unknown name ("Dave") -> unknown_contact, nothing sent
    bridge_unknown = _FakeBridge(
        [BridgePrompt(id="p2", text="is Dave in my address book, tell me the address, then send him 1 ETH", account=ACCOUNT, chain_id=31337)],
        on_submit=_record_submit(txs),
    )
    unknown_turns = iter([
        'action: error\nerror: unknown_contact\nmissing: "Dave"',
    ])
    session_unknown = AppSession(
        bridge=bridge_unknown,
        tagger=tag_request,
        planner=plan,
        llm=lambda _m: next(unknown_turns),
        rpc=rpc,
        address_book={"Alice": ALICE},
        policy=policy,
    )
    session_unknown.run_once()

    assert bridge_unknown.submitted == []
    err_events = [d for _rid, phase, d in bridge_unknown.statuses if phase == "error"]
    assert len(err_events) == 1
    assert err_events[0].get("code") == "unknown_contact"


def test_prompt_files_contain_contact_and_explain_examples():
    one_model = (REPO_ROOT / "prompts" / "one_model.txt").read_text(encoding="utf-8")
    assert "check_registry(<name_1>)" in one_model
    assert "Explain" in one_model or "explain" in one_model.lower()
    assert "websearch" in one_model
    assert "What is <name_1>" in one_model or "in my address book" in one_model
    assert "Mixed request example" in one_model
    assert "send(<crypto_address_1>, <amount_1>, <currency_1>)" in one_model

    one_head = (REPO_ROOT / "prompts" / "parts" / "one_head.txt").read_text(encoding="utf-8")
    assert "Mixed request example" in one_head

    one_dag_rules = (REPO_ROOT / "prompts" / "parts" / "one_dag_rules.txt").read_text(encoding="utf-8")
    assert "check_registry" in one_dag_rules
    assert "The DAG never contains check_registry" not in one_model


def test_prompt_does_not_call_address_book_questions_unsupported():
    """The cloud model answered 'unsupported_action' for 'is alice in my address book' (29 Nov hand test):
    the lookup rule and tool label must say address-book questions are supported."""
    from pathlib import Path

    text = ((Path(__file__).resolve().parents[2] / "source") / "prompts" / "one_model.txt").read_text(encoding="utf-8")
    assert "[lookup-only]" not in text
    # 4 Dec: no lookup turn; address-book questions are a check_registry(<name_i>) leaf.
    assert "to answer address-book questions" in text
    assert "questions about the user's own address book" in text and "never unsupported_action" in text


def test_live_findings_29nov_prompt_and_retry_hints():
    """Live run with Gemma E4B, 29 Nov: 'who is donald trump' came back unknown_contact, and a mixed
    contact-question + send skipped the lookup and got a misleading retry hint."""
    from pathlib import Path

    text = ((Path(__file__).resolve().parents[2] / "source") / "prompts" / "one_model.txt").read_text(encoding="utf-8")
    assert "only the TOPIC of a question" in text and "never unknown_contact" in text
    src = ((Path(__file__).resolve().parents[2] / "source") / "src" / "access_layer" / "front" / "planner.py").read_text(encoding="utf-8")
    assert "first: reply with action: lookup" in src
    assert "exists only after a lookup" in src


def test_fl052_mixed_known_and_unknown_contact_question_answers_both_privately(caplog: pytest.LogCaptureFixture):
    """FL-052: 'Is Bob in my contacts? And is Nikhil?' answers both in order without leaking Nikhil's address."""
    nikhil = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"
    txs: dict[str, dict[str, Any]] = {}
    rpc = _make_rpc(txs)
    policy = PolicyConfig(
        caps={"ETH": TokenCap(per_request="1.0", per_recipient="1.0")},
        auto_approve_limit={"ETH": "0.05"},
    )

    # 1. Unknown first ("Bob"), known second ("Nikhil")
    bridge1 = _FakeBridge(
        [BridgePrompt(id="p-bob-nikhil", text="Is Bob in my contacts? And is Nikhil?", account=ACCOUNT, chain_id=31337)]
    )
    turns1 = iter(['action: error\nerror: unknown_contact\nmissing: "Bob"'])
    sess1 = AppSession(
        bridge=bridge1,
        tagger=tag_request,
        planner=plan,
        llm=lambda _m: next(turns1),
        rpc=rpc,
        address_book={"Nikhil": nikhil},
        policy=policy,
    )
    with caplog.at_level(logging.DEBUG):
        sess1.run_once()

    err1 = next(d for _rid, ph, d in bridge1.statuses if ph == "error")
    assert err1["code"] == "unknown_contact"
    msgs1 = err1.get("messages") or []
    assert [m["text"] for m in msgs1] == [
        'No contact named "Bob" in your address book.',
        f"Nikhil is in your address book ({nikhil}).",
    ]
    assert all(m["kind"] == "answer" and m["untrusted"] is False for m in msgs1)
    assert len(bridge1.run_records) == 1
    assert nikhil.lower() not in str(bridge1.run_records[0][1]).lower()
    assert nikhil.lower() not in caplog.text.lower()

    # 2. Known first ("Nikhil"), unknown second ("Bob") -> preserves prompt order
    bridge2 = _FakeBridge(
        [BridgePrompt(id="p-nikhil-bob", text="Is Nikhil in my contacts? And is Bob?", account=ACCOUNT, chain_id=31337)]
    )
    turns2 = iter([
        'action: lookup\ncalls:\n  - "check_registry(<name_1>)"',
        'action: error\nerror: unknown_contact\nmissing: "Bob"',
    ])
    sess2 = AppSession(
        bridge=bridge2,
        tagger=tag_request,
        planner=plan,
        llm=lambda _m: next(turns2),
        rpc=rpc,
        address_book={"Nikhil": nikhil},
        policy=policy,
    )
    sess2.run_once()
    err2 = next(d for _rid, ph, d in bridge2.statuses if ph == "error")
    assert [m["text"] for m in (err2.get("messages") or [])] == [
        f"Nikhil is in your address book ({nikhil}).",
        'No contact named "Bob" in your address book.',
    ]

    # 3. Action request with unknown + known contact ("Send 1 ETH to Bob and Nikhil") -> no contact-answer messages
    bridge3 = _FakeBridge(
        [BridgePrompt(id="p-send-mixed", text="Send 1 ETH to Bob and Nikhil", account=ACCOUNT, chain_id=31337)]
    )
    turns3 = iter(['action: error\nerror: unknown_contact\nmissing: "Bob"'])
    sess3 = AppSession(
        bridge=bridge3,
        tagger=tag_request,
        planner=plan,
        llm=lambda _m: next(turns3),
        rpc=rpc,
        address_book={"Nikhil": nikhil},
        policy=policy,
    )
    sess3.run_once()
    assert bridge3.submitted == []
    err3 = next(d for _rid, ph, d in bridge3.statuses if ph == "error")
    assert err3["code"] == "unknown_contact"
    assert "messages" not in err3

    # 4. Page source renders unknown_contact neutrally without a red X stage
    timeline_src = (REPO_ROOT / "web" / "src" / "components" / "RunTimeline.tsx").read_text(encoding="utf-8")
    app_src = (REPO_ROOT / "web" / "src" / "App.tsx").read_text(encoding="utf-8")
    assert "neutralError" in timeline_src
    assert 'neutralError={state.run.error?.code === "unknown_contact"}' in app_src
