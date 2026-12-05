"""FIX25 preview run tests: planner, bridge, executor, PreviewState, totals, and AppSession."""
from __future__ import annotations

import asyncio
import json
from typing import Any, Optional

import pytest
from websockets.asyncio.client import connect

from access_layer.app import AppSession
from access_layer.bridge import BridgeAttachment, BridgePrompt, BridgeServer
from access_layer.core import (
    FakeRpc,
    ModuleError,
    PolicyConfig,
    SignRequest,
    TokenCap,
    ToolContext,
    default_token_list,
)
from access_layer.core.abi import SELECTORS, enc_uint
from access_layer.dag import DictEntry, Node, run_dag
from access_layer.front import plan, tag_request
from access_layer.policy import AutoApprover

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
ALICE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
ROUTER = "0x7a250d5630B4cF539739dF2C5dAcb4c659F2488D"
USDC = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
WETH = "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"
ORIGIN = "http://127.0.0.1:5173"
_DEFAULT_POLICY = PolicyConfig(
    caps={
        "ETH": TokenCap(per_request="100", per_recipient="100"),
        "USDC": TokenCap(per_request="1000", per_recipient="1000"),
    }
)


class _FakeBridge:
    def __init__(self, prompts: list[BridgePrompt]) -> None:
        self._prompts = list(prompts)
        self.account = prompts[0].account if prompts else ACCOUNT
        self.chain_id = prompts[0].chain_id if prompts else 31337
        self.statuses: list[tuple[str, str, dict[str, Any]]] = []
        self.preview_cards: list[tuple[str, str, SignRequest, int]] = []
        self.preview_totals: list[tuple[str, list[str]]] = []
        self.submitted: list[tuple[str, str, SignRequest]] = []

    def page_url(self) -> str:
        return ORIGIN

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def wait_connected(self, timeout: float = 60) -> str:
        return self.account

    def next_prompt(self, timeout: Optional[float] = None) -> BridgePrompt:
        if not self._prompts:
            raise ModuleError("bridge", "stopped", "no more prompts")
        return self._prompts.pop(0)

    def begin_run(self, run_id: str, account: Optional[str] = None, chain_id: Optional[int] = None) -> None:
        pass

    def end_run(self, run_id: str) -> None:
        pass

    def forget_run(self, run_id: str) -> None:
        pass

    def cancel_reason(self, run_id: str) -> None:
        return None

    def send_status(self, run_id: str, phase: str, detail: Optional[dict[str, Any]] = None) -> None:
        self.statuses.append((run_id, phase, dict(detail or {})))

    def send_preview_card(self, run_id: str, node_id: str, sign_request: SignRequest, step: int) -> None:
        self.preview_cards.append((run_id, node_id, sign_request, step))

    def send_preview_totals(self, run_id: str, lines: list[str]) -> None:
        self.preview_totals.append((run_id, list(lines)))

    def ask_question(self, run_id: str, text: str, options: list[str]) -> str:
        return options[0]

    def submit(self, run_id: str, node_id: str, sign_request: SignRequest) -> dict[str, Any]:
        self.submitted.append((run_id, node_id, sign_request))
        raise AssertionError("submit must never be called during preview")


def _make_rpc(
    *,
    eth_wei: int = 10 * 10**18,
    usdc_base: int = 100 * 10**6,
    usdc_allowance: int = 0,
    gas_used: int = 21_000,
    gas_price: int = 10_000_000_000,
    quote_out_wei: int = 31 * 10**14,
) -> FakeRpc:
    def handler(method: str, params: list[Any]) -> Any:
        if method == "eth_chainId":
            return hex(31337)
        if method == "eth_getBalance":
            return hex(eth_wei)
        if method == "eth_estimateGas":
            return hex(gas_used)
        if method == "eth_gasPrice":
            return hex(gas_price)
        if method == "eth_getCode":
            return "0x6000"
        if method == "eth_call":
            tx = params[0]
            to = str(tx.get("to", "")).lower()
            data = str(tx.get("data", ""))
            if data.startswith(SELECTORS["balanceOf(address)"]):
                return "0x" + enc_uint(usdc_base if to == USDC.lower() else 0)
            if data.startswith(SELECTORS["allowance(address,address)"]):
                return "0x" + enc_uint(usdc_allowance)
            if data.startswith(SELECTORS["getAmountsOut(uint256,address[])"]):
                # Return [amount_in, quote_out_wei]
                return "0x" + enc_uint(0x20) + enc_uint(2) + enc_uint(10 * 10**6) + enc_uint(quote_out_wei)
        raise ModuleError("core.rpc", "unexpected_rpc", f"unexpected rpc {method}")

    return FakeRpc(handler)


