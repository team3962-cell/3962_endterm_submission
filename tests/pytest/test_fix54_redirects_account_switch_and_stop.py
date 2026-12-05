"""FIX54 tests: C12 own-IP redirects, C15 queued prompt / auto-approve scoping, and Stop/Trash."""
from __future__ import annotations

import asyncio
import email.message
import io
import json
import urllib.error
import urllib.request
from decimal import Decimal
from typing import Any, Iterator

import pytest
import websockets

from access_layer.app.session import AppSession
from access_layer.bridge.server import BridgeServer
from access_layer.core import ModuleError, PolicyConfig, SignRequest, ToolContext
from access_layer.dag import DictEntry, Node, parse_dag, run_dag
from access_layer.net import transport as t
from access_layer.policy import AutoApprover

from fake_socks import FakeSocks, http_response

ACCT_A = "0x1111111111111111111111111111111111111111"
ACCT_B = "0x2222222222222222222222222222222222222222"
BOB = "0x3333333333333333333333333333333333333333"
ORIGIN = "http://127.0.0.1:5173"
CLOUDFLARE_403 = http_response(
    403,
    b"<html><title>Attention Required! | Cloudflare</title></html>",
    {"Server": "cloudflare"},
)


@pytest.fixture
def socks_srv() -> Iterator[FakeSocks]:
    srv = FakeSocks()
    yield srv
    srv.close()


@pytest.fixture
def tor(socks_srv: FakeSocks) -> Iterator[FakeSocks]:
    t.configure(t.parse_network_settings({"mode": "tor", "socks": socks_srv.url}))
    t.new_run_isolation()
    yield socks_srv
    t.configure(t.NetworkSettings(mode="direct"))


# ---------------------------------------------------------------------------
# C12: own-IP redirects and redirect route reporting
# ---------------------------------------------------------------------------


class _FakeHTTPResponse(io.BytesIO):
    def __init__(self, url: str, status: int, body: bytes, headers: dict[str, str] | None = None) -> None:
        super().__init__(body)
        self.url = url
        self.status = status
        self.code = status
        self.msg = "Found" if status in (301, 302, 303, 307, 308) else "OK"
        self.headers = email.message.Message()
        for k, v in (headers or {}).items():
            self.headers[k] = v

    def info(self) -> email.message.Message:
        return self.headers

    def geturl(self) -> str:
        return self.url

    def getcode(self) -> int:
        return self.status


class _FakeDirectHTTPHandler(urllib.request.HTTPHandler):
    """In-memory HTTP handler for testing direct opener redirects without network."""

    def __init__(self, routes: dict[str, tuple[int, bytes, dict[str, str]]], seen_urls: list[str]) -> None:
        super().__init__()
        self._routes = routes
        self._seen_urls = seen_urls

    def http_open(self, req: urllib.request.Request) -> Any:
        url = req.full_url
        self._seen_urls.append(url)
        status, body, headers = self._routes[url]
        return _FakeHTTPResponse(url, status, body, headers)


