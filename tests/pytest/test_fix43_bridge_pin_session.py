"""FIX43 tests: always-on bridge, no terminal token, PIN starts/ends session."""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
import threading
from typing import Any

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from access_layer.app import AppSession
from access_layer.app.__main__ import _build_parser
from access_layer.bridge import BridgeServer, BridgeSession
from access_layer.core import PolicyConfig, TokenCap

ORIGIN = "http://127.0.0.1:5173"
BAD_ORIGIN = "http://evil.example"
ADDR = "0x" + "aa" * 20
ALICE = "0x" + "11" * 20

_SETTINGS_HELLO_KEYS = frozenset({
    "cloud_reader_available",
    "rpc_options",
    "rpc_default",
    "model_options",
    "model_default",
    "cloud_model_default",
    "exchange_options",
    "exchange_default",
    "search_options",
    "search_default",
    "ask_before_every_signing",
    "cloud_setup",
})


def ws_url(srv: BridgeServer) -> str:
    return f"ws://127.0.0.1:{srv.port}/"


def _make_fake_rpc() -> Any:
    class _FakeRpc:
        def call(self, method: str, params: list[Any] | None = None) -> Any:
            if method == "eth_chainId":
                return hex(31337)
            if method == "eth_getBalance":
                return hex(10**18)
            raise AssertionError(f"unexpected RPC {method}")

    return _FakeRpc()


class _FakeTagged:
    def __init__(self, text: str, entries: list[Any]) -> None:
        self.text = text
        self.entries = entries


def _make_locked_app(tmp_path: Path) -> tuple[BridgeServer, BridgeSession, AppSession]:
    env_file = tmp_path / ".env"
    srv = BridgeServer(
        port=0,
        pin_required=True,
        cloud_reader_available=True,
        rpc_options=[{"id": "anvil", "label": "Local Anvil", "kind": "local", "chain_id": 31337}],
        rpc_default="anvil",
        model_options=[{"id": "local", "label": "Local Model", "kind": "local"}],
        model_default="local",
        exchange_options=[{"id": "uni", "label": "Uniswap", "chain_id": 31337}],
        exchange_default="uni",
        ask_before_every_signing=True,
    )
    bridge = BridgeSession(srv, timeout=5)
    session = AppSession(
        bridge=bridge,
        tagger=lambda text, book: _FakeTagged(text="<user>check balance</user>", entries=[]),
        planner=lambda tagged, book, llm, choose: None,
        llm=lambda msgs: "",
        rpc=_make_fake_rpc(),
        address_book={"Alice": ALICE},
        policy=PolicyConfig(caps={"ETH": TokenCap(per_request="1.0", per_recipient="1.0")}),
        env_path=str(env_file),
    )
    return srv, bridge, session


def test_page_url_has_no_token():
    srv_default = BridgeServer(port=8765)
    assert not hasattr(srv_default, "token")
    assert srv_default.page_url() == "http://127.0.0.1:5173"
    assert "token" not in srv_default.page_url()

    srv_custom = BridgeServer(port=9123)
    assert srv_custom.page_url() == "http://127.0.0.1:5173/?port=9123"
    assert "token" not in srv_custom.page_url()


@pytest.mark.asyncio
async def test_handshake_tokenless_origin_busy_and_reconnect():
    srv = BridgeServer(port=0)
    await srv.start()
    try:
        # Wrong origin refused with 403.
        with pytest.raises(InvalidStatus) as exc_bad:
            async with connect(ws_url(srv), origin=BAD_ORIGIN):
                pass
        assert exc_bad.value.response.status_code == 403

        # Missing origin refused with 403.
        with pytest.raises(InvalidStatus) as exc_none:
            async with connect(ws_url(srv)):
                pass
        assert exc_none.value.response.status_code == 403

        # Allowed origin and no token accepted; second page refused with 403.
        async with connect(ws_url(srv), origin=ORIGIN) as ws1:
            await ws1.send(json.dumps({"v": 1, "type": "hello", "address": ADDR, "chainId": 31337}))
            await srv.wait_connected(timeout=2)

            with pytest.raises(InvalidStatus) as exc_busy:
                async with connect(ws_url(srv), origin=ORIGIN):
                    pass
            assert exc_busy.value.response.status_code == 403

        # After first page disconnects, a new page can connect repeatedly.
        for _ in range(3):
            async with connect(ws_url(srv), origin=ORIGIN) as ws_next:
                await ws_next.send(json.dumps({"v": 1, "type": "hello", "address": ADDR, "chainId": 31337}))
                await srv.wait_connected(timeout=2)
                assert srv.account == ADDR
    finally:
        await srv.stop()