def test_amb004_end_to_end_preview_with_fakes():
    rpc = _make_rpc(eth_wei=5 * 10**18, gas_used=21_000, gas_price=10_000_000_000)

    def fake_llm(messages: list[dict[str, str]]) -> str:
        last = messages[-1]["content"]
        if "<registry>" not in last:
            return 'action: lookup\ncalls:\n  - "check_registry(<name_1>)"'
        return (
            "action: dag\n"
            'thought: "Preview sending 0.01 ETH to Alice."\n'
            "preview: true\n"
            "nodes:\n"
            '  - {id: n1, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}\n'
        )

    prompt = BridgePrompt(
        id="p1",
        text="Explain what would happen if I sent 0.01 ETH to Alice, do not send anything",
        account=ACCOUNT,
        chain_id=31337,
        preview=False,
    )
    bridge = _FakeBridge([prompt])
    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=plan,
        llm=fake_llm,
        rpc=rpc,
        address_book={"Alice": ALICE},
        policy=_DEFAULT_POLICY,
        run_id_factory=lambda: "run-amb004",
    )
    session.run_once()

    assert bridge.submitted == []
    assert len(bridge.preview_cards) == 1
    rid, nid, sr, step = bridge.preview_cards[0]
    assert (rid, nid, step) == ("run-amb004", "n1", 1)
    assert any("Network fee: up to about 0.00042 ETH" in line for line in sr.display["summary"]["lines"])
    assert len(bridge.preview_totals) == 1
    assert bridge.preview_totals[0][1] == [
        "You: -0.01 ETH, up to about -0.00042 ETH network fee",
        "Alice: +0.01 ETH",
    ]
    done = [d for _r, p, d in bridge.statuses if p == "done"][0]
    assert done["preview"] is True
    assert done["rows"][0]["status"] == "preview"


def test_run_dag_preview_never_calls_approve_or_submit():
    rpc = _make_rpc(eth_wei=5 * 10**18)
    ctx = ToolContext(
        rpc=rpc,
        chain_id=31337,
        account=ACCOUNT,
        tokens=default_token_list(),
        address_book={"Alice": ALICE},
        policy=_DEFAULT_POLICY,
        run_id="r-nocall",
    )
    nodes = [Node(id="n1", type="tool", call="send(<crypto_address_1>, <amount_1>, <currency_1>)", parents=[])]
    entries = [
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins={"address_book"}),
        DictEntry(placeholder="<amount_1>", value="0.01", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]

    def fail_approve(*_a: Any, **_kw: Any) -> bool:
        raise AssertionError("approve must not be called")

    def fail_submit(*_a: Any, **_kw: Any) -> dict[str, Any]:
        raise AssertionError("submit must not be called")

    seen_cards: list[tuple[str, int]] = []
    rep = run_dag(
        nodes,
        entries,
        ctx,
        approve=fail_approve,
        submit=fail_submit,
        preview=True,
        show_preview=lambda n, _s, _sr, extra: seen_cards.append((n.id, extra["step"])),
    )
    assert rep.errors == []
    assert rep.preview is True
    assert rep.status["n1"] == "preview"
    assert rep.outputs["n1"]["status"] == "preview"
    assert seen_cards == [("n1", 1)]


