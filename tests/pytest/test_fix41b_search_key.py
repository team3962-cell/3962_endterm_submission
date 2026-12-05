"""FIX41B tests: paste and clear the Tavily search API key from the page.

The pasted key is saved like a model key: process environment plus the gitignored .env file.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
from pathlib import Path
from typing import Any

import pytest
from websockets.asyncio.client import connect

from access_layer.app.session import AppSession, load_settings
from access_layer.bridge.server import BridgePrompt, BridgeServer
from access_layer.core.contracts import SignRequest
from access_layer.core.errors import ModuleError
from access_layer.core.rpc import FakeRpc
from access_layer.dag import Node
from access_layer.front import PlanResult

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"


@pytest.fixture(autouse=True)
def _restore_tavily_env(monkeypatch: pytest.MonkeyPatch) -> None:
    # The session writes TAVILY_API_KEY into os.environ; setting it first makes monkeypatch
    # restore the original state after each test.
    monkeypatch.setenv("TAVILY_API_KEY", "placeholder")
    monkeypatch.delenv("TAVILY_API_KEY")


class _RecordingBridge:
    def __init__(self, prompts: list[BridgePrompt]) -> None:
        self._prompts = list(prompts)
        self.statuses: list[tuple[str, str, dict[str, Any] | None]] = []
        self.provider_options: dict[str, Any] = {}
        self.runtime_setup: dict[str, Any] = {}

    def set_cloud_reader_available(self, available: bool) -> None:
        pass

    def set_ask_before_every_signing(self, value: bool) -> None:
        pass

    def set_provider_options(self, **kwargs: Any) -> None:
        self.provider_options = dict(kwargs)

    def set_runtime_setup(self, **kwargs: Any) -> None:
        self.runtime_setup = dict(kwargs)

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def wait_connected(self, timeout: float = 60) -> str:
        return ACCOUNT

    def next_prompt(self, timeout: float | None = None) -> BridgePrompt:
        if not self._prompts:
            raise ModuleError("bridge", "stopped", "no more prompts")
        return self._prompts.pop(0)

    def begin_run(self, run_id: str, account: str | None = None, chain_id: int | None = None) -> None:
        pass

    def end_run(self, run_id: str) -> None:
        pass

    def forget_run(self, run_id: str) -> None:
        pass

    def cancel_reason(self, run_id: str) -> None:
        return None

    def send_status(self, run_id: str, phase: str, detail: dict[str, Any] | None = None) -> None:
        self.statuses.append((run_id, phase, detail))

    def ask_question(self, run_id: str, text: str, options: list[str]) -> str:
        return options[0]

    def ask_text(self, run_id: str, text: str) -> str:
        return ""

    def submit(self, run_id: str, node_id: str, sign_request: SignRequest) -> dict[str, Any]:
        return {"status": "success", "tx_hash": "0x" + "ab" * 32}


class _StubLlm:
    base_url = "http://127.0.0.1:8080/v1"
    model = "local-model"


def _make_rpc() -> FakeRpc:
    def _handler(method: str, params: list[Any]) -> Any:
        if method == "eth_chainId":
            return "0x1"
        if method == "eth_getBalance":
            return hex(5 * 10**18)
        return "0x0"

    return FakeRpc(_handler)


def _write_settings_files(tmp_path: Path, *, with_run_record_dir: bool = True) -> Path:
    ab = tmp_path / "address_book.json"
    ab.write_text(json.dumps({"Alice": "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"}), encoding="utf-8")
    pol = tmp_path / "policy.json"
    pol.write_text(
        json.dumps(
            {
                "caps": {"ETH": {"per_request": "10", "per_recipient": "50"}},
                "slippage_default_bps": 50,
                "slippage_max_bps": 100,
            }
        ),
        encoding="utf-8",
    )
    cfg: dict[str, Any] = {
        "rpc": "http://127.0.0.1:8545",
        "address_book": "address_book.json",
        "policy": "policy.json",
        "llm": {"base_url": "http://127.0.0.1:8080/v1", "model": "local-model"},
        "search_options": [
            {"id": "duckduckgo", "label": "DuckDuckGo (no key)", "kind": "duckduckgo"},
            {"id": "searxng-local", "label": "SearXNG (local)", "kind": "searxng", "url": "http://127.0.0.1:8888"},
            {"id": "tavily", "label": "Tavily (API key)", "kind": "tavily", "api_key_env": "TAVILY_API_KEY"},
        ],
        "search_default": "duckduckgo",
    }
    if with_run_record_dir:
        rec_dir = tmp_path / "run_records"
        rec_dir.mkdir(exist_ok=True)
        cfg["run_record_dir"] = str(rec_dir)
    sp = tmp_path / "app_settings.json"
    sp.write_text(json.dumps(cfg), encoding="utf-8")
    return sp


def _make_search_plan(query: str = "ethereum mainnet chain id") -> Any:
    call_str = f'websearch("{query}", "text")'

    def _planner(tagged: str, address_book: dict[str, str], llm: Any, choose: Any, **kwargs: Any) -> PlanResult:
        return PlanResult(
            nodes=[Node(id="n1", type="tool", call=call_str)],
            entries=[],
            answer="<output_1>",
            dag_text=f"n1: {call_str}",
        )

    return _planner


def _make_session(
    settings: Any,
    *,
    bridge: Any,
    settings_path: Path | None = None,
    planner: Any = None,
    env_path: Path | None = None,
) -> AppSession:
    return AppSession(
        bridge=bridge,
        tagger=lambda text, ab: (text, {}),
        planner=planner or _make_search_plan(),
        llm=_StubLlm(),
        rpc=_make_rpc(),
        address_book=settings.address_book,
        policy=settings.policy,
        secret_values=settings.all_secrets,
        rpc_options=settings.rpc_options,
        rpc_default=settings.rpc_default,
        model_options=settings.model_options,
        model_default=settings.model_default,
        cloud_model_default=settings.cloud_model_default,
        exchange_options=settings.exchange_options,
        exchange_default=settings.exchange_default,
        search_options=settings.search_options,
        search_default=settings.search_default,
        run_record_dir=settings.run_record_dir,
        settings_path=settings_path,
        env_path=env_path,
        extractor_factory=lambda *a, **kw: (lambda text, qt, q: "1"),
    )


def _fake_tavily_http_request(captured_headers: list[dict[str, str]]) -> Any:
    def _http_request(
        url: str,
        *,
        method: str = "GET",
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
        **kwargs: Any,
    ) -> str:
        captured_headers.append({k.lower(): v for k, v in (headers or {}).items()})
        return json.dumps(
            {
                "results": [
                    {
                        "title": "Ethereum Mainnet",
                        "url": "https://ethereum.org",
                        "content": "Ethereum mainnet chain id is 1.",
                    }
                ]
            }
        )

    return _http_request


# ---------------------------------------------------------------------------
# 1. Setup message sets pasted key -> hello updates & Tavily sends Bearer key
# ---------------------------------------------------------------------------

def test_setup_search_key_updates_hello_and_sends_bearer_header(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    captured_headers: list[dict[str, str]] = []
    monkeypatch.setattr(
        "access_layer.webfetch.search.http_request",
        _fake_tavily_http_request(captured_headers),
    )

    sp = _write_settings_files(tmp_path)
    settings = load_settings(sp)
    bridge = _RecordingBridge(
        [BridgePrompt(id="p1", text="what is ethereum mainnet chain id", account=ACCOUNT, chain_id=1, search="tavily")]
    )
    session = _make_session(settings, bridge=bridge, settings_path=sp)

    # Initially unavailable, has_key=False
    tavily_before = next(o for o in bridge.provider_options["search_options"] if o["id"] == "tavily")
    assert tavily_before["available"] is False
    assert tavily_before["has_key"] is False
    assert tavily_before["reason"] == "missing_api_key"

    pasted_key = "tvly-TEST-PASTED-KEY-987654"
    session.apply_page_setup({"search": "tavily", "search_api_key": f"  {pasted_key}  "})

    tavily_after = next(o for o in bridge.provider_options["search_options"] if o["id"] == "tavily")
    assert tavily_after["available"] is True
    assert tavily_after["has_key"] is True
    assert tavily_after.get("reason") is None

    # Verify wire hello on BridgeServer also carries has_key: true and available: true
    async def _wire_check() -> None:
        server = BridgeServer(
            port=0,
            search_options=bridge.provider_options["search_options"],
            search_default="duckduckgo",
        )
        server.set_setup_handler(session.apply_page_setup)
        orig_bridge = session.bridge
        session.bridge = server  # type: ignore[assignment]
        await server.start()
        port = server._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
        try:
            async with connect(
                f"ws://127.0.0.1:{port}/",
                origin="http://127.0.0.1:5173",
            ) as ws:
                await ws.send(
                    json.dumps({"v": 1, "type": "hello", "account": ACCOUNT, "chain_id": 1})
                )
                hello1 = json.loads(await ws.recv())
                tav_h1 = next(o for o in hello1["search_options"] if o["id"] == "tavily")
                assert tav_h1["available"] is True
                assert tav_h1["has_key"] is True

                # Also send setup over wire to set a new key and verify updated hello is pushed
                pasted_key_2 = "tvly-TEST-WIRE-KEY-112233"
                await ws.send(
                    json.dumps({"v": 1, "type": "setup", "search": "tavily", "search_api_key": pasted_key_2})
                )
                # Server pushes updated hello(s) and setup_result
                msgs: list[dict[str, Any]] = []
                for _ in range(5):
                    m = json.loads(await asyncio.wait_for(ws.recv(), timeout=5.0))
                    msgs.append(m)
                    if m["type"] == "setup_result":
                        break
                setup_res = next(m for m in msgs if m["type"] == "setup_result")
                assert setup_res["ok"] is True
                hello2 = [m for m in msgs if m["type"] == "hello"][-1]
                tav_h2 = next(o for o in hello2["search_options"] if o["id"] == "tavily")
                assert tav_h2["available"] is True
                assert tav_h2["has_key"] is True
                assert pasted_key_2 not in json.dumps(hello2)
        finally:
            session.bridge = orig_bridge
            await server.stop()

    asyncio.run(_wire_check())

    # Run a Tavily search and verify Authorization: Bearer <wire key>
    session.run_once()
    assert len(captured_headers) == 1
    assert captured_headers[0].get("authorization") == "Bearer tvly-TEST-WIRE-KEY-112233"


# ---------------------------------------------------------------------------
# 2. Key never appears in hello, bridge messages, logs, egress, run record, or settings file
# ---------------------------------------------------------------------------

def test_pasted_search_key_never_leaks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    secret = "tvly-TEST-TOP-SECRET-VALUE-XYZ"

    def _failing_http_request(*args: Any, **kwargs: Any) -> str:
        raise RuntimeError(f"upstream failed with header Bearer {secret}")

    monkeypatch.setattr("access_layer.webfetch.search.http_request", _failing_http_request)

    sp = _write_settings_files(tmp_path)
    settings = load_settings(sp)
    bridge = _RecordingBridge(
        [BridgePrompt(id="p1", text="what is eth chain id", account=ACCOUNT, chain_id=1, search="tavily")]
    )
    session = _make_session(settings, bridge=bridge, settings_path=sp)

    with caplog.at_level(logging.DEBUG):
        session.apply_page_setup({"search": "tavily", "search_api_key": secret})
        session.run_once()

    assert secret not in json.dumps(bridge.provider_options)
    assert secret not in json.dumps(bridge.runtime_setup)
    assert secret not in json.dumps(bridge.statuses)
    assert secret not in caplog.text
    assert secret not in sp.read_text(encoding="utf-8")

    rec_files = list((tmp_path / "run_records").glob("*.json"))
    assert len(rec_files) == 1
    assert secret not in rec_files[0].read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 3. Clear key removes it from the environment and .env -> missing_api_key
# ---------------------------------------------------------------------------

def test_clear_search_key_removes_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    monkeypatch.setenv("TAVILY_API_KEY", "tvly-TEST-ENV-START")
    env_file = tmp_path / ".env"
    sp = _write_settings_files(tmp_path)
    settings = load_settings(sp)
    bridge = _RecordingBridge([])
    session = _make_session(settings, bridge=bridge, settings_path=sp, env_path=env_file)

    from access_layer.app import secrets_store

    session.apply_page_setup({"search": "tavily", "search_api_key": "tvly-TEST-TEMP"})
    tav_set = next(o for o in bridge.provider_options["search_options"] if o["id"] == "tavily")
    assert tav_set["available"] is True
    assert tav_set["key_source"] == "saved"
    assert secrets_store.get("TAVILY_API_KEY") == "tvly-TEST-TEMP"
    assert not env_file.exists() or "tvly-TEST-TEMP" not in env_file.read_text(encoding="utf-8")

    session.apply_page_setup({"search": "tavily", "clear_search_api_key": True})
    tav_cleared = next(o for o in bridge.provider_options["search_options"] if o["id"] == "tavily")
    assert tav_cleared["available"] is False
    assert tav_cleared["has_key"] is False
    assert tav_cleared["reason"] == "missing_api_key"
    assert secrets_store.get("TAVILY_API_KEY") is None
    assert not env_file.exists() or "TAVILY_API_KEY" not in env_file.read_text(encoding="utf-8")
    assert "TAVILY_API_KEY" not in os.environ


# ---------------------------------------------------------------------------
# 3b. A pasted key survives a restart (written to .env, read back at start-up)
# ---------------------------------------------------------------------------

def test_pasted_search_key_survives_restart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    from access_layer.app.session import load_env_file

    monkeypatch.setenv("OTHER_KEY", "placeholder")
    monkeypatch.delenv("OTHER_KEY")
    env_file = tmp_path / ".env"
    env_file.write_text('OTHER_KEY="keep-me"\n', encoding="utf-8")
    sp = _write_settings_files(tmp_path)
    session = _make_session(load_settings(sp), bridge=_RecordingBridge([]), settings_path=sp, env_path=env_file)
    from access_layer.app import secrets_store

    session.apply_page_setup({"search": "tavily", "search_api_key": "tvly-TEST-PERSIST-1"})

    text = env_file.read_text(encoding="utf-8")
    assert secrets_store.get("TAVILY_API_KEY") == "tvly-TEST-PERSIST-1"
    assert "tvly-TEST-PERSIST-1" not in text
    assert 'OTHER_KEY="keep-me"' in text
    assert "tvly-TEST-PERSIST-1" not in sp.read_text(encoding="utf-8")

    # "Restart": a fresh process has no TAVILY_API_KEY in os.environ; load_settings reads the keystore.
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    load_env_file(env_file)
    bridge2 = _RecordingBridge([])
    _make_session(load_settings(sp), bridge=bridge2, settings_path=sp, env_path=env_file)
    tav = next(o for o in bridge2.provider_options["search_options"] if o["id"] == "tavily")
    assert tav["available"] is True
    assert tav["has_key"] is True
    assert tav["key_source"] == "keystore"  # FIX55: a saved key lives in the keystore


# ---------------------------------------------------------------------------
# 4. Invalid setup inputs -> bad_setup
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "payload",
    [
        {"search": "duckduckgo", "search_api_key": "tvly-TEST-1"},
        {"search": "searxng-local", "search_api_key": "tvly-TEST-1"},
        {"search": "unknown-id", "search_api_key": "tvly-TEST-1"},
        {"search_api_key": "tvly-TEST-1"},
        {"clear_search_api_key": True},
        {"search": "duckduckgo", "clear_search_api_key": True},
        {"search": "tavily", "search_api_key": "line1\nline2"},
        {"search": "tavily", "search_api_key": "line1\rline2"},
        {"search": "tavily", "search_api_key": "bad\x00key"},
        {"search": "tavily", "search_api_key": "   "},
        {"search": "tavily", "search_api_key": 12345},
        {"search": "tavily", "search_api_key": ["tvly-TEST"]},
        {"search": "tavily", "search_api_key": "x" * 4097},
    ],
)
def test_invalid_search_key_setup_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, payload: dict[str, Any]
) -> None:
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    sp = _write_settings_files(tmp_path)
    settings = load_settings(sp)
    bridge = _RecordingBridge([])
    session = _make_session(settings, bridge=bridge, settings_path=sp)

    with pytest.raises(ModuleError) as exc_info:
        session.apply_page_setup(payload)
    assert exc_info.value.code == "bad_setup"


# ---------------------------------------------------------------------------
# 5. Pasted key overrides env var
# ---------------------------------------------------------------------------

def test_pasted_key_overrides_env_var(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_key = "tvly-TEST-ENV-111"
    pasted_key = "tvly-TEST-PASTED-222"
    monkeypatch.setenv("TAVILY_API_KEY", env_key)
    captured_headers: list[dict[str, str]] = []
    monkeypatch.setattr(
        "access_layer.webfetch.search.http_request",
        _fake_tavily_http_request(captured_headers),
    )

    sp = _write_settings_files(tmp_path)
    settings = load_settings(sp)
    bridge = _RecordingBridge(
        [BridgePrompt(id="p1", text="what is ethereum mainnet chain id", account=ACCOUNT, chain_id=1, search="tavily")]
    )
    session = _make_session(settings, bridge=bridge, settings_path=sp)

    session.apply_page_setup({"search": "tavily", "search_api_key": pasted_key})
    session.run_once()
    assert len(captured_headers) == 1
    assert captured_headers[0].get("authorization") == f"Bearer {pasted_key}"