def test_app_start_always_on_without_connected_page(tmp_path: Path):
    srv, bridge, session = _make_locked_app(tmp_path)
    lines: list[str] = []
    session._write = lines.append  # type: ignore[method-assign]
    try:
        # start() must not block waiting for a page or fail with not_connected.
        session.start()
        joined = "\n".join(lines)
        assert "Open the page:" in joined
        assert "token=" not in joined
        assert srv.port > 0
    finally:
        session.stop()


def test_cli_connect_timeout_still_accepted_deprecated():
    parser = _build_parser()
    args = parser.parse_args(["--connect-timeout", "10"])
    assert args.connect_timeout == 10.0


async def _recv_reply(ws, timeout: float = 2.0) -> dict:
    """Next message that is not a background hello update (the app's start-up checks push those at
    any moment). While locked, each skipped update must still carry no settings fields."""
    while True:
        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout))
        if msg.get("type") != "hello":
            return msg
        if msg.get("locked") is True:
            assert _SETTINGS_HELLO_KEYS.isdisjoint(msg.keys()), msg


async def _recv_unlocked_hello(ws, timeout: float = 2.0) -> dict:
    """The hello sent after a successful PIN, skipping any locked update queued just before it."""
    while True:
        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout))
        if msg.get("type") == "hello" and msg.get("locked") is True:
            assert _SETTINGS_HELLO_KEYS.isdisjoint(msg.keys()), msg
            continue
        return msg