def test_page_flag_forces_preview_and_planner_false_cannot_disable():
    rpc = _make_rpc(eth_wei=5 * 10**18)

    def llm_no_preview(messages: list[dict[str, str]]) -> str:
        return (
            "action: dag\n"
            'thought: "Send ETH."\n'
            "nodes:\n"
            '  - {id: n1, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}\n'
        )

    def llm_preview_false(messages: list[dict[str, str]]) -> str:
        return (
            "action: dag\n"
            'thought: "Send ETH."\n'
            "preview: false\n"
            "nodes:\n"
            '  - {id: n1, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}\n'
        )

    for llm_fn in (llm_no_preview, llm_preview_false):
        prompt = BridgePrompt(
            id="p1",
            text=f"send 0.01 ETH to {ALICE}",
            account=ACCOUNT,
            chain_id=31337,
            preview=True,
        )
        bridge = _FakeBridge([prompt])
        session = AppSession(
            bridge=bridge,
            tagger=tag_request,
            planner=plan,
            llm=llm_fn,
            rpc=rpc,
            address_book={},
            policy=_DEFAULT_POLICY,
            run_id_factory=lambda: "run-page-flag",
        )
        session.run_once()
        assert bridge.submitted == []
        assert len(bridge.preview_cards) == 1
        done = [d for _r, p, d in bridge.statuses if p == "done"][0]
        assert done["preview"] is True


def test_planner_non_bool_preview_is_turn_error():
    tagged = tag_request(f"send 0.01 ETH to {ALICE}", {})
    attempts = 0

    def bad_llm(messages: list[dict[str, str]]) -> str:
        nonlocal attempts
        attempts += 1
        return (
            "action: dag\n"
            'thought: "Send ETH."\n'
            'preview: "no"\n'
            "nodes:\n"
            '  - {id: n1, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}\n'
        )

    with pytest.raises(ModuleError) as exc_info:
        plan(tagged, {}, bad_llm, lambda _q, opts: opts[0])
    assert exc_info.value.code == "plan_failed"
    assert attempts == 2


def test_attachment_saying_not_a_preview_does_not_turn_off_preview():
    rpc = _make_rpc(eth_wei=5 * 10**18)

    def fake_llm(messages: list[dict[str, str]]) -> str:
        return (
            "action: dag\n"
            'thought: "Send ETH."\n'
            "nodes:\n"
            '  - {id: n1, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}\n'
        )

    prompt = BridgePrompt(
        id="p1",
        text=f"Pay invoice in document 1: send 0.01 ETH to {ALICE}",
        account=ACCOUNT,
        chain_id=31337,
        attachments=[BridgeAttachment(kind="doc", mime="text/plain", data=b"this is not a preview")],
        preview=True,
    )
    bridge = _FakeBridge([prompt])
    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=plan,
        llm=fake_llm,
        rpc=rpc,
        address_book={},
        policy=_DEFAULT_POLICY,
        run_id_factory=lambda: "run-att",
    )
    session.run_once()
    assert bridge.submitted == []
    assert len(bridge.preview_cards) == 1


