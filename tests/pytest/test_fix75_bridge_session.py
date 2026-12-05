"""Regression tests for FIX75: bridge/PIN/account-binding/Helios lifetime (C-1, C-2, C-3, D-4)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import keyring
import keyring.backend
import keyring.errors
import pytest
from websockets.asyncio.client import connect

from access_layer.app import AppSession, secrets_store
from access_layer.app.helios import HeliosManager, HeliosSettings, HeliosWaitCancelled
from access_layer.app.session import (
    OWN_IP_NO,
    OWN_IP_YES,
    RpcOption,
    _hash_pin,
    _verify_pin_hash,
)
from access_layer.bridge import BridgePrompt, BridgeServer, BridgeSession
from access_layer.core import HttpRpcClient, ModuleError, PolicyConfig, TokenCap
from access_layer.core.contracts import SignRequest
from access_layer.net import transport as net_transport
from access_layer.net.transport import NetworkSettings


@pytest.fixture(autouse=True)
def _restore_net_transport() -> Any:
    prev = net_transport.current_settings()
    yield
    net_transport.configure(prev)


ADDR = "0x" + "ab" * 20
ORIGIN = "http://127.0.0.1:5173"
TX = SignRequest(
    kind="transaction",
    chain_id=31337,
    summary="send 1 ETH",
    tx={"to": "0x" + "11" * 20, "value": "0xde0b6b3a7640000", "data": "0x"},
)


def _pin_handler(msg: dict[str, Any]) -> tuple[bool, str, bool]:
    return (msg.get("pin") == "123456", "", True)


async def _recv_until(ws: Any, pred: Any, timeout: float = 2.0) -> dict[str, Any]:
    while True:
        m = json.loads(await asyncio.wait_for(ws.recv(), timeout))
        if pred(m):
            return m


async def _unlocked_page(srv: BridgeServer, addr: str = ADDR) -> Any:
    ws = await connect(f"ws://127.0.0.1:{srv.port}/", origin=ORIGIN)
    await ws.send(json.dumps({"v": 1, "type": "hello", "address": addr, "chainId": 31337, "wallet": "Fake"}))
    await ws.send(json.dumps({"v": 1, "type": "pin_auth", "mode": "existing", "pin": "123456"}))
    await _recv_until(ws, lambda m: m.get("type") == "pin_result" and m["ok"])
    await asyncio.sleep(0.05)
    return ws


# ---------------------------------------------------------------------------
# C-1: Lock / reload / wallet disconnect between next_prompt() and begin_run()
#      + PIN check in request() and question()
# ---------------------------------------------------------------------------


def test_c1_lock_in_dequeue_window_cancels_run_and_sends_no_request() -> None:
    async def _run() -> None:
        srv = BridgeServer(port=0, pin_required=True)
        srv.set_pin_handler(_pin_handler)
        srv.set_pin_configured(True)
        await srv.start()
        try:
            ws = await _unlocked_page(srv)
            await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p1", "text": "send 1 ETH to Alice"}))
            prompt = await asyncio.wait_for(srv.next_prompt(), 2.0)
            await ws.send(json.dumps({"v": 1, "type": "lock"}))
            await _recv_until(ws, lambda m: m.get("type") == "hello" and m.get("locked") is True)

            srv.begin_run("r1", account=prompt.account, chain_id=prompt.chain_id)
            assert srv.run_cancel_reason("r1") == ("stopped", "session locked by user")

            with pytest.raises(ModuleError) as exc_info:
                await srv.request(TX, "n1", "r1", timeout=1.0)
            assert exc_info.value.code == "run_stopped"

            with pytest.raises(asyncio.TimeoutError):
                await _recv_until(ws, lambda m: m.get("type") == "request", timeout=0.2)

            srv.end_run("r1")
            await ws.close()
        finally:
            await srv.stop()

    asyncio.run(_run())


def test_c1_disconnect_in_dequeue_window_cancels_run() -> None:
    async def _run() -> None:
        srv = BridgeServer(port=0, pin_required=True)
        srv.set_pin_handler(_pin_handler)
        srv.set_pin_configured(True)
        await srv.start()
        try:
            ws = await _unlocked_page(srv)
            await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p1", "text": "send 1 ETH to Alice"}))
            prompt = await asyncio.wait_for(srv.next_prompt(), 2.0)
            await ws.close()
            await asyncio.sleep(0.1)

            # New locked tab connects before begin_run()
            ws2 = await connect(f"ws://127.0.0.1:{srv.port}/", origin=ORIGIN)
            await ws2.send(json.dumps({"v": 1, "type": "hello", "address": ADDR, "chainId": 31337, "wallet": "Fake"}))
            await _recv_until(ws2, lambda m: m.get("type") == "hello" and m.get("locked") is True)

            srv.begin_run("r2", account=prompt.account, chain_id=prompt.chain_id)
            assert srv.run_cancel_reason("r2") == ("not_connected", "wallet page disconnected")

            with pytest.raises(ModuleError) as exc_info:
                await srv.request(TX, "n1", "r2", timeout=1.0)
            assert exc_info.value.code == "not_connected"

            with pytest.raises(asyncio.TimeoutError):
                await _recv_until(ws2, lambda m: m.get("type") == "request", timeout=0.2)

            srv.end_run("r2")
            await ws2.close()
        finally:
            await srv.stop()

    asyncio.run(_run())


def test_c1_wallet_disconnect_hello_null_in_dequeue_window_cancels_run() -> None:
    async def _run() -> None:
        srv = BridgeServer(port=0, pin_required=True)
        srv.set_pin_handler(_pin_handler)
        srv.set_pin_configured(True)
        await srv.start()
        try:
            ws = await _unlocked_page(srv)
            await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p1", "text": "send 1 ETH to Alice"}))
            prompt = await asyncio.wait_for(srv.next_prompt(), 2.0)
            await ws.send(json.dumps({"v": 1, "type": "hello", "address": None, "chainId": None}))
            await asyncio.sleep(0.1)

            srv.begin_run("r3", account=prompt.account, chain_id=prompt.chain_id)
            assert srv.run_cancel_reason("r3") == ("not_connected", "wallet disconnected")
            srv.end_run("r3")
            await ws.close()
        finally:
            await srv.stop()

    asyncio.run(_run())


def test_c1_request_and_question_refuse_when_pin_locked() -> None:
    async def _run() -> None:
        srv = BridgeServer(port=0, pin_required=True)
        srv.set_pin_handler(_pin_handler)
        srv.set_pin_configured(True)
        await srv.start()
        try:
            ws = await connect(f"ws://127.0.0.1:{srv.port}/", origin=ORIGIN)
            await ws.send(json.dumps({"v": 1, "type": "hello", "address": ADDR, "chainId": 31337, "wallet": "Fake"}))
            await _recv_until(ws, lambda m: m.get("type") == "hello" and m.get("locked") is True)

            srv.begin_run("r-locked", account=ADDR, chain_id=31337)
            with pytest.raises(ModuleError) as req_exc:
                await srv.request(TX, "n1", "r-locked", timeout=1.0)
            assert req_exc.value.code == "pin_required"

            with pytest.raises(ModuleError) as q_exc:
                await srv.question("Continue?", ["Yes", "No"], "r-locked", timeout=1.0)
            assert q_exc.value.code == "pin_required"

            with pytest.raises(asyncio.TimeoutError):
                await _recv_until(ws, lambda m: m.get("type") in ("request", "question"), timeout=0.2)

            srv.end_run("r-locked")
            await ws.close()
        finally:
            await srv.stop()

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# C-2: Keystore read error must not fail open to first-time PIN setup
# ---------------------------------------------------------------------------


class _FlakyKeyring(keyring.backend.KeyringBackend):
    priority = 10

    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}
        self.fail_get = False

    def get_password(self, service: str, username: str) -> str | None:
        if self.fail_get:
            raise keyring.errors.KeyringLocked("keystore locked")
        return self.store.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.store[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self.store.pop((service, username), None)


def _make_pin_session(tmp_path: Path) -> tuple[AppSession, BridgeServer]:
    srv = BridgeServer(port=0, pin_required=True)
    session = AppSession(
        bridge=BridgeSession(srv, timeout=5),
        tagger=lambda text, book: None,
        planner=lambda tagged, book, llm, choose: None,
        llm=lambda msgs: "",
        rpc=HttpRpcClient("http://127.0.0.1:8545"),
        address_book={"Alice": "0x" + "11" * 20},
        policy=PolicyConfig(caps={"ETH": TokenCap(per_request="1.0", per_recipient="1.0")}),
        env_path=str(tmp_path / ".env"),
    )
    return session, srv


def test_c2_get_checked_distinguishes_read_error_from_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    kr = _FlakyKeyring()
    old_kr = keyring.get_keyring()
    keyring.set_keyring(kr)
    secrets_store.reset_state()
    try:
        assert secrets_store.get_checked("MISSING_KEY") == (None, True)
        kr.store[(secrets_store.SERVICE_NAME, "PRESENT_KEY")] = "secret-val"
        assert secrets_store.get_checked("PRESENT_KEY") == ("secret-val", True)
        kr.fail_get = True
        assert secrets_store.get_checked("PRESENT_KEY") == (None, False)
    finally:
        keyring.set_keyring(old_kr)
        secrets_store.reset_state()


def test_c2_keystore_read_error_shows_login_and_refuses_setup(tmp_path: Path) -> None:
    kr = _FlakyKeyring()
    old_kr = keyring.get_keyring()
    keyring.set_keyring(kr)
    secrets_store.reset_state()
    expected_msg = "Your system keystore could not be read. Unlock it and restart the app."
    try:
        orig_hash = _hash_pin("135790")
        kr.store[(secrets_store.SERVICE_NAME, secrets_store.PIN_SECRET_NAME)] = orig_hash

        kr.fail_get = True
        session, srv = _make_pin_session(tmp_path)
        assert srv._pin_configured is True

        ok_setup, msg_setup, cfg_setup = session.apply_pin_auth({"mode": "setup", "pin": "000000"})
        assert ok_setup is False
        assert msg_setup == expected_msg
        assert cfg_setup is True

        ok_login, msg_login, cfg_login = session.apply_pin_auth({"mode": "existing", "pin": "135790"})
        assert ok_login is False
        assert msg_login == expected_msg
        assert cfg_login is True

        # Restore keystore reads: original PIN hash must remain intact and verify.
        kr.fail_get = False
        stored = kr.store[(secrets_store.SERVICE_NAME, secrets_store.PIN_SECRET_NAME)]
        assert _verify_pin_hash("135790", stored)
        assert not _verify_pin_hash("000000", stored)

        session_ok, srv_ok = _make_pin_session(tmp_path)
        assert srv_ok._pin_configured is True
        assert session_ok.apply_pin_auth({"mode": "existing", "pin": "135790"}) == (True, "Pincode verified.", True)
    finally:
        keyring.set_keyring(old_kr)
        secrets_store.reset_state()


def test_c2_definite_absent_still_allows_first_time_setup(tmp_path: Path) -> None:
    kr = _FlakyKeyring()
    old_kr = keyring.get_keyring()
    keyring.set_keyring(kr)
    secrets_store.reset_state()
    try:
        session, srv = _make_pin_session(tmp_path)
        assert srv._pin_configured is False
        assert session.apply_pin_auth({"mode": "setup", "pin": "246810"}) == (True, "Pincode set.", True)
    finally:
        keyring.set_keyring(old_kr)
        secrets_store.reset_state()


# ---------------------------------------------------------------------------
# C-3: Request payload carries account; bridge.ts verifies active account
# ---------------------------------------------------------------------------


def test_c3_request_payload_carries_run_account() -> None:
    async def _run() -> None:
        srv = BridgeServer(port=0, pin_required=False)
        await srv.start()
        try:
            ws = await connect(f"ws://127.0.0.1:{srv.port}/", origin=ORIGIN)
            await ws.send(json.dumps({"v": 1, "type": "hello", "address": ADDR, "chainId": 31337, "wallet": "Fake"}))
            await asyncio.sleep(0.05)

            srv.begin_run("r-acct", account=ADDR, chain_id=31337)
            task = asyncio.create_task(srv.request(TX, "n1", "r-acct", timeout=2.0))
            req_msg = await _recv_until(ws, lambda m: m.get("type") == "request")
            assert req_msg.get("account") == ADDR

            await ws.send(json.dumps({"v": 1, "type": "result", "id": req_msg["id"], "status": "rejected", "error": "denied"}))
            res = await task
            assert res.status == "rejected"
            srv.end_run("r-acct")
            await ws.close()
        finally:
            await srv.stop()

    asyncio.run(_run())


def test_c3_bridge_ts_checks_account_before_signing() -> None:
    src = (Path(__file__).resolve().parents[2] / "source").joinpath("web", "src", "bridge.ts").read_text(encoding="utf-8")
    start = src.index("async function handleRequest(")
    end = src.index("function openSocket(", start)
    body = src[start:end]

    acct_check_pos = body.index("wallet account changed")
    send_tx_pos = body.index("await sendTransaction(")
    sign_td_pos = body.index("await signTypedData(")

    assert "msg.account" in body[:acct_check_pos]
    assert ".toLowerCase()" in body[:acct_check_pos]
    assert acct_check_pos < send_tx_pos
    assert acct_check_pos < sign_td_pos


# ---------------------------------------------------------------------------
# D-4: Helios own-IP consent is per prompt
# ---------------------------------------------------------------------------


class _FakeBridge:
    def __init__(self, prompts: list[BridgePrompt], answers: list[str]) -> None:
        self._prompts = list(prompts)
        self._answers = list(answers)
        self.questions: list[str] = []
        self.statuses: list[tuple[str, str, dict[str, Any]]] = []

    def next_prompt(self, timeout: float | None = None) -> BridgePrompt:
        return self._prompts.pop(0)

    def begin_run(self, run_id: str, account: str | None = None, chain_id: int | None = None) -> None:
        return None

    def end_run(self, run_id: str) -> None:
        return None

    def forget_run(self, run_id: str) -> None:
        return None

    def cancel_reason(self, run_id: str) -> tuple[str, str] | None:
        return None

    def send_status(self, run_id: str, phase: str, detail: dict[str, Any] | None = None) -> None:
        self.statuses.append((run_id, phase, dict(detail or {})))

    def ask_question(self, run_id: str, text: str, options: list[str], **kwargs: Any) -> str:
        self.questions.append(text)
        return self._answers.pop(0)


class _FakeHelios:
    def __init__(self) -> None:
        self.running = False
        self.ensure_calls = 0
        self.stop_calls = 0

    def is_ready_for(self, execution_rpc: str, chain_id: int) -> bool:
        return self.running

    def ensure_running(self, execution_rpc: str, chain_id: int, settings: Any, **kwargs: Any) -> str:
        self.running = True
        self.ensure_calls += 1
        return "http://127.0.0.1:8546"

    def stop(self) -> None:
        self.running = False
        self.stop_calls += 1


def _make_helios_session(
    bridge: _FakeBridge,
    helios: _FakeHelios,
    *,
    network_mode: str = "tor",
    own_ip_fallback: str = "ask",
) -> AppSession:
    rpc_opt = RpcOption(
        id="sepolia_publicnode",
        label="PublicNode (Sepolia)",
        url="https://ethereum-sepolia-rpc.publicnode.com",
        kind="remote",
        chain_id=11155111,
        helios=True,
    )
    session = AppSession(
        bridge=bridge,
        tagger=lambda text, book: (_ for _ in ()).throw(ModuleError("front", "stop_early", "done")),
        planner=lambda tagged, book, llm, choose: None,
        llm=lambda msgs: "",
        rpc=HttpRpcClient("http://127.0.0.1:8545"),
        address_book={"Alice": "0x" + "11" * 20},
        policy=PolicyConfig(caps={"ETH": TokenCap(per_request="1.0", per_recipient="1.0")}),
        rpc_options=[rpc_opt],
        rpc_default="sepolia_publicnode",
        helios=HeliosSettings(
            consensus_rpc={11155111: "http://testing.sepolia.beacon-api.nimbus.team"}
        ),
        helios_manager=helios,  # type: ignore[arg-type]
        network=NetworkSettings(mode=network_mode, own_ip_fallback=own_ip_fallback),
        pin_hash=_hash_pin("123456"),
    )
    session.helios_status = (True, "ready")
    return session


def test_d4_helios_stops_after_consented_tor_run_and_asks_again() -> None:
    p1 = BridgePrompt(id="p1", text="check balance", account=ADDR, chain_id=11155111, rpc="sepolia_publicnode", rpc_verify=True)
    p2 = BridgePrompt(id="p2", text="check balance", account=ADDR, chain_id=11155111, rpc="sepolia_publicnode", rpc_verify=True)
    bridge = _FakeBridge([p1, p2], [OWN_IP_YES, OWN_IP_NO])
    helios = _FakeHelios()
    session = _make_helios_session(bridge, helios, network_mode="tor", own_ip_fallback="ask")

    # Run 1: user consents -> Helios starts, then stops when run ends.
    session.run_once()
    assert helios.ensure_calls == 1
    assert helios.running is False
    assert helios.stop_calls >= 1
    assert len(bridge.questions) == 1

    # Run 2: asks again; user answers "No, skip" -> Helios stopped and helios_no_tor reported.
    stops_before = helios.stop_calls
    session.run_once()
    assert len(bridge.questions) == 2
    assert helios.ensure_calls == 1
    assert helios.running is False
    assert helios.stop_calls > stops_before
    error_codes = [d.get("code") for _r, phase, d in bridge.statuses if phase == "error"]
    assert "helios_no_tor" in error_codes


def test_d4_helios_stops_on_no_skip_even_if_running() -> None:
    p1 = BridgePrompt(id="p1", text="check balance", account=ADDR, chain_id=11155111, rpc="sepolia_publicnode", rpc_verify=True)
    bridge = _FakeBridge([p1], [OWN_IP_NO])
    helios = _FakeHelios()
    helios.running = True
    session = _make_helios_session(bridge, helios, network_mode="tor", own_ip_fallback="ask")

    with pytest.raises(ModuleError) as exc_info:
        session._helios_own_ip_consent("run-1", session._rpc_by_id["sepolia_publicnode"])
    assert exc_info.value.code == "helios_no_tor"
    assert helios.running is False
    assert helios.stop_calls == 1


def test_d4_helios_stops_when_settings_switch_to_tor() -> None:
    bridge = _FakeBridge([], [])
    helios = _FakeHelios()
    helios.running = True
    session = _make_helios_session(bridge, helios, network_mode="own_ip", own_ip_fallback="ask")

    session.apply_page_setup({"network_mode": "tor"})
    assert session.network.mode == "tor"
    assert helios.running is False
    assert helios.stop_calls == 1


def test_d4_helios_wait_synced_handles_concurrent_stop() -> None:
    proc = MagicMock()
    proc.poll.return_value = None
    mgr = HeliosManager(
        popen=lambda *a, **kw: proc,
        rpc_factory=lambda url: SimpleNamespace(call=lambda m, p: "0xaa36a7" if m == "eth_chainId" else True),
        sleep=lambda _s: mgr.stop(),
    )
    with pytest.raises(HeliosWaitCancelled):
        mgr.ensure_running(
            "https://ethereum-sepolia-rpc.publicnode.com",
            11155111,
            HeliosSettings(consensus_rpc={11155111: "http://testing.sepolia.beacon-api.nimbus.team"}),
        )
    assert mgr.rpc_url is None
