"""Tests for Settings -> Tools: UI wiring, WebSocket persistence, prompt filtering, and enforcement."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import subprocess
from typing import Any, Callable

import pytest
from websockets.asyncio.client import connect

from access_layer.app import AppSession
from access_layer.app.session import _TOOL_EXPLANATIONS, load_env_file, load_settings
from access_layer.bridge import BridgeServer, BridgeSession
from access_layer.core import FakeRpc, PolicyConfig
from access_layer.core.tokens import set_custom_tokens, set_listed_builtins
from access_layer.front import plan, tag_request
from access_layer.front.planner import prompt_without_tools
from access_layer.tools import TOOLS

REPO = (Path(__file__).resolve().parents[2] / "source")
ORIGIN = "http://127.0.0.1:5173"
ADDR = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
BOB = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
SEPOLIA = 11155111
TEST_PIN = "135790"


def _shipped(rel: str) -> str:
    res = subprocess.run(["git", "show", f"HEAD:source/examples/{rel}"], capture_output=True, text=True, cwd=REPO)
    if res.returncode == 0:
        return res.stdout
    return (REPO / "examples" / rel).read_text(encoding="utf-8")


@pytest.fixture()
def settings_dir(tmp_path: Path) -> Path:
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


async def _recv_until(ws: Any, pred: Callable[[dict[str, Any]], bool], timeout: float = 5.0) -> dict[str, Any]:
    async def _loop() -> dict[str, Any]:
        while True:
            msg = json.loads(await ws.recv())
            if pred(msg):
                return msg

    return await asyncio.wait_for(_loop(), timeout)


async def _send_setup_and_wait(
    ws: Any,
    payload: dict[str, Any],
    timeout: float = 5.0,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    await ws.send(json.dumps(payload))
    latest_hello: dict[str, Any] | None = None

    async def _loop() -> dict[str, Any]:
        nonlocal latest_hello
        while True:
            msg = json.loads(await ws.recv())
            if msg.get("type") == "hello" and "cloud_setup" in msg:
                latest_hello = msg
            elif msg.get("type") == "setup_result":
                return msg

    saved = await asyncio.wait_for(_loop(), timeout)
    return saved, latest_hello


async def _unlock(srv: BridgeServer, mode: str) -> tuple[Any, dict[str, Any]]:
    ws = await connect(f"ws://127.0.0.1:{srv.port}", origin=ORIGIN)
    await ws.send(json.dumps({"v": 1, "type": "hello", "address": ADDR, "chainId": SEPOLIA, "wallet": "Fake"}))
    await _recv_until(ws, lambda m: m.get("type") == "hello")
    await ws.send(json.dumps({"v": 1, "type": "pin_auth", "mode": mode, "pin": TEST_PIN}))
    result = await _recv_until(ws, lambda m: m.get("type") == "pin_result")
    assert result["ok"] is True, result
    hello = await _recv_until(ws, lambda m: m.get("type") == "hello" and "cloud_setup" in m)
    return ws, hello


def _boot(
    cfg: Path,
    *,
    planner: Any = None,
) -> tuple[AppSession, BridgeServer, BridgeSession]:
    load_env_file(cfg / ".env")
    settings = load_settings(cfg / "app_settings.json")
    srv = BridgeServer(port=0, pin_required=True)
    bridge = BridgeSession(srv, timeout=5)
    rpc_clients = {o.id: _chain_rpc(o.chain_id or 31337) for o in settings.rpc_options}
    session = AppSession(
        bridge=bridge,
        tagger=lambda text, book: tag_request(text, book),
        planner=planner if planner is not None else (lambda *a, **k: None),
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


def test_prompt_without_tools_and_plan_filtering() -> None:
    base = (REPO / "prompts" / "one_model.txt").read_text(encoding="utf-8")
    assert prompt_without_tools(base, ()) == base

    for tool_name in TOOLS.names():
        row_prefix = f"  {tool_name}("
        assert any(ln.startswith(row_prefix) for ln in base.splitlines()), f"missing tool row for {tool_name}"
        filtered_one = prompt_without_tools(base, {tool_name})
        assert not any(ln.startswith(row_prefix) for ln in filtered_one.splitlines()), tool_name

    filtered = prompt_without_tools(base, {"swap", "permit"})
    lines = filtered.splitlines()
    assert not any(ln.startswith("  swap(") for ln in lines)
    assert not any(ln.startswith("  permit(") for ln in lines)
    assert any(ln.startswith("  swap_and_send(") for ln in lines)
    assert any(ln.startswith("  send(") for ln in lines)
    assert "Turned off by the user in Settings -> Tools" in filtered
    assert filtered.index("Turned off by the user in Settings -> Tools") < filtered.index(
        "Argument sources and constraints:"
    )

    seen_prompts: list[str] = []

    def fake_llm(messages: list[dict[str, str]]) -> str:
        seen_prompts.append(messages[0]["content"])
        return (
            "action: dag\n"
            'thought: "Send 0.1 ETH to Bob."\n'
            "nodes:\n"
            '  - {id: n1, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}\n'
        )

    tagged = tag_request(f"send 0.1 ETH to {BOB}", {})
    res = plan(tagged, {}, fake_llm, choose=lambda q, opts: None, disabled_tools={"swap"})
    assert len(res.nodes) == 1
    assert len(seen_prompts) == 1
    assert not any(ln.startswith("  swap(") for ln in seen_prompts[0].splitlines())
    assert any(ln.startswith("  send(") for ln in seen_prompts[0].splitlines())
    assert "Turned off by the user in Settings -> Tools" in seen_prompts[0]


@pytest.mark.asyncio
async def test_tools_settings_save_persist_and_enforce(settings_dir: Path) -> None:
    cfg = settings_dir
    seen_disabled: list[Any] = []

    def fake_planner(tagged: Any, book: dict[str, str], llm: Any, choose: Any, **kwargs: Any) -> Any:
        seen_disabled.append(kwargs.get("disabled_tools"))
        return plan(
            tagged,
            book,
            lambda _msgs: (
                "action: dag\n"
                'thought: "Swap ETH for USDC."\n'
                "nodes:\n"
                '  - {id: n1, type: tool, call: "swap(<currency_1>, <currency_2>, <amount_1>)", parents: []}\n'
            ),
            choose,
            disabled_tools=kwargs.get("disabled_tools", ()),
        )

    session1, srv1, bridge1 = _boot(cfg, planner=fake_planner)
    bridge1.start()
    try:
        ws, hello = await _unlock(srv1, "setup")
        tools_payload = hello["cloud_setup"]["tools"]
        assert [t["name"] for t in tools_payload] == TOOLS.names()
        for t in tools_payload:
            assert set(t) == {"name", "kind", "description", "enabled"}
            assert isinstance(t["description"], str) and t["description"]
            assert "policy.permit_expiry_seconds" not in t["description"]
            assert "Permit2.approve(" not in t["description"]
            assert t["enabled"] is True

        reduced = sorted(t for t in TOOLS.names() if t not in ("swap", "websearch"))
        saved, hello_after = await _send_setup_and_wait(
            ws,
            {
                "v": 1,
                "type": "setup",
                "cloud_threshold": 5,
                "cloud_planner_ask": True,
                "allow_remote_extractor": False,
                "ask_before_every_signing": False,
                "enabled_tools": reduced,
            },
        )
        assert saved["ok"] is True, saved
        if hello_after is None:
            hello_after = await _recv_until(ws, lambda m: m.get("type") == "hello" and "cloud_setup" in m)
        by_name = {t["name"]: t for t in hello_after["cloud_setup"]["tools"]}
        assert by_name["swap"]["enabled"] is False
        assert by_name["websearch"]["enabled"] is False
        assert by_name["send"]["enabled"] is True
        assert session1.policy.enabled_tools == set(reduced)

        pol_disk = json.loads((cfg / "send_eth" / "policy.json").read_text(encoding="utf-8"))
        assert pol_disk["enabled_tools"] == reduced

        # Running a prompt forwards disabled_tools to planner AND check_dag still refuses swap with tool_disabled.
        run_task = asyncio.create_task(asyncio.to_thread(session1.run_once, 5))
        await ws.send(
            json.dumps(
                {
                    "v": 1,
                    "type": "prompt",
                    "id": "p-swap",
                    "text": "swap 0.1 ETH for USDC",
                    "rpc": "publicnode-sepolia",
                    "rpc_verify": False,
                }
            )
        )
        err_msg = await _recv_until(ws, lambda m: m.get("type") == "status" and m.get("phase") == "error")
        await run_task
        assert err_msg["detail"]["code"] == "tool_disabled"
        assert seen_disabled == [frozenset({"swap", "websearch"})]
        await ws.close()
    finally:
        bridge1.stop()

    # Restart from saved files: disabled state survives.
    session2, srv2, bridge2 = _boot(cfg)
    bridge2.start()
    try:
        ws2, hello2 = await _unlock(srv2, "existing")
        by_name2 = {t["name"]: t for t in hello2["cloud_setup"]["tools"]}
        assert by_name2["swap"]["enabled"] is False
        assert by_name2["websearch"]["enabled"] is False
        assert by_name2["send"]["enabled"] is True
        assert session2.policy.enabled_tools == set(reduced)

        # Enabling all tools resets policy.enabled_tools to None and removes enabled_tools from policy.json.
        saved2, hello_all = await _send_setup_and_wait(
            ws2,
            {
                "v": 1,
                "type": "setup",
                "cloud_threshold": 5,
                "cloud_planner_ask": True,
                "allow_remote_extractor": False,
                "ask_before_every_signing": False,
                "enabled_tools": TOOLS.names(),
            },
        )
        assert saved2["ok"] is True, saved2
        if hello_all is None:
            hello_all = await _recv_until(ws2, lambda m: m.get("type") == "hello" and "cloud_setup" in m)
        assert all(t["enabled"] is True for t in hello_all["cloud_setup"]["tools"])
        assert session2.policy.enabled_tools is None

        pol_disk_all = json.loads((cfg / "send_eth" / "policy.json").read_text(encoding="utf-8"))
        assert "enabled_tools" not in pol_disk_all
        await ws2.close()
    finally:
        bridge2.stop()


@pytest.mark.asyncio
async def test_tools_settings_validation_and_inline_policy_creation(tmp_path: Path) -> None:
    settings_path = tmp_path / "app_settings.json"
    env_path = tmp_path / ".env"
    settings_path.write_text(json.dumps({"cloud_threshold": 5}), encoding="utf-8")
    env_path.write_text("", encoding="utf-8")

    srv = BridgeServer(port=0, pin_required=True)
    bridge = BridgeSession(srv, timeout=5)
    session = AppSession(
        bridge=bridge,
        tagger=lambda text, book: tag_request(text, book),
        planner=lambda *a, **k: None,
        llm=lambda msgs: "",
        rpc=_chain_rpc(SEPOLIA),
        address_book={},
        policy=PolicyConfig(caps={"ETH": {"per_request": "1", "per_recipient": "1"}}),
        settings_path=str(settings_path),
        env_path=str(env_path),
    )
    bridge.start()
    try:
        ws, _hello = await _unlock(srv, "setup")

        for bad_val in (["not_a_tool"], "swap"):
            await ws.send(
                json.dumps(
                    {
                        "v": 1,
                        "type": "setup",
                        "cloud_threshold": 5,
                        "cloud_planner_ask": True,
                        "allow_remote_extractor": False,
                        "ask_before_every_signing": False,
                        "enabled_tools": bad_val,
                    }
                )
            )
            rej = await _recv_until(ws, lambda m: m.get("type") == "setup_result")
            assert rej["ok"] is False
            assert session.policy.enabled_tools is None

        reduced = sorted(t for t in TOOLS.names() if t != "swap")
        await ws.send(
            json.dumps(
                {
                    "v": 1,
                    "type": "setup",
                    "cloud_threshold": 5,
                    "cloud_planner_ask": True,
                    "allow_remote_extractor": False,
                    "ask_before_every_signing": False,
                    "enabled_tools": reduced,
                }
            )
        )
        ok_res = await _recv_until(ws, lambda m: m.get("type") == "setup_result")
        assert ok_res["ok"] is True, ok_res
        disk = json.loads(settings_path.read_text(encoding="utf-8"))
        assert disk["policy"]["enabled_tools"] == reduced
        await ws.close()
    finally:
        bridge.stop()


def test_tools_tab_frontend_wiring() -> None:
    assert set(TOOLS.names()) <= set(_TOOL_EXPLANATIONS)
    web = REPO / "web" / "src"
    tools_panel = (web / "components" / "ToolsPanel.tsx").read_text(encoding="utf-8")
    assert "useImperativeHandle" in tools_panel
    assert "onSave" not in tools_panel and "sendSetup" not in tools_panel
    assert 'role="radiogroup"' in tools_panel and 'role="radio"' in tools_panel and "aria-expanded" in tools_panel
    assert "tool.args" not in tools_panel and "Arguments:" not in tools_panel

    sc = (web / "components" / "SettingsCenter.tsx").read_text(encoding="utf-8")
    assert '"tools"' in sc and "toolsSlot" in sc

    app = (web / "App.tsx").read_text(encoding="utf-8")
    assert "toolsSectionRef" in app
    assert app.count("toolsSectionRef") >= 5
    assert "toolsSlot={toolsElement}" in app