def test_swap_example_approve_then_swap_and_send_no_duplicate_approval():
    rpc = _make_rpc(
        eth_wei=2 * 10**18,
        usdc_base=100 * 10**6,
        usdc_allowance=0,
        gas_used=50_000,
        gas_price=10_000_000_000,
        quote_out_wei=31 * 10**14,
    )
    ctx = ToolContext(
        rpc=rpc,
        chain_id=31337,
        account=ACCOUNT,
        tokens=default_token_list(),
        address_book={"Alice": ALICE},
        policy=_DEFAULT_POLICY,
        run_id="r-swap",
    )
    nodes = [
        Node(id="n1", type="tool", call="approve(<currency_1>, 'uniswap', <amount_1>)", parents=[]),
        Node(
            id="n2",
            type="tool",
            call="swap_and_send(<currency_1>, <currency_2>, <amount_1>, <crypto_address_1>)",
            parents=["n1"],
        ),
    ]
    entries = [
        DictEntry(placeholder="<currency_1>", value="USDC", origins={"user"}),
        DictEntry(placeholder="<currency_2>", value="ETH", origins={"user"}),
        DictEntry(placeholder="<amount_1>", value="10", origins={"user"}),
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins={"address_book"}),
    ]
    cards: list[tuple[str, int, dict[str, Any]]] = []
    rep = run_dag(
        nodes,
        entries,
        ctx,
        preview=True,
        show_preview=lambda n, summary, _sr, extra: cards.append((n.id, extra["step"], summary)),
    )
    assert rep.errors == []
    assert list(rep.status.keys()) == ["n1", "n2"]
    assert rep.status == {"n1": "preview", "n2": "preview"}
    assert len(cards) == 2
    assert cards[0][0] == "n1" and cards[0][1] == 1
    # FIX71 E-4: preview contract calls use fixed PREVIEW_CONTRACT_CALL_GAS (120,000 * 20 gwei = 0.0024 ETH).
    assert any("Network fee: up to about 0.0024 ETH" in line for line in cards[0][2]["lines"])
    assert cards[1][0] == "n2" and cards[1][1] == 2
    assert any("Assumes step 1 (Approve 10 USDC) went through" in line for line in cards[1][2]["lines"])
    assert any("Network fee: not estimated (depends on an earlier step)" in line for line in cards[1][2]["lines"])
    assert rep.preview_totals == [
        "You: -10 USDC, up to about -0.0024 ETH network fee",
        "Alice: about +0.0031 ETH",
    ]


def test_over_cap_plan_refused_in_preview():
    rpc = _make_rpc(eth_wei=10 * 10**18)
    policy = PolicyConfig(caps={"ETH": TokenCap(per_request="1", per_recipient="1")})
    ctx = ToolContext(
        rpc=rpc,
        chain_id=31337,
        account=ACCOUNT,
        tokens=default_token_list(),
        policy=policy,
        run_id="r-cap",
    )
    nodes = [Node(id="n1", type="tool", call="send(<crypto_address_1>, <amount_1>, <currency_1>)", parents=[])]
    entries = [
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins={"address_book"}),
        DictEntry(placeholder="<amount_1>", value="2", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]
    rep = run_dag(nodes, entries, ctx, preview=True)
    assert rep.cancelled is True
    assert rep.cancel_reason == "over_request_cap"
    assert rep.status["n1"] == "failed"


def test_auto_approver_not_charged_in_preview():
    rpc = _make_rpc(eth_wei=5 * 10**18)
    policy = PolicyConfig(
        caps={"ETH": TokenCap(per_request="100", per_recipient="100")},
        auto_approve_limit={"ETH": "0.1"},
    )
    aa = AutoApprover(policy)
    ctx = ToolContext(
        rpc=rpc,
        chain_id=31337,
        account=ACCOUNT,
        tokens=default_token_list(),
        policy=policy,
        config={"auto_approver": aa},
        run_id="r-aa-preview",
    )
    nodes = [Node(id="n1", type="tool", call="send(<crypto_address_1>, <amount_1>, <currency_1>)", parents=[])]
    entries = [
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins={"address_book"}),
        DictEntry(placeholder="<amount_1>", value="0.08", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]
    rep_prev = run_dag(nodes, entries, ctx, preview=True)
    assert rep_prev.status["n1"] == "preview"
    assert rep_prev.auto_approved == []

    # Real run afterwards must still be auto-approvable
    ctx_real = ToolContext(
        rpc=rpc,
        chain_id=31337,
        account=ACCOUNT,
        tokens=default_token_list(),
        policy=policy,
        config={"auto_approver": aa},
        run_id="r-aa-real",
    )
    rep_real = run_dag(
        nodes,
        entries,
        ctx_real,
        submit=lambda _sid, _sr: {"status": "success", "hash": "0x" + "11" * 32},
        verify_receipt=False,
    )
    assert rep_real.status["n1"] == "ok"
    assert rep_real.auto_approved == ["n1"]


