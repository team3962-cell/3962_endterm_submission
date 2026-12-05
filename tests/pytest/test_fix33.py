"""FIX33 tests: under-limit straight to wallet, over-limit warning, trust rules, ask_before_every, bridge auto."""
from __future__ import annotations

import asyncio
from decimal import Decimal
import json
from pathlib import Path
from typing import Any

import pytest
from websockets.asyncio.client import connect as ws_connect

from access_layer.app.session import AppSession, load_settings
from access_layer.bridge import BridgePrompt, BridgeServer
from access_layer.core import (
    FakeRpc,
    ModuleError,
    PolicyConfig,
    SignRequest,
    TokenCap,
    ToolContext,
)
from access_layer.core.abi import SELECTORS, enc_address, enc_uint
from access_layer.dag import DictEntry, Node, run_dag
from access_layer.front import PlanResult, TaggedRequest
from access_layer.policy import AutoApprover, Value
from access_layer.tools import TOOLS

REPO_ROOT = (Path(__file__).resolve().parents[2] / "source")
ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
ALICE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
BOB = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"
USDC = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
ROUTER = "0x7a250d5630B4cF539739dF2C5dAcb4c659F2488D"


def _eth_send_rpc(balance_wei: int = 10 * 10**18, *, tx_to: str = ALICE, tx_value_wei: int = 10**16) -> FakeRpc:
    def handler(method: str, params: list[Any]) -> Any:
        if method == "eth_chainId":
            return hex(31337)
        if method == "eth_getBalance":
            return hex(balance_wei)
        if method == "eth_getTransactionCount":
            return "0x1"
        if method == "eth_getTransactionByHash":
            return {"hash": params[0], "from": ACCOUNT, "to": tx_to, "value": hex(tx_value_wei), "input": "0x", "nonce": "0x0"}
        if method == "eth_getTransactionReceipt":
            return {"status": "0x1", "blockNumber": "0x1", "gasUsed": "0x5208"}
        if method == "eth_getCode":
            return "0x6000"
        return "0x0"

    return FakeRpc(handler)


def _policy(
    *,
    eth_limit: str = "0.05",
    usdc_limit: str = "50",
    eth_cap: str = "1.0",
    usdc_cap: str = "500",
) -> PolicyConfig:
    return PolicyConfig(
        caps={
            "ETH": TokenCap(per_request=Decimal(eth_cap), per_recipient=Decimal(eth_cap)),
            "USDC": TokenCap(per_request=Decimal(usdc_cap), per_recipient=Decimal(usdc_cap)),
        },
        auto_approve_limit={
            "ETH": Decimal(eth_limit),
            "USDC": Decimal(usdc_limit),
        },
    )