def test_c12_own_ip_redirect_to_different_host_refused_and_names_target(
    tor: FakeSocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    tor.responses = [CLOUDFLARE_403]
    direct_urls: list[str] = []
    fake_routes = {
        "http://a.example.test/start": (302, b"", {"Location": "http://b.example.test/secret"}),
        "http://b.example.test/secret": (200, b"leaked-from-b", {}),
    }
    real_build_opener = urllib.request.build_opener
    monkeypatch.setattr(
        t,
        "_direct_opener",
        lambda handlers: real_build_opener(*handlers, _FakeDirectHTTPHandler(fake_routes, direct_urls)),
    )

    asked: list[tuple[str, str]] = []
    notified: list[tuple[str, str]] = []
    with t.run_scope(
        lambda host, purpose: asked.append((host, purpose)) or True,
        lambda host, route: notified.append((host, route)),
    ):
        with pytest.raises(ModuleError) as exc:
            t.urlopen("http://a.example.test/start", timeout=5, purpose="RPC")

    assert exc.value.code == "tor_blocked"
    assert "b.example.test" in exc.value.message
    assert direct_urls == ["http://a.example.test/start"]
    assert ("a.example.test", "own_ip") in notified
    assert all(h != "b.example.test" for h, _ in notified)


def test_c12_tor_redirect_to_different_host_notifies_both_hosts(tor: FakeSocks) -> None:
    tor.responses = [
        http_response(302, b"", {"Location": "http://b.example.test/dest"}),
        http_response(200, b"hello-from-b"),
    ]
    notified: list[tuple[str, str]] = []
    with t.run_scope(None, lambda host, route: notified.append((host, route))):
        with t.urlopen("http://a.example.test/src", timeout=5, purpose="web page") as resp:
            assert resp.read() == b"hello-from-b"

    assert [c.host for c in tor.connects] == ["a.example.test", "b.example.test"]
    assert notified == [("a.example.test", "tor"), ("b.example.test", "tor")]


def test_c12_same_host_redirect_unchanged_tor_and_own_ip(
    tor: FakeSocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Tor path: same-host redirect works as before.
    tor.responses = [
        http_response(302, b"", {"Location": "http://a.example.test/step2"}),
        http_response(200, b"same-host-tor"),
    ]
    notified_tor: list[tuple[str, str]] = []
    with t.run_scope(None, lambda host, route: notified_tor.append((host, route))):
        with t.urlopen("http://a.example.test/step1", timeout=5, purpose="web page") as resp:
            assert resp.read() == b"same-host-tor"
    assert notified_tor == [("a.example.test", "tor")]

    # Own-IP path: same-host redirect after user allowed A works as before.
    t.new_run_isolation()
    tor.responses = [CLOUDFLARE_403]
    direct_urls: list[str] = []
    fake_routes = {
        "http://a.example.test/step1": (302, b"", {"Location": "http://a.example.test/step2"}),
        "http://a.example.test/step2": (200, b"same-host-direct", {}),
    }
    real_build_opener = urllib.request.build_opener
    monkeypatch.setattr(
        t,
        "_direct_opener",
        lambda handlers: real_build_opener(*handlers, _FakeDirectHTTPHandler(fake_routes, direct_urls)),
    )
    notified_direct: list[tuple[str, str]] = []
    with t.run_scope(
        lambda host, purpose: True,
        lambda host, route: notified_direct.append((host, route)),
    ):
        with t.urlopen("http://a.example.test/step1", timeout=5, purpose="RPC") as resp:
            assert resp.read() == b"same-host-direct"
    assert direct_urls == ["http://a.example.test/step1", "http://a.example.test/step2"]
    assert notified_direct == [("a.example.test", "own_ip")]


# ---------------------------------------------------------------------------
# C15: queued prompt cancelled on account/chain switch; auto-approve scoping
# ---------------------------------------------------------------------------


def test_c15_account_change_while_prompt_queued_cancels_and_never_plans() -> None:
    async def _run() -> None:
        srv = BridgeServer(port=0)
        await srv.start()
        try:
            url = f"ws://127.0.0.1:{srv.port}"
            async with websockets.connect(url, origin=ORIGIN) as ws:
                await ws.send(json.dumps({"v": 1, "type": "hello", "address": ACCT_A, "chainId": 1}))
                await srv.wait_connected(timeout=2)

                # Queue a prompt, do NOT call next_prompt() yet.
                await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p-queued-1", "text": "send 1 ETH to bob"}))
                await asyncio.sleep(0.05)

                # Switch wallet account while the prompt is still queued.
                await ws.send(json.dumps({"v": 1, "type": "hello", "address": ACCT_B, "chainId": 1}))

                # Page must receive the wallet_changed error status.
                raw = await asyncio.wait_for(ws.recv(), timeout=2)
                msg = json.loads(raw)
                assert msg["type"] == "status"
                assert msg["phase"] == "error"
                assert msg["detail"]["code"] == "wallet_changed"

                # Prompt must never be dequeued / planned.
                with pytest.raises(ModuleError) as exc:
                    await srv.next_prompt(timeout=0.1)
                assert exc.value.code == "timeout"
        finally:
            await srv.stop()

    asyncio.run(_run())


def _eth_policy(auto_limit: str = "5") -> PolicyConfig:
    return PolicyConfig(
        caps={"ETH": {"per_request": Decimal("10"), "per_recipient": Decimal("10")}},
        auto_approve_limit={"ETH": Decimal(auto_limit)},
    )


def test_c15_auto_approve_totals_scoped_by_account_and_chain_and_survive_reconnect() -> None:
    policy = _eth_policy("1")
    aa = AutoApprover(policy)
    nodes = parse_dag(
        'nodes:\n  - {id: n1, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}\n'
    )

    def _run(account: str, chain_id: int, amount: str) -> tuple[bool, bool]:
        entries = [
            DictEntry(placeholder="<crypto_address_1>", value=BOB, origins={"address_book"}),
            DictEntry(placeholder="<amount_1>", value=Decimal(amount), origins={"user"}),
            DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
        ]
        approved_by_click = {"called": False}

        def approve(_node: Node, _summary: dict[str, Any], _sr: SignRequest) -> bool:
            approved_by_click["called"] = True
            return True

        class _FakeRpc:
            def call(self, method: str, params: list[Any]) -> Any:
                if method == "eth_getBalance":
                    return hex(10 * 10**18)
                if method == "eth_estimateGas":
                    return hex(21000)
                if method == "eth_gasPrice":
                    return hex(10**9)
                return "0x1"

        ctx = ToolContext(
            run_id=f"r-{account[-4:]}-{chain_id}-{amount}",
            account=account,
            chain_id=chain_id,
            policy=policy,
            rpc=_FakeRpc(),
            config={"auto_approver": aa},
        )
        rep = run_dag(
            nodes,
            entries,
            ctx,
            approve=approve,
            submit=lambda _id, _sr: {"status": "success", "hash": "0x" + "11" * 32},
            verify_receipt=False,
        )
        assert not rep.cancelled, rep.errors
        return ("n1" in rep.auto_approved), approved_by_click["called"]

    # Spend 0.8 ETH on (ACCT_A, 31337) -> auto-approved.
    auto1, click1 = _run(ACCT_A, 31337, "0.8")
    assert auto1 is True and click1 is False

    # Another 0.5 ETH on (ACCT_A, 31337) -> exceeds 1.0 limit, requires click.
    auto2, click2 = _run(ACCT_A, 31337, "0.5")
    assert auto2 is False and click2 is True

    # New account (ACCT_B, 31337) -> totals must NOT carry over from ACCT_A.
    auto3, click3 = _run(ACCT_B, 31337, "0.5")
    assert auto3 is True and click3 is False

    # New chain (ACCT_A, 11155111) -> totals must NOT carry over from chain 31337.
    auto4, click4 = _run(ACCT_A, 11155111, "0.5")
    assert auto4 is True and click4 is False

    # Switching back to (ACCT_A, 31337) without PIN must NOT reset ACCT_A's budget!
    auto5, click5 = _run(ACCT_A, 31337, "0.5")
    assert auto5 is False and click5 is True


# ---------------------------------------------------------------------------
# Stop / Trash: really stops in the backend
# ---------------------------------------------------------------------------


def test_stop_while_queued_before_run_starts_cancels_prompt() -> None:
    async def _run() -> None:
        srv = BridgeServer(port=0)
        await srv.start()
        try:
            url = f"ws://127.0.0.1:{srv.port}"
            async with websockets.connect(url, origin=ORIGIN) as ws:
                await ws.send(json.dumps({"v": 1, "type": "hello", "address": ACCT_A, "chainId": 1}))
                await srv.wait_connected(timeout=2)

                await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p-stop-1", "text": "send 1 ETH to bob"}))
                await asyncio.sleep(0.05)

                # User clicks Stop / Trash before the backend has assigned a run_id.
                await ws.send(json.dumps({"v": 1, "type": "stop", "id": "p-stop-1"}))
                raw = await asyncio.wait_for(ws.recv(), timeout=2)
                msg = json.loads(raw)
                assert msg["type"] == "status"
                assert msg["phase"] == "error"
                assert msg["detail"]["code"] == "stopped"

                with pytest.raises(ModuleError) as exc:
                    await srv.next_prompt(timeout=0.1)
                assert exc.value.code == "timeout"
        finally:
            await srv.stop()

    asyncio.run(_run())


def test_stop_while_planner_in_flight_discards_plan_and_records_stopped(tmp_path: Any) -> None:
    from access_layer.bridge.server import BridgePrompt
    from access_layer.front.planner import PlanResult

    class _FakeBridge:
        def __init__(self) -> None:
            self.prompts = [
                BridgePrompt(id="p-plan", text="send 1 ETH to bob", account=ACCT_A, chain_id=1)
            ]
            self.statuses: list[tuple[str, str, dict[str, Any]]] = []
            self.submits: list[Any] = []
            self._cancel: dict[str, tuple[str, str]] = {}
            self.active_run_id: str | None = None

        def next_prompt(self, timeout: float | None = None) -> BridgePrompt:
            if not self.prompts:
                raise ModuleError("bridge", "stopped", "done")
            return self.prompts.pop(0)

        def begin_run(self, run_id: str, account: str | None = None, chain_id: int | None = None) -> None:
            self.active_run_id = run_id

        def end_run(self, run_id: str) -> None:
            self.active_run_id = None

        def forget_run(self, run_id: str) -> None:
            pass

        def cancel_reason(self, run_id: str) -> tuple[str, str] | None:
            return self._cancel.get(run_id)

        def send_status(self, run_id: str, phase: str, detail: dict[str, Any] | None = None) -> None:
            self.statuses.append((run_id, phase, dict(detail or {})))

        def submit(self, run_id: str, step_id: str, sr: SignRequest) -> dict[str, Any]:
            self.submits.append((run_id, step_id))
            return {"status": "success", "hash": "0x" + "aa" * 32}

        def ask_question(self, run_id: str, text: str, options: list[str]) -> str:
            return options[0]

    bridge = _FakeBridge()

    class _DummyRpc:
        def call(self, method: str, params: list[Any]) -> Any:
            return "0x1"

    planner_called = {"flag": False}

    def _planner(tagged: Any, *_args: Any, **_kwargs: Any) -> PlanResult:
        planner_called["flag"] = True
        assert bridge.active_run_id is not None
        # User clicks Stop while the planner model call is in flight.
        bridge._cancel[bridge.active_run_id] = ("stopped", "run stopped by user")
        nodes = parse_dag(
            'nodes:\n  - {id: n1, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}\n'
        )
        return PlanResult(
            nodes=nodes,
            entries=[
                DictEntry(placeholder="<crypto_address_1>", value=BOB, origins={"address_book"}),
                DictEntry(placeholder="<amount_1>", value=Decimal("1"), origins={"user"}),
                DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
            ],
            used="local",
            complexity=1,
        )

    from access_layer.front import tag_request

    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        rpc=_DummyRpc(),
        policy=_eth_policy("5"),
        address_book={"bob": BOB},
        llm=lambda msgs: "{}",
        planner=_planner,
        run_record_dir=str(tmp_path),
    )
    run_id = session.run_once()
    assert planner_called["flag"] is True, bridge.statuses
    assert bridge.submits == []
    assert any(
        phase == "error" and detail.get("code") == "stopped" for rid, phase, detail in bridge.statuses if rid == run_id
    ), bridge.statuses
    assert session.last_run_record is not None
    assert session.last_run_record["observed"]["outcome"] == "cancelled"
    assert session.last_run_record["observed"]["error"]["code"] == "stopped"
    assert "stopped" in session.last_run_record["observed"]["error"]["message"].lower()


def test_stop_during_signing_step_build_prevents_signing_and_auto_approve() -> None:
    policy = _eth_policy("5")
    nodes = parse_dag(
        'nodes:\n  - {id: n1, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}\n'
    )
    entries = [
        DictEntry(placeholder="<crypto_address_1>", value=BOB, origins={"address_book"}),
        DictEntry(placeholder="<amount_1>", value=Decimal("1"), origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]
    stopped = {"flag": False}
    submit_called = {"flag": False}
    approve_called = {"flag": False}

    class _StoppingRpc:
        def call(self, method: str, params: list[Any]) -> Any:
            # Stop arrives while the signing step is doing its pre-sign balance/gas RPC check!
            stopped["flag"] = True
            if method == "eth_getBalance":
                return hex(10 * 10**18)
            if method == "eth_estimateGas":
                return hex(21000)
            if method == "eth_gasPrice":
                return hex(10**9)
            return "0x1"

    def check_cancelled() -> None:
        if stopped["flag"]:
            raise ModuleError("app", "stopped", "run stopped by user")

    def approve(_n: Node, _s: dict[str, Any], _sr: SignRequest) -> bool:
        approve_called["flag"] = True
        return True

    def submit(_nid: str, _sr: SignRequest) -> dict[str, Any]:
        submit_called["flag"] = True
        return {"status": "success", "hash": "0x" + "bb" * 32}

    aa = AutoApprover(policy)
    rep = run_dag(
        nodes,
        entries,
        ToolContext(
            run_id="stop-before-sign",
            account=ACCT_A,
            chain_id=1,
            policy=policy,
            rpc=_StoppingRpc(),
            config={"auto_approver": aa},
        ),
        approve=approve,
        submit=submit,
        verify_receipt=False,
        check_cancelled=check_cancelled,
    )
    assert rep.cancelled is True
    assert rep.cancel_reason == "stopped"
    assert submit_called["flag"] is False
    assert approve_called["flag"] is False
    assert rep.auto_approved == []


def test_stop_after_broadcast_still_watches_and_reports_receipt() -> None:
    policy = _eth_policy("5")
    nodes = parse_dag(
        "nodes:\n"
        '  - {id: n1, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}\n'
        '  - {id: n2, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: [n1]}\n'
    )
    entries = [
        DictEntry(placeholder="<crypto_address_1>", value=BOB, origins={"address_book"}),
        DictEntry(placeholder="<amount_1>", value=Decimal("1"), origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]
    tx_hash = "0x" + "55" * 32
    stopped = {"flag": False}
    submitted: list[str] = []
    receipt_polls = {"count": 0}

    class _DelayedReceiptRpc:
        def call(self, method: str, params: list[Any]) -> Any:
            if method == "eth_getBalance":
                return hex(10 * 10**18)
            if method == "eth_estimateGas":
                return hex(21000)
            if method == "eth_gasPrice":
                return hex(10**9)
            if method == "eth_getTransactionReceipt":
                receipt_polls["count"] += 1
                if receipt_polls["count"] == 1:
                    return None  # not indexed yet on first check
                return {
                    "transactionHash": tx_hash,
                    "status": "0x1",
                    "blockNumber": "0x10",
                    "from": ACCT_A,
                    "to": BOB,
                }
            if method == "eth_getTransactionByHash":
                return {
                    "hash": tx_hash,
                    "from": ACCT_A,
                    "to": BOB,
                    "value": hex(10**18),
                    "input": "0x",
                }
            return "0x1"

    def submit(nid: str, _sr: SignRequest) -> dict[str, Any]:
        submitted.append(nid)
        stopped["flag"] = True  # User presses Stop right after n1 is broadcast!
        return {"status": "success", "hash": tx_hash}

    def check_cancelled() -> None:
        if stopped["flag"]:
            raise ModuleError("app", "stopped", "run stopped by user")

    rep = run_dag(
        nodes,
        entries,
        ToolContext(
            run_id="stop-after-broadcast-watch",
            account=ACCT_A,
            chain_id=1,
            policy=policy,
            rpc=_DelayedReceiptRpc(),
            config={"receipt_poll_timeout_s": 2.0, "receipt_poll_interval_s": 0.01},
        ),
        approve=lambda _n, _s, _sr: True,
        submit=submit,
        verify_receipt=True,
        check_cancelled=check_cancelled,
    )
    # n1 was already broadcast: its receipt MUST still be watched and verified!
    assert receipt_polls["count"] >= 2
    assert rep.status["n1"] == "ok"
    assert rep.outputs["n1"]["hash"] == tx_hash
    # n2 must NOT run after the stop.
    assert submitted == ["n1"]
    assert rep.cancelled is True
    assert rep.cancel_reason == "stopped"