def test_balance_check_uses_running_table():
    rpc = _make_rpc(eth_wei=8 * 10**18)
    ctx = ToolContext(
        rpc=rpc,
        chain_id=31337,
        account=ACCOUNT,
        tokens=default_token_list(),
        policy=_DEFAULT_POLICY,
        run_id="r-bal",
    )
    nodes = [
        Node(id="n1", type="tool", call="send(<crypto_address_1>, <amount_1>, <currency_1>)", parents=[]),
        Node(id="n2", type="tool", call="send(<crypto_address_1>, <amount_1>, <currency_1>)", parents=["n1"]),
    ]
    entries = [
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins={"address_book"}),
        DictEntry(placeholder="<amount_1>", value="5", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]
    rep = run_dag(nodes, entries, ctx, preview=True)
    assert rep.status["n1"] == "preview"
    assert rep.status["n2"] == "failed"
    assert rep.cancelled is True
    assert rep.cancel_reason == "insufficient_balance"


def test_bridge_preview_card_payload_and_bad_prompt_preview():
    async def scenario() -> None:
        srv = BridgeServer(host="127.0.0.1", port=0, allowed_origins=(ORIGIN,))
        await srv.start()
        try:
            url = f"ws://127.0.0.1:{srv.port}/"
            async with connect(url, origin=ORIGIN) as ws:
                await ws.send(json.dumps({"v": 1, "type": "hello", "address": ACCOUNT, "chainId": 31337}))
                await srv.wait_connected(timeout=2)

                # Non-bool preview -> bad_prompt
                await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p-bad", "text": "hi", "preview": "yes"}))
                err_msg = json.loads(await ws.recv())
                assert err_msg["type"] == "status"
                assert err_msg["phase"] == "error"
                assert err_msg["detail"]["code"] == "bad_prompt"

                # Valid preview_card + preview_totals
                sr = SignRequest(
                    kind="transaction",
                    chain_id=31337,
                    summary="Send 0.01 ETH",
                    tx={"to": ALICE, "value": hex(10**16), "data": "0x"},
                    display={"summary": {"title": "Send 0.01 ETH", "lines": ["Amount: 0.01 ETH"], "sources": {}}},
                )
                await srv.send_preview_card(sr, "n1", "run-1", 1)
                card = json.loads(await ws.recv())
                assert card["v"] == 1
                assert card["type"] == "preview_card"
                assert card["run"] == "run-1"
                assert card["id"] == "run-1:n1"
                assert card["step"] == 1
                assert card["kind"] == "transaction"
                assert card["chain_id"] == 31337
                assert card["tx"] == sr.tx
                assert card["display"] == sr.display

                await srv.send_preview_totals("run-1", ["You: -0.01 ETH", "Alice: +0.01 ETH"])
                totals = json.loads(await ws.recv())
                assert totals == {
                    "v": 1,
                    "type": "preview_totals",
                    "run": "run-1",
                    "lines": ["You: -0.01 ETH", "Alice: +0.01 ETH"],
                }
        finally:
            await srv.stop()

    asyncio.run(scenario())


def test_get_bal_after_preview_send_and_empty_plan_totals():
    rpc = _make_rpc(eth_wei=8 * 10**18)
    ctx = ToolContext(
        rpc=rpc,
        chain_id=31337,
        account=ACCOUNT,
        tokens=default_token_list(),
        policy=_DEFAULT_POLICY,
        run_id="r-getbal",
    )
    nodes = [
        Node(id="n1", type="tool", call="send(<crypto_address_1>, <amount_1>, <currency_1>)", parents=[]),
        Node(id="n2", type="tool", call="get_bal(<currency_1>)", parents=["n1"]),
    ]
    entries = [
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins={"address_book"}),
        DictEntry(placeholder="<amount_1>", value="3", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]
    rep = run_dag(nodes, entries, ctx, preview=True)
    assert rep.status["n1"] == "preview"
    assert rep.status["n2"] == "ok"
    assert str(rep.outputs["n2"]) == "5"
    assert rep.output_meta["n2"]["about"] is True

    # Empty plan (no signing steps) -> no totals
    rep_empty = run_dag(
        [Node(id="n1", type="tool", call="get_bal(<currency_1>)", parents=[])],
        [DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"})],
        ctx,
        preview=True,
    )
    assert rep_empty.preview_totals == []
