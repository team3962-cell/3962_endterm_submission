"""Settings' single Save, end to end over the real bridge, then a restart from the saved files.

A test page connects to a real BridgeServer + AppSession built from a copy of the shipped
examples/app_settings.json (and its address book and policy files), sends exactly what the Settings
Save button sends (one ``setup`` message, then one ``defaults`` message), and a second app started
from the same files must report every value back. No network, no browser, no real keys.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import subprocess
from typing import Any, Callable

import pytest
from websockets.asyncio.client import connect

from access_layer.app import AppSession
from access_layer.app.session import load_env_file, load_settings
from access_layer.bridge import BridgeServer, BridgeSession
from access_layer.core import FakeRpc
from access_layer.core.tokens import set_custom_tokens, set_listed_builtins

REPO = (Path(__file__).resolve().parents[2] / "source")
ORIGIN = "http://127.0.0.1:5173"
ADDR = "0x" + "ab" * 20
SEPOLIA = 11155111
TEST_PIN = "135790"
# Test-only values: never real keys.
FAKE_TAVILY_KEY = "tvly-test-key-not-real-0001"
FAKE_GEMINI_KEY = "test-gemini-key-not-real-0001"
KEY_ENVS = ("TAVILY_API_KEY", "ACCESS_LAYER_LLM_API_KEY")


def _shipped(rel: str) -> str:
    """The committed copy of an examples file (a developer's local edits must not change the test)."""
    res = subprocess.run(["git", "show", f"HEAD:source/examples/{rel}"], capture_output=True, text=True, cwd=REPO)
    if res.returncode == 0:
        return res.stdout
    return (REPO / "examples" / rel).read_text(encoding="utf-8")


@pytest.fixture()
def settings_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for name in KEY_ENVS:
        monkeypatch.delenv(name, raising=False)
    set_custom_tokens([])
    set_listed_builtins({})
    cfg = tmp_path / "cfg"
    (cfg / "send_eth").mkdir(parents=True)
    (cfg / "app_settings.json").write_text(_shipped("app_settings.json"), encoding="utf-8")
    for name in ("address_book.json", "address_book.anvil.json", "address_book.sepolia.json", "policy.json"):
        (cfg / "send_eth" / name).write_text(_shipped(f"send_eth/{name}"), encoding="utf-8")
    (cfg / ".env").write_text("", encoding="utf-8")
    yield cfg
    set_custom_tokens([])
    set_listed_builtins({})


def _chain_rpc(chain_id: int) -> FakeRpc:
    def handler(method: str, params: list[Any]) -> Any:
        if method == "eth_chainId":
            return hex(chain_id)
        if method == "eth_blockNumber":
            return "0x10"
        raise AssertionError(f"unexpected RPC call {method}")

    return FakeRpc(handler)


def _boot(cfg: Path) -> tuple[AppSession, BridgeServer, BridgeSession]:
    """Start the app the way __main__ does, from the files in cfg (fake RPC, no LLM calls)."""
    load_env_file(cfg / ".env")
    settings = load_settings(cfg / "app_settings.json")
    srv = BridgeServer(port=0, pin_required=True)
    bridge = BridgeSession(srv, timeout=5)
    rpc_clients = {o.id: _chain_rpc(o.chain_id or 31337) for o in settings.rpc_options}
    session = AppSession(
        bridge=bridge,
        tagger=lambda text, book: None,
        planner=lambda *a, **k: None,
        llm=lambda msgs: "",
        rpc=rpc_clients[settings.rpc_default],
        address_book=settings.address_book,
        address_books=settings.address_books,
        policy=settings.policy,
        cloud_threshold=settings.cloud_threshold,
        cloud_planner_ask=settings.cloud_planner_ask,
        planner_mode=settings.planner_mode,
        receipt_source=settings.receipt_source,
        network=settings.network,
        allow_remote_extractor=settings.allow_remote_extractor,
        rpc_options=settings.rpc_options,
        rpc_default=settings.rpc_default,
        rpc_clients=rpc_clients,
        model_options=settings.model_options,
        model_default=settings.model_default,
        cloud_model_default=settings.cloud_model_default,
        exchange_options=settings.exchange_options,
        exchange_default=settings.exchange_default,
        search_options=settings.search_options,
        search_default=settings.search_default,
        ask_before_every_signing=settings.ask_before_every_signing,
        settings_path=str(cfg / "app_settings.json"),
        env_path=str(cfg / ".env"),
        page_defaults=settings.page_defaults,
    )
    return session, srv, bridge


async def _recv_until(ws: Any, pred: Callable[[dict[str, Any]], bool], timeout: float = 5.0) -> dict[str, Any]:
    async def _loop() -> dict[str, Any]:
        while True:
            msg = json.loads(await ws.recv())
            if pred(msg):
                return msg

    return await asyncio.wait_for(_loop(), timeout)


async def _unlock(srv: BridgeServer, mode: str) -> tuple[Any, dict[str, Any]]:
    """Connect as the page on Sepolia, enter the PIN, return the socket and the unlocked hello."""
    ws = await connect(f"ws://127.0.0.1:{srv.port}", origin=ORIGIN)
    await ws.send(json.dumps({"v": 1, "type": "hello", "address": ADDR, "chainId": SEPOLIA, "wallet": "Fake"}))
    await _recv_until(ws, lambda m: m.get("type") == "hello")
    await ws.send(json.dumps({"v": 1, "type": "pin_auth", "mode": mode, "pin": TEST_PIN}))
    result = await _recv_until(ws, lambda m: m.get("type") == "pin_result")
    assert result["ok"] is True, result
    hello = await _recv_until(ws, lambda m: m.get("type") == "hello" and "cloud_setup" in m)
    return ws, hello


# What the Settings Save button sends for these edits (App.tsx gatherSettings, wire names from bridge.ts).
SAVE_SETUP = {
    "v": 1,
    "type": "setup",
    # AI Model Engine -> Cloud model setup (SetupPanel)
    "cloud_threshold": 8,
    "cloud_planner_ask": False,
    "allow_remote_extractor": False,
    "ask_before_every_signing": True,
    "permit_expiry_seconds": 600,
    "cloud_model": "gemini-flash",
    "model": "gemini-flash-test-model",
    "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
    "timeout_seconds": 90,
    "api_key": FAKE_GEMINI_KEY,
    # AI Model Engine -> Planner
    "planner_mode": "cloud",
    # Providers & Toolchain -> Network
    "network_mode": "direct",
    "own_ip_fallback": "never",
    # Wallet & Bridge -> Transaction tracking
    "receipt_source": "public",
    # AI Model Engine -> llama.cpp
    "local_model": {
        "id": "gemma-e4b",
        "base_url": "http://127.0.0.1:8081/v1",
        "temperature": 0.3,
        "top_p": 0.9,
        "max_tokens": 2048,
        "repeat_penalty": 1.1,
    },
    # Web Search -> Tavily key
    "search": "tavily",
    "search_api_key": FAKE_TAVILY_KEY,
    # Address book (Sepolia)
    "address_book": {"Alice": "0x" + "11" * 20, "Carol": "0x" + "33" * 20},
    "address_book_chain_id": SEPOLIA,
    # Per-Token Caps
    "policy_caps": {
        "ETH": {"per_request": "0.5", "per_recipient": "0.75"},
        "USDC": {"per_request": "300", "per_recipient": "400"},
    },
    "auto_approve_limit": {"ETH": "0.02", "USDC": "25"},
}

# The pickers and switches (sent after the setup is saved).
SAVE_DEFAULTS = {
    "v": 1,
    "type": "defaults",
    "rpc": "publicnode-sepolia",
    "model": "gemma-e4b",
    "cloud_model": "gemini-flash",
    "exchange": "sushiswap-v2-sepolia",
    "search": "duckduckgo",
    "rpc_verify": False,
    "preview": True,
    "reader": "cloud",
}


@pytest.mark.asyncio
async def test_every_setting_saves_over_the_bridge_and_survives_a_restart(settings_dir: Path) -> None:
    cfg = settings_dir

    # ---- 1. First run: unlock, press Save once (setup, then defaults). ----
    session1, srv1, bridge1 = _boot(cfg)
    bridge1.start()
    try:
        ws, hello = await _unlock(srv1, "setup")
        before = hello["cloud_setup"]
        assert before["network"]["mode"] == "tor"
        # Switch the planner away from whatever the shipped default is, so the save really changes it.
        target_planner = "local" if before["planner_mode"] == "cloud" else "cloud"

        await ws.send(json.dumps({**SAVE_SETUP, "planner_mode": target_planner}))
        saved = await _recv_until(ws, lambda m: m.get("type") == "setup_result", timeout=10)
        assert saved["ok"] is True, saved

        await ws.send(json.dumps(SAVE_DEFAULTS))
        remembered = await _recv_until(ws, lambda m: m.get("type") == "defaults_result")
        assert remembered["ok"] is True, remembered
        await ws.close()
    finally:
        bridge1.stop()

    # ---- 2. The files hold every value, and no secret is in the settings file. ----
    settings_text = (cfg / "app_settings.json").read_text(encoding="utf-8")
    data = json.loads(settings_text)
    assert FAKE_GEMINI_KEY not in settings_text and FAKE_TAVILY_KEY not in settings_text
    assert data["cloud_threshold"] == 8
    assert data["cloud_planner_ask"] is False
    assert data["ask_before_every_signing"] is True
    assert data["planner_mode"] == target_planner
    assert data["receipt_source"] == "public"
    assert data["network"]["mode"] == "direct" and data["network"]["own_ip_fallback"] == "never"
    gemma = next(o for o in data["model_options"] if o["id"] == "gemma-e4b")
    assert gemma["base_url"] == "http://127.0.0.1:8081/v1"
    assert gemma["temperature"] == 0.3 and gemma["top_p"] == 0.9
    assert gemma["max_tokens"] == 2048 and gemma["repeat_penalty"] == 1.1
    gemini = next(o for o in data["model_options"] if o["id"] == "gemini-flash")
    assert gemini["model"] == "gemini-flash-test-model" and gemini["timeout_seconds"] == 90
    assert data["rpc_default"] == "publicnode-sepolia"
    assert data["model_default"] == "gemma-e4b"
    assert data["cloud_model_default"] == "gemini-flash"
    assert data["exchange_default"] == "sushiswap-v2-sepolia"
    assert data["search_default"] == "duckduckgo"
    assert data["page_defaults"] == {"preview": True, "reader": "cloud", "rpc_verify": False}

    # FIX55: with a system keystore (the tests' in-memory one), keys and the PIN hash live there, not in
    # .env or a file; the restart below must load them back from it.
    from access_layer.app import secrets_store

    env_text = (cfg / ".env").read_text(encoding="utf-8") if (cfg / ".env").exists() else ""
    assert FAKE_TAVILY_KEY not in env_text and FAKE_GEMINI_KEY not in env_text
    assert secrets_store.get("TAVILY_API_KEY") == FAKE_TAVILY_KEY
    assert secrets_store.get("ACCESS_LAYER_LLM_API_KEY") == FAKE_GEMINI_KEY
    pin_file = cfg / ".pin.key"
    pin_hash = secrets_store.get(secrets_store.PIN_SECRET_NAME) or (
        pin_file.read_text(encoding="utf-8") if pin_file.exists() else ""
    )
    assert pin_hash.startswith("pbkdf2_sha256:200000:")
    assert TEST_PIN not in pin_hash and TEST_PIN not in env_text

    book = json.loads((cfg / "send_eth" / "address_book.sepolia.json").read_text(encoding="utf-8"))
    assert book == {"Alice": "0x" + "11" * 20, "Carol": "0x" + "33" * 20}
    policy = json.loads((cfg / "send_eth" / "policy.json").read_text(encoding="utf-8"))
    assert policy["caps"]["ETH"] == {"per_request": "0.5", "per_recipient": "0.75"}
    assert policy["caps"]["USDC"] == {"per_request": "300", "per_recipient": "400"}
    assert policy["auto_approve_limit"] == {"ETH": "0.02", "USDC": "25"}
    assert policy["permit_expiry_seconds"] == 600

    # ---- 3. Restart: a fresh app from the same files reports every value to the page. ----
    for name in KEY_ENVS:
        os.environ.pop(name, None)  # the restart must load the keys from .env itself
    set_custom_tokens([])
    session2, srv2, bridge2 = _boot(cfg)
    bridge2.start()
    try:
        ws2, hello2 = await _unlock(srv2, "existing")  # the PIN set in the first run still works
        cs = hello2["cloud_setup"]
        assert cs["cloud_threshold"] == 8
        assert cs["cloud_planner_ask"] is False
        assert cs["ask_before_every_signing"] is True
        assert cs["permit_expiry_seconds"] == 600
        assert cs["planner_mode"] == target_planner
        assert cs["receipt_source"] == "public"
        assert cs["network"]["mode"] == "direct" and cs["network"]["own_ip_fallback"] == "never"
        assert cs["policy_caps"]["ETH"] == {"per_request": "0.5", "per_recipient": "0.75"}
        assert cs["policy_caps"]["USDC"] == {"per_request": "300", "per_recipient": "400"}
        assert cs["auto_approve_limit"] == {"ETH": "0.02", "USDC": "25"}
        assert cs["address_books"][str(SEPOLIA)] == {"Alice": "0x" + "11" * 20, "Carol": "0x" + "33" * 20}
        assert cs["page_defaults"] == {"preview": True, "reader": "cloud", "rpc_verify": False}
        local = next(m for m in cs["local_models"] if m["id"] == "gemma-e4b")
        assert local["base_url"] == "http://127.0.0.1:8081/v1"
        assert local["temperature"] == 0.3 and local["top_p"] == 0.9
        assert local["max_tokens"] == 2048 and local["repeat_penalty"] == 1.1
        gem = next(m for m in cs["models"] if m["id"] == "gemini-flash")
        assert gem["model"] == "gemini-flash-test-model" and gem["timeout_seconds"] == 90
        assert gem["key_set"] is True  # the key came back from .env

        assert hello2["rpc_default"] == "publicnode-sepolia"
        assert hello2["model_default"] == "gemma-e4b"
        assert hello2["cloud_model_default"] == "gemini-flash"
        assert hello2["exchange_default"] == "sushiswap-v2-sepolia"
        assert hello2["search_default"] == "duckduckgo"
        tavily = next(o for o in hello2["search_options"] if o["id"] == "tavily")
        assert tavily["has_key"] is True
        await ws2.close()
    finally:
        bridge2.stop()


@pytest.mark.asyncio
async def test_a_rejected_save_changes_nothing(settings_dir: Path) -> None:
    """One bad value refuses the whole Save: no file changes, the page is told why."""
    cfg = settings_dir
    before_settings = (cfg / "app_settings.json").read_text(encoding="utf-8")
    before_policy = (cfg / "send_eth" / "policy.json").read_text(encoding="utf-8")
    _session, srv, bridge = _boot(cfg)
    bridge.start()
    try:
        ws, _hello = await _unlock(srv, "setup")
        bad = dict(SAVE_SETUP, cloud_threshold=0)
        await ws.send(json.dumps(bad))
        res = await _recv_until(ws, lambda m: m.get("type") == "setup_result")
        assert res["ok"] is False and "cloud_threshold" in res["message"]
        await ws.send(json.dumps({"v": 1, "type": "defaults", "rpc": "not-a-node"}))
        res2 = await _recv_until(ws, lambda m: m.get("type") == "defaults_result")
        assert res2["ok"] is False
        # A node whose API key is not set cannot become the default (the next start would fail).
        await ws.send(json.dumps({"v": 1, "type": "defaults", "rpc": "drpc-sepolia"}))
        res3 = await _recv_until(ws, lambda m: m.get("type") == "defaults_result")
        assert res3["ok"] is False and "DRPC_API_KEY" in res3["message"]
        await ws.close()
    finally:
        bridge.stop()
    assert (cfg / "app_settings.json").read_text(encoding="utf-8") == before_settings
    assert (cfg / "send_eth" / "policy.json").read_text(encoding="utf-8") == before_policy


def test_settings_page_has_one_save_and_the_chain_switch_in_providers() -> None:
    web = REPO / "web" / "src"
    app = (web / "App.tsx").read_text(encoding="utf-8")
    providers = app[app.index("providersSlot={") :]
    # Chain (Anvil / Sepolia) is the first card in Providers & Toolchain, and only there.
    assert app.count("<NetworkToggle") == 1
    assert providers.index("<NetworkToggle") < providers.index('sections={["execution"]}') < providers.index("<NetworkPanel")
    # No panel in Settings has its own save button any more; the footer Save is the only one.
    for name in ("SetupPanel", "LlamaCppPanel", "WebSearchPanel", "AddressBookPanel"):
        src = (web / "components" / f"{name}.tsx").read_text(encoding="utf-8")
        assert "onSave" not in src and "sendSetup" not in src, name
        assert "useImperativeHandle" in src, name
    assert app.count('className="btn btn-primary kibo-settings-save-btn"') == 1
    assert "handleSaveSettings(false)" in app


@pytest.mark.asyncio
async def test_reader_choice_persists_across_relogin_and_restart(settings_dir: Path) -> None:
    """FL-054: saving 'Read documents and web pages with: Cloud model' survives refresh/re-login and restart."""
    cfg = settings_dir
    _session1, srv1, bridge1 = _boot(cfg)
    bridge1.start()
    try:
        ws, _hello = await _unlock(srv1, "setup")
        await ws.send(json.dumps({"v": 1, "type": "defaults", "reader": "cloud"}))
        res = await _recv_until(ws, lambda m: m.get("type") == "defaults_result")
        assert res["ok"] is True, res
        await ws.close()

        # Simulate page refresh + PIN login against the same running app.
        ws_relogin, hello_relogin = await _unlock(srv1, "existing")
        assert hello_relogin["cloud_reader_available"] is True
        assert hello_relogin["cloud_setup"]["page_defaults"]["reader"] == "cloud"
        await ws_relogin.close()
    finally:
        bridge1.stop()

    # Simulate app restart from the saved settings file.
    _session2, srv2, bridge2 = _boot(cfg)
    bridge2.start()
    try:
        ws2, hello2 = await _unlock(srv2, "existing")
        assert hello2["cloud_reader_available"] is True
        assert hello2["cloud_setup"]["page_defaults"]["reader"] == "cloud"

        # Switching back to local also persists.
        await ws2.send(json.dumps({"v": 1, "type": "defaults", "reader": "local"}))
        res2 = await _recv_until(ws2, lambda m: m.get("type") == "defaults_result")
        assert res2["ok"] is True, res2
        await ws2.close()

        ws3, hello3 = await _unlock(srv2, "existing")
        assert hello3["cloud_setup"]["page_defaults"]["reader"] == "local"
        await ws3.close()
    finally:
        bridge2.stop()