@pytest.mark.asyncio
async def test_locked_state_strips_hello_and_refuses_all_other_messages(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    srv, bridge, _session = _make_locked_app(tmp_path)
    bridge.start()
    try:
        async with connect(ws_url(srv), origin=ORIGIN) as ws:
            # Pre-PIN hello must carry pin_configured / locked and NO settings fields.
            await ws.send(json.dumps({"v": 1, "type": "hello", "address": ADDR, "chainId": 31337, "wallet": "Fake"}))
            hello_pre = json.loads(await asyncio.wait_for(ws.recv(), 2))
            assert hello_pre["type"] == "hello"
            assert hello_pre["pin_configured"] is False
            assert hello_pre.get("locked") is True
            assert _SETTINGS_HELLO_KEYS.isdisjoint(hello_pre.keys())

            # Pushing runtime setup while locked must not leak settings.
            bridge.set_cloud_reader_available(True)
            hello_push = json.loads(await asyncio.wait_for(ws.recv(), 2))
            assert hello_push["type"] == "hello"
            assert hello_push.get("locked") is True
            assert _SETTINGS_HELLO_KEYS.isdisjoint(hello_push.keys())

            # Every message type other than hello / pin_auth is refused with pin_required.
            blocked_messages = [
                {"v": 1, "type": "prompt", "id": "p1", "text": "check balance"},
                {"v": 1, "type": "answer", "id": "run-1:q1", "value": "yes"},
                {"v": 1, "type": "stop", "id": "run-1"},
                {"v": 1, "type": "wallet_pending", "id": "run-1:n1"},
                {"v": 1, "type": "result", "id": "run-1:n1", "status": "success"},
                {"v": 1, "type": "lock"},
                {"v": 1, "type": "pong"},
                {"v": 1, "type": "unknown_type"},
            ]
            for payload in blocked_messages:
                await ws.send(json.dumps(payload))
                resp = await _recv_reply(ws)
                assert resp["type"] == "status"
                assert resp["phase"] == "error"
                assert resp["detail"]["code"] == "pin_required", f"failed for {payload['type']}: {resp}"

            # setup is refused with pin_required.
            await ws.send(json.dumps({"v": 1, "type": "setup", "cloud_threshold": 5}))
            setup_resp = await _recv_reply(ws)
            assert setup_resp["type"] == "setup_result"
            assert setup_resp["ok"] is False
            assert setup_resp.get("code") == "pin_required"

            # list_models is refused with pin_required.
            await ws.send(json.dumps({"v": 1, "type": "list_models", "request_id": "r1", "target": "gemini"}))
            lm_resp = await _recv_reply(ws)
            assert lm_resp["type"] == "model_list"
            assert lm_resp["ok"] is False
            assert lm_resp.get("code") == "pin_required"

            # Unlock with first-time PIN setup.
            with caplog.at_level(logging.DEBUG, logger="access_layer"):
                await ws.send(json.dumps({"v": 1, "type": "pin_auth", "mode": "setup", "pin": "135790"}))
                pin_ok = await _recv_reply(ws)
                hello_post = await _recv_unlocked_hello(ws)

            assert pin_ok["type"] == "pin_result" and pin_ok["ok"] is True
            assert hello_post["type"] == "hello"
            assert hello_post.get("locked") is False
            assert hello_post["pin_configured"] is True
            assert "cloud_setup" in hello_post
            assert "rpc_options" in hello_post
            assert hello_post["cloud_setup"]["address_book"] == {"Alice": ALICE}
            assert "ETH" in hello_post["cloud_setup"]["policy_caps"]

            # Session id created on server, never sent on wire, never logged, never written to .env.
            sid = srv._session_id
            assert isinstance(sid, str) and len(sid) >= 32
            assert sid not in json.dumps(pin_ok)
            assert sid not in json.dumps(hello_post)
            assert sid not in caplog.text
            assert not (tmp_path / ".env").exists() or sid not in (tmp_path / ".env").read_text(encoding="utf-8")
            assert not (tmp_path / ".pin.key").exists()
            from access_layer.app import secrets_store
            stored_pin = secrets_store.get("KIBO_PIN_HASH")
            assert stored_pin is not None and sid not in stored_pin
    finally:
        bridge.stop()


@pytest.mark.asyncio
async def test_wrong_pin_five_times_locks_for_30s(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import access_layer.app.session as session_mod

    clock = [1000.0]
    monkeypatch.setattr(session_mod.time, "monotonic", lambda: clock[0])

    srv, bridge, session = _make_locked_app(tmp_path)
    assert session.apply_pin_auth({"mode": "setup", "pin": "246810"}) == (True, "Pincode set.", True)

    bridge.start()
    try:
        async with connect(ws_url(srv), origin=ORIGIN) as ws:
            for i in range(4):
                await ws.send(json.dumps({"v": 1, "type": "pin_auth", "mode": "existing", "pin": f"00000{i}"}))
                r = json.loads(await asyncio.wait_for(ws.recv(), 2))
                assert r["type"] == "pin_result" and r["ok"] is False
                assert "incorrect" in r["message"].lower()

            # 5th wrong attempt triggers 30s lockout.
            await ws.send(json.dumps({"v": 1, "type": "pin_auth", "mode": "existing", "pin": "999999"}))
            r5 = json.loads(await asyncio.wait_for(ws.recv(), 2))
            assert r5["type"] == "pin_result" and r5["ok"] is False
            assert "30s" in r5["message"]

            # Even the right PIN is rejected during lockout.
            clock[0] += 10.0
            await ws.send(json.dumps({"v": 1, "type": "pin_auth", "mode": "existing", "pin": "246810"}))
            r_locked = json.loads(await asyncio.wait_for(ws.recv(), 2))
            assert r_locked["type"] == "pin_result" and r_locked["ok"] is False
            assert "try again" in r_locked["message"].lower()

            # After 30s lockout expires, the right PIN succeeds.
            clock[0] += 21.0
            await ws.send(json.dumps({"v": 1, "type": "pin_auth", "mode": "existing", "pin": "246810"}))
            r_ok = json.loads(await asyncio.wait_for(ws.recv(), 2))
            hello_ok = json.loads(await asyncio.wait_for(ws.recv(), 2))
            assert r_ok["type"] == "pin_result" and r_ok["ok"] is True
            assert hello_ok["type"] == "hello" and "cloud_setup" in hello_ok
    finally:
        bridge.stop()


@pytest.mark.asyncio
async def test_disconnect_and_lock_end_session_and_cancel_active_run(tmp_path: Path):
    srv, bridge, session = _make_locked_app(tmp_path)
    assert session.apply_pin_auth({"mode": "setup", "pin": "654321"}) == (True, "Pincode set.", True)
    bridge.start()
    try:
        # 1. Unlock, then send lock -> session ends, locked hello sent, prompt blocked.
        async with connect(ws_url(srv), origin=ORIGIN) as ws:
            await ws.send(json.dumps({"v": 1, "type": "hello", "address": ADDR, "chainId": 31337}))
            _ = json.loads(await asyncio.wait_for(ws.recv(), 2))

            await ws.send(json.dumps({"v": 1, "type": "pin_auth", "mode": "existing", "pin": "654321"}))
            pin_ok = json.loads(await asyncio.wait_for(ws.recv(), 2))
            hello_full = json.loads(await asyncio.wait_for(ws.recv(), 2))
            assert pin_ok["ok"] is True
            assert "cloud_setup" in hello_full
            first_sid = srv._session_id
            assert first_sid is not None

            await ws.send(json.dumps({"v": 1, "type": "lock"}))
            hello_locked = json.loads(await asyncio.wait_for(ws.recv(), 2))
            assert hello_locked["type"] == "hello"
            assert hello_locked.get("locked") is True
            assert _SETTINGS_HELLO_KEYS.isdisjoint(hello_locked.keys())
            assert srv._pin_verified is False
            assert srv._session_id is None

            await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p-after-lock", "text": "hi"}))
            blocked = json.loads(await asyncio.wait_for(ws.recv(), 2))
            assert blocked["phase"] == "error" and blocked["detail"]["code"] == "pin_required"

            # Re-unlock on same connection creates a brand-new session id.
            await ws.send(json.dumps({"v": 1, "type": "pin_auth", "mode": "existing", "pin": "654321"}))
            pin_ok2 = json.loads(await asyncio.wait_for(ws.recv(), 2))
            _ = json.loads(await asyncio.wait_for(ws.recv(), 2))
            assert pin_ok2["ok"] is True
            assert srv._session_id is not None and srv._session_id != first_sid

        # 2. Disconnect / reload -> next connection must enter PIN again.
        for _ in range(50):
            if srv._conn is None:
                break
            await asyncio.sleep(0.02)
        assert srv._pin_verified is False
        assert srv._session_id is None
        async with connect(ws_url(srv), origin=ORIGIN) as ws2:
            await ws2.send(json.dumps({"v": 1, "type": "hello", "address": ADDR, "chainId": 31337}))
            hello_reload = json.loads(await asyncio.wait_for(ws2.recv(), 2))
            assert hello_reload["type"] == "hello"
            assert hello_reload.get("locked") is True
            assert _SETTINGS_HELLO_KEYS.isdisjoint(hello_reload.keys())

            await ws2.send(json.dumps({"v": 1, "type": "prompt", "id": "p-reload", "text": "hi"}))
            blocked2 = json.loads(await asyncio.wait_for(ws2.recv(), 2))
            assert blocked2["phase"] == "error" and blocked2["detail"]["code"] == "pin_required"

            # 3. Unlock, start an active run with a pending question, then send lock -> cancels cleanly.
            await ws2.send(json.dumps({"v": 1, "type": "pin_auth", "mode": "existing", "pin": "654321"}))
            _ = json.loads(await asyncio.wait_for(ws2.recv(), 2))
            _ = json.loads(await asyncio.wait_for(ws2.recv(), 2))

            bridge.begin_run("run-lock-1", account=ADDR, chain_id=31337)
            q_errors: list[BaseException] = []

            def _ask() -> None:
                try:
                    bridge.ask_question("run-lock-1", "Continue?", ["Yes", "No"])
                except BaseException as exc:  # noqa: BLE001
                    q_errors.append(exc)

            t = threading.Thread(target=_ask, daemon=True)
            t.start()

            q_msg = json.loads(await asyncio.wait_for(ws2.recv(), 2))
            assert q_msg["type"] == "question"

            await ws2.send(json.dumps({"v": 1, "type": "lock"}))
            # Expect both cancel (for the active question) and locked hello.
            got = [
                json.loads(await asyncio.wait_for(ws2.recv(), 2)),
                json.loads(await asyncio.wait_for(ws2.recv(), 2)),
            ]
            types = {m["type"] for m in got}
            assert types == {"cancel", "hello"}
            hello_msg = next(m for m in got if m["type"] == "hello")
            assert hello_msg.get("locked") is True
            assert _SETTINGS_HELLO_KEYS.isdisjoint(hello_msg.keys())

            t.join(timeout=2)
            assert len(q_errors) == 1
            assert getattr(q_errors[0], "code", None) == "run_stopped"
            assert srv._pin_verified is False
            assert srv._session_id is None
            bridge.end_run("run-lock-1")
    finally:
        bridge.stop()