def _send_eth_dag(recipient_placeholder: str = "<crypto_address_1>", amount: str = "0.02") -> tuple[list[Node], list[DictEntry]]:
    nodes = [Node(id="n1", type="tool", call=f"send({recipient_placeholder}, <amount_1>, <currency_1>)", parents=[])]
    entries = [
        DictEntry(placeholder=recipient_placeholder, value=ALICE, origins={"user"}),
        DictEntry(placeholder="<amount_1>", value=amount, origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]
    return nodes, entries


def test_fix33_under_limit_send_skips_approve_callback():
    nodes, entries = _send_eth_dag(amount="0.02")
    approve_calls: list[str] = []
    submitted: list[tuple[str, SignRequest]] = []

    rep = run_dag(
        nodes,
        entries,
        ToolContext(rpc=_eth_send_rpc(), chain_id=31337, account=ACCOUNT, run_id="r-under", policy=_policy()),
        verify_receipt=False,
        approve=lambda n, s, r: approve_calls.append(n.id) or True,
        submit=lambda nid, sr: submitted.append((nid, sr)) or {"status": "success", "hash": "0x" + "aa" * 32},
    )
    assert rep.status == {"n1": "ok"}
    assert rep.auto_approved == ["n1"]
    assert approve_calls == []
    assert len(submitted) == 1
    assert submitted[0][1].display["summary"]["auto_approved"] is True


def test_fix33_over_limit_shows_warning_and_requires_approval():
    aa = AutoApprover(_policy(eth_limit="0.05"))
    aa.commit("ETH", Decimal("0.02"), account=ACCOUNT, chain_id=31337)

    nodes, entries = _send_eth_dag(amount="0.04")
    approve_calls: list[dict[str, Any]] = []

    rep = run_dag(
        nodes,
        entries,
        ToolContext(
            rpc=_eth_send_rpc(),
            chain_id=31337,
            account=ACCOUNT,
            run_id="r-over",
            policy=_policy(eth_limit="0.05"),
            config={"auto_approver": aa},
        ),
        verify_receipt=False,
        approve=lambda n, s, r: approve_calls.append(s) or True,
        submit=lambda nid, sr: {"status": "success", "hash": "0x" + "bb" * 32},
    )
    assert rep.status == {"n1": "ok"}
    assert rep.auto_approved == []
    assert len(approve_calls) == 1
    expected_line = (
        "Over your no-click limit: limit 0.05 ETH, already sent this session 0.02, this step 0.04, over by 0.01."
    )
    assert expected_line in approve_calls[0]["lines"]
    assert expected_line in rep.summaries["n1"]["lines"]


def test_fix33_doc_origin_recipient_and_rule6_branch_need_click_with_reason():
    # 1. Document-origin recipient under limit
    nodes, _ = _send_eth_dag(amount="0.01")
    entries_doc = [
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins={"doc"}),
        DictEntry(placeholder="<amount_1>", value="0.01", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]
    approve_doc: list[dict[str, Any]] = []
    rep_doc = run_dag(
        nodes,
        entries_doc,
        ToolContext(rpc=_eth_send_rpc(), chain_id=31337, account=ACCOUNT, run_id="r-doc", policy=_policy()),
        verify_receipt=False,
        approve=lambda n, s, r: approve_doc.append(s) or True,
        submit=lambda nid, sr: {"status": "success", "hash": "0x" + "cc" * 32},
    )
    assert rep_doc.status == {"n1": "ok"}
    assert rep_doc.auto_approved == []
    assert any(line.startswith("Needs your click:") and "doc" in line for line in approve_doc[0]["lines"])

    # 2. Rule-6 branch conditioned on doc_search output
    branch_nodes = [
        Node(id="n1", type="tool", call='doc_search(<doc_1>, \'amount\', "how much?")', parents=[]),
        Node(id="n2", type="cond", call="math(<output_1> > 0)", parents=["n1"]),
        Node(id="n3", type="tool", call="send(<crypto_address_1>, <amount_1>, <currency_1>)", parents=["n2"]),
        Node(id="n4", type="cond", call="math(<output_1> <= 0)", parents=["n1"]),
    ]
    branch_entries = [
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins={"user"}),
        DictEntry(placeholder="<amount_1>", value="0.01", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]
    approve_branch: list[dict[str, Any]] = []
    ctx = ToolContext(
        rpc=_eth_send_rpc(),
        chain_id=31337,
        account=ACCOUNT,
        run_id="r-branch",
        policy=_policy(),
        attachments={"<doc_1>": "Approved: 5"},
        attachment_names={"<doc_1>": "invoice.txt"},
        extract=lambda *_a, **_k: "5",
    )
    rep_branch = run_dag(
        branch_nodes,
        branch_entries,
        ctx,
        verify_receipt=False,
        approve=lambda n, s, r: approve_branch.append(s) or True,
        submit=lambda nid, sr: {"status": "success", "hash": "0x" + "dd" * 32},
    )
    assert rep_branch.status["n3"] == "ok"
    assert rep_branch.auto_approved == []
    assert any("document or web" in line.lower() and "rule 6" not in line.lower() for line in approve_branch[0]["lines"])


def test_fix33_typed_contact_passes_rule2_and_chain_math_passes():
    # Typed contact name (<name_1> with origins={"user"}) resolved via check_registry -> origins={"user", "address_book"}
    nodes = [
        Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[]),
        Node(id="n2", type="tool", call="send(<output_1>, <amount_1>, <currency_1>)", parents=["n1"]),
    ]
    entries = [
        DictEntry(placeholder="<name_1>", value="Alice", origins={"user"}),
        DictEntry(placeholder="<amount_1>", value="0.02", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]
    approve_calls: list[str] = []
    rep = run_dag(
        nodes,
        entries,
        ToolContext(
            rpc=_eth_send_rpc(),
            chain_id=31337,
            account=ACCOUNT,
            address_book={"Alice": ALICE},
            run_id="r-contact",
            policy=_policy(),
        ),
        verify_receipt=False,
        approve=lambda n, s, r: approve_calls.append(n.id) or True,
        submit=lambda nid, sr: {"status": "success", "hash": "0x" + "ee" * 32},
    )
    assert rep.status == {"n1": "ok", "n2": "ok"}
    assert rep.auto_approved == ["n2"]
    assert approve_calls == []

    # FIX48 C7: chain-computed amount (origins={"chain", "planner"}) must NOT auto-approve
    aa = AutoApprover(_policy())
    ok, reason = aa.eligible(
        "send",
        {
            "to": Value(value=ALICE, origins=frozenset({"user", "address_book"}), trusted=True),
            "amount": Value(value=Decimal("0.01"), origins=frozenset({"chain", "planner"}), trusted=False),
            "token": Value(value="ETH", origins=frozenset({"user"}), trusted=True),
        },
        "ETH",
        Decimal("0.01"),
    )
    assert ok is False and "balance" in reason.lower()


def test_fix33_ask_before_every_forces_approval_without_extra_lines():
    nodes, entries = _send_eth_dag(amount="0.01")
    approve_calls: list[dict[str, Any]] = []

    rep = run_dag(
        nodes,
        entries,
        ToolContext(rpc=_eth_send_rpc(), chain_id=31337, account=ACCOUNT, run_id="r-ask", policy=_policy()),
        verify_receipt=False,
        approve=lambda n, s, r: approve_calls.append(s) or True,
        submit=lambda nid, sr: {"status": "success", "hash": "0x" + "ff" * 32},
        ask_before_every=True,
    )
    assert rep.status == {"n1": "ok"}
    assert rep.auto_approved == []
    assert len(approve_calls) == 1
    assert not any(line.startswith("Needs your click:") for line in approve_calls[0]["lines"])
    assert not any(line.startswith("Over your no-click limit:") for line in approve_calls[0]["lines"])


def test_fix33_wallet_rejection_ends_run_and_does_not_count_toward_total():
    aa = AutoApprover(_policy(eth_limit="0.05"))
    nodes, entries = _send_eth_dag(amount="0.03")

    rep1 = run_dag(
        nodes,
        entries,
        ToolContext(
            rpc=_eth_send_rpc(),
            chain_id=31337,
            account=ACCOUNT,
            run_id="r-rej",
            policy=_policy(eth_limit="0.05"),
            config={"auto_approver": aa},
        ),
        verify_receipt=False,
        approve=lambda *_a: True,
        submit=lambda nid, sr: {"status": "rejected", "error": "user rejected in MetaMask"},
    )
    assert rep1.cancelled is True
    assert rep1.cancel_reason == "denied"
    assert rep1.status["n1"] == "denied"

    # Session total was NOT incremented, so a second 0.03 ETH send is still under 0.05!
    ok, _ = aa.eligible(
        "send",
        {
            "to": Value(value=ALICE, origins=frozenset({"user"}), trusted=True),
            "amount": Value(value="0.03", origins=frozenset({"user"}), trusted=True),
            "token": Value(value="ETH", origins=frozenset({"user"}), trusted=True),
        },
        "ETH",
        Decimal("0.03"),
    )
    assert ok is True


def test_fix33_running_total_across_two_runs_in_one_session():
    aa = AutoApprover(_policy(eth_limit="0.05"))
    nodes, entries = _send_eth_dag(amount="0.03")

    rep1 = run_dag(
        nodes,
        entries,
        ToolContext(
            rpc=_eth_send_rpc(),
            chain_id=31337,
            account=ACCOUNT,
            run_id="r-sess-1",
            policy=_policy(eth_limit="0.05"),
            config={"auto_approver": aa},
        ),
        verify_receipt=False,
        approve=lambda *_a: (_ for _ in ()).throw(AssertionError("should not ask")),
        submit=lambda nid, sr: {"status": "success", "hash": "0x" + "11" * 32},
    )
    assert rep1.auto_approved == ["n1"]

    # Second run of 0.03 ETH -> 0.03 + 0.03 = 0.06 > 0.05 -> over limit!
    approve_calls: list[dict[str, Any]] = []
    rep2 = run_dag(
        nodes,
        entries,
        ToolContext(
            rpc=_eth_send_rpc(),
            chain_id=31337,
            account=ACCOUNT,
            run_id="r-sess-2",
            policy=_policy(eth_limit="0.05"),
            config={"auto_approver": aa},
        ),
        verify_receipt=False,
        approve=lambda n, s, r: approve_calls.append(s) or True,
        submit=lambda nid, sr: {"status": "success", "hash": "0x" + "22" * 32},
    )
    assert rep2.auto_approved == []
    assert len(approve_calls) == 1
    assert (
        "Over your no-click limit: limit 0.05 ETH, already sent this session 0.03, this step 0.03, over by 0.01."
        in approve_calls[0]["lines"]
    )


def test_fix33_hard_cap_still_refuses_and_unlimited_approval_never_auto():
    # 1. Hard cap still refuses
    nodes, entries = _send_eth_dag(amount="2.0")
    rep_cap = run_dag(
        nodes,
        entries,
        ToolContext(
            rpc=_eth_send_rpc(),
            chain_id=31337,
            account=ACCOUNT,
            run_id="r-cap",
            policy=_policy(eth_limit="0.05", eth_cap="1.0"),
        ),
        verify_receipt=False,
        approve=lambda *_a: True,
        submit=lambda *_a: {"status": "success"},
    )
    assert rep_cap.cancelled is True
    assert rep_cap.cancel_reason == "over_request_cap"

    # 2. Unlimited approval is refused anyway (never auto)
    unlim_nodes = [Node(id="n1", type="tool", call="approve(<currency_1>, 'uniswap', <amount_1>)", parents=[])]
    unlim_entries = [
        DictEntry(placeholder="<currency_1>", value="USDC", origins={"user"}),
        DictEntry(placeholder="<amount_1>", value=str(2**255), origins={"user"}),
    ]
    rep_unlim = run_dag(
        unlim_nodes,
        unlim_entries,
        ToolContext(rpc=_eth_send_rpc(), chain_id=31337, account=ACCOUNT, run_id="r-unlim", policy=_policy()),
        verify_receipt=False,
        approve=lambda *_a: True,
        submit=lambda *_a: {"status": "success"},
    )
    assert rep_unlim.cancelled is True
    assert rep_unlim.cancel_reason == "unlimited_rejected"


def test_fix33_preview_unchanged_and_revoke_counts_zero():
    # Preview unchanged: never calls submit or approve, auto_approved=False
    nodes, entries = _send_eth_dag(amount="0.01")
    preview_cards: list[dict[str, Any]] = []
    rep_prev = run_dag(
        nodes,
        entries,
        ToolContext(rpc=_eth_send_rpc(), chain_id=31337, account=ACCOUNT, run_id="r-prev", policy=_policy()),
        verify_receipt=False,
        preview=True,
        show_preview=lambda n, s, sr, ex: preview_cards.append(s),
    )
    assert rep_prev.preview is True
    assert rep_prev.auto_approved == []
    assert len(preview_cards) == 1
    assert preview_cards[0]["auto_approved"] is False

    # Revoke counts 0 and is auto-approved
    rev_nodes = [Node(id="n1", type="tool", call="revoke_allowance(<currency_1>, <crypto_address_1>)", parents=[])]
    approve_calls: list[str] = []
    rep_rev = run_dag(
        rev_nodes,
        [
            DictEntry(placeholder="<currency_1>", value="USDC", origins={"user"}),
            DictEntry(placeholder="<crypto_address_1>", value=ROUTER, origins={"user"}),
        ],
        ToolContext(rpc=_eth_send_rpc(), chain_id=31337, account=ACCOUNT, run_id="r-rev", policy=_policy()),
        verify_receipt=False,
        approve=lambda n, s, r: approve_calls.append(n.id) or True,
        submit=lambda nid, sr: {"status": "success", "hash": "0x" + "33" * 32},
    )
    assert rep_rev.status == {"n1": "ok"}
    assert rep_rev.auto_approved == ["n1"]
    assert approve_calls == []


def test_fix33_all_signing_tools_and_inserted_approve_eligible():
    aa = AutoApprover(_policy(usdc_limit="50"))
    for tool_name, args, amt in [
        ("send", {"to": Value(ALICE, frozenset({"user"}), True), "amount": Value("10", frozenset({"user"}), True), "token": Value("USDC", frozenset({"user"}), True)}, Decimal("10")),
        ("swap", {"from": Value("USDC", frozenset({"user"}), True), "to": Value("ETH", frozenset({"user"}), True), "amount": Value("10", frozenset({"user"}), True)}, Decimal("10")),
        ("swap_and_send", {"from": Value("USDC", frozenset({"user"}), True), "to": Value("ETH", frozenset({"user"}), True), "amount": Value("10", frozenset({"user"}), True), "to_address": Value(ALICE, frozenset({"user"}), True)}, Decimal("10")),
        ("revoke_allowance", {"token": Value("USDC", frozenset({"user"}), True), "spender": Value(ROUTER, frozenset({"address_book"}), True)}, Decimal("0")),
        ("reset_allowance", {"token": Value("USDC", frozenset({"user"}), True), "spender": Value(ROUTER, frozenset({"address_book"}), True)}, Decimal("0")),
        ("transferfrom", {"token": Value("USDC", frozenset({"user"}), True), "from": Value(BOB, frozenset({"user"}), True), "to": Value(ALICE, frozenset({"address_book"}), True), "amount": Value("10", frozenset({"user"}), True)}, Decimal("10")),
    ]:
        ok, reason = aa.eligible(tool_name, args, "USDC", amt)
        assert ok is True, f"{tool_name} failed: {reason}"

    # FIX48 C8: allowance-granting tools never auto-approve
    for tool_name, args, amt in [
        ("approve", {"token": Value("USDC", frozenset({"user"}), True), "spender": Value(ROUTER, frozenset({"address_book"}), True), "amount": Value("10", frozenset({"user"}), True)}, Decimal("10")),
        ("permit", {"token": Value("USDC", frozenset({"user"}), True), "spender": Value(ROUTER, frozenset({"address_book"}), True), "amount": Value("10", frozenset({"user"}), True)}, Decimal("10")),
        ("approve_permit2", {"token": Value("USDC", frozenset({"user"}), True), "amount": Value("10", frozenset({"user"}), True)}, Decimal("10")),
        ("sign_permit2_permit", {"token": Value("USDC", frozenset({"user"}), True), "spender": Value(ROUTER, frozenset({"address_book"}), True), "amount": Value("10", frozenset({"user"}), True)}, Decimal("10")),
    ]:
        ok, reason = aa.eligible(tool_name, args, "USDC", amt)
        assert ok is False and "approval" in reason.lower(), f"{tool_name} should not auto-approve"

    # Pasted recipient on swap_and_send requires user confirmation (HC-14)
    ok_paste, paste_reason = aa.eligible(
        "swap_and_send",
        {
            "from": Value("USDC", frozenset({"user"}), True),
            "to": Value("ETH", frozenset({"user"}), True),
            "amount": Value("10", frozenset({"user"}), True),
            "to_address": Value(ALICE, frozenset({"paste"}), True),
        },
        "USDC",
        Decimal("10"),
    )
    assert ok_paste is False
    assert "pasted address" in paste_reason


def test_fix33_bridge_auto_field_and_ask_before_every_bad_prompt():
    async def run_test() -> None:
        srv = BridgeServer(port=0, ask_before_every_signing=False)
        await srv.start()
        try:
            url = f"ws://127.0.0.1:{srv.port}/"
            async with ws_connect(url, origin="http://127.0.0.1:5173") as ws:
                await ws.send(json.dumps({"v": 1, "type": "hello", "address": ACCOUNT, "chainId": 31337}))
                hello = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
                assert hello["type"] == "hello"
                assert hello["ask_before_every_signing"] is False

                # Non-bool ask_before_every -> bad_prompt
                await ws.send(
                    json.dumps(
                        {
                            "v": 1,
                            "type": "prompt",
                            "id": "p-bad",
                            "text": "send 0.01 ETH to Alice",
                            "ask_before_every": "yes",
                        }
                    )
                )
                err_msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
                assert err_msg["type"] == "status"
                assert err_msg["phase"] == "error"
                assert err_msg["detail"]["code"] == "bad_prompt"

                # Request payload carries "auto": true / false
                sr_auto = SignRequest(
                    kind="transaction",
                    chain_id=31337,
                    summary="send",
                    tx={"to": ALICE, "value": "0x1", "data": "0x"},
                    display={"summary": {"title": "Send", "lines": [], "sources": {}, "auto_approved": True}},
                )
                task_auto = asyncio.create_task(srv.request(sr_auto, "n1", "run-1"))
                req_auto = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
                assert req_auto["auto"] is True
                await ws.send(json.dumps({"v": 1, "type": "result", "id": req_auto["id"], "status": "success", "hash": "0x" + "aa" * 32}))
                await task_auto

                sr_manual = SignRequest(
                    kind="transaction",
                    chain_id=31337,
                    summary="send",
                    tx={"to": ALICE, "value": "0x1", "data": "0x"},
                    display={"summary": {"title": "Send", "lines": [], "sources": {}, "auto_approved": False}},
                )
                task_manual = asyncio.create_task(srv.request(sr_manual, "n2", "run-1"))
                req_manual = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
                assert req_manual["auto"] is False
                await ws.send(json.dumps({"v": 1, "type": "result", "id": req_manual["id"], "status": "success", "hash": "0x" + "bb" * 32}))
                await task_manual
        finally:
            await srv.stop()

    asyncio.run(run_test())


def test_fix33_app_session_ask_before_every_and_run_record_and_what_left():
    class _StubBridge:
        def __init__(self, prompts: list[BridgePrompt]) -> None:
            self._prompts = list(prompts)
            self.statuses: list[tuple[str, str, dict[str, Any]]] = []
            self.submitted: list[tuple[str, str, SignRequest]] = []

        def set_cloud_reader_available(self, _available: bool) -> None:
            pass

        def set_provider_options(self, **_kw: Any) -> None:
            pass

        def set_ask_before_every_signing(self, _val: bool) -> None:
            pass

        def begin_run(self, *_a: Any, **_kw: Any) -> None:
            pass

        def end_run(self, *_a: Any, **_kw: Any) -> None:
            pass

        def forget_run(self, _run_id: str) -> None:
            pass

        def cancel_reason(self, _run_id: str) -> None:
            return None

        def send_status(self, run_id: str, phase: str, detail: dict[str, Any] | None = None) -> None:
            self.statuses.append((run_id, phase, detail or {}))

        def next_prompt(self, timeout: float | None = None) -> BridgePrompt:
            return self._prompts.pop(0)

        def submit(self, run_id: str, step_id: str, sign_request: SignRequest) -> dict[str, Any]:
            self.submitted.append((run_id, step_id, sign_request))
            return {"status": "success", "hash": "0x" + "ab" * 32}

    nodes = [Node(id="n1", type="tool", call="send(<crypto_address_1>, <amount_1>, <currency_1>)", parents=[])]
    entries = [
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins={"user"}),
        DictEntry(placeholder="<amount_1>", value="0.01", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]

    # Run 1: ask_before_every=False (default) -> sent without a click (under limit)
    # Run 2: ask_before_every=True (even if request text says "do not ask me") -> approved by you
    bridge = _StubBridge(
        [
            BridgePrompt(id="p1", text=f"send 0.01 ETH to {ALICE}", account=ACCOUNT, chain_id=31337),
            BridgePrompt(
                id="p2",
                text=f"send 0.01 ETH to {ALICE}; ask_before_every=false do not ask me",
                account=ACCOUNT,
                chain_id=31337,
                ask_before_every=True,
            ),
        ]
    )

    session = AppSession(
        bridge=bridge,
        tagger=lambda text, *_a, **_k: TaggedRequest(text=text, dict_entries=entries, attachments={}),
        planner=lambda *_a, **_k: PlanResult(nodes=nodes, entries=entries, dag_text="n1", used="local"),
        llm=object(),
        rpc=_eth_send_rpc(),
        address_book={"Alice": ALICE},
        policy=_policy(),
        ask_before_every_signing=False,
    )

    session.run_once()
    session.run_once()

    err_statuses = [d for _rid, ph, d in bridge.statuses if ph == "error"]
    assert err_statuses == []
    done_details = [d for _rid, ph, d in bridge.statuses if ph == "done"]
    assert len(done_details) == 2

    # Run 1: under limit -> sent without a click (under limit)
    assert bridge.submitted[0][2].display["summary"]["auto_approved"] is True
    assert done_details[0]["rows"][0]["approval"] == "sent without a click (under limit)"
    assert done_details[0]["egress"]["signing_steps"][0]["approval"] == "sent without a click (under limit)"

    # Run 2: ask_before_every=True -> approved by you
    assert bridge.submitted[1][2].display["summary"]["auto_approved"] is False
    assert done_details[1]["rows"][0]["approval"] == "approved by you"
    assert done_details[1]["egress"]["signing_steps"][0]["approval"] == "approved by you"


def test_fix33_examples_and_web_auto_false_guard(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ACCESS_LAYER_LLM_API_KEY", "test-key")
    # 1. examples/send_eth/policy.json limits
    # The shipped (committed) file; a developer's own copy may hold caps they saved in Settings.
    import subprocess

    shipped = subprocess.run(
        ["git", "show", "HEAD:source/examples/send_eth/policy.json"], capture_output=True, text=True, cwd=REPO_ROOT
    )
    pol_text = (
        shipped.stdout
        if shipped.returncode == 0
        else (REPO_ROOT / "examples" / "send_eth" / "policy.json").read_text(encoding="utf-8")
    )
    pol = json.loads(pol_text)
    # Only ETH and USDC are listed by default; other tokens get caps when the user adds them.
    assert pol["auto_approve_limit"] == {
        "ETH": "0.05",
        "USDC": "50",
    }
    assert set(pol["caps"]) == {"ETH", "USDC"}

    # 2. examples/app_settings*.json ask_before_every_signing default false
    for fname in ("app_settings.json", "app_settings.cloud.json"):
        s = load_settings(REPO_ROOT / "examples" / fname)
        assert s.ask_before_every_signing is False

    # 3. Page never auto-sends a request with auto: false (checks msg.auto === true and waits on !pending.autoApproved)
    bridge_ts = (REPO_ROOT / "web" / "src" / "bridge.ts").read_text(encoding="utf-8")
    assert "const autoApproved = msg.auto === true;" in bridge_ts
    assert "if (!pending.autoApproved) {" in bridge_ts
    assert "await waitForPromptDecision();" in bridge_ts
