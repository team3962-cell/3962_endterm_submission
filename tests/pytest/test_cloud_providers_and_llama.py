"""Cloud providers (OpenAI, Grok, Anthropic), OA chat model choice, and the llama.cpp settings panel.

No real model or provider is contacted: model calls are captured in memory, and /props is served
by a throwaway HTTP server on 127.0.0.1. Keys are fake.
"""
from __future__ import annotations

import http.server
import json
import threading
from pathlib import Path
from typing import Any

import pytest

from access_layer.app.session import (
    CLOUD_PROVIDERS,
    AppSession,
    _read_llama_context_size,
    load_settings,
)
from access_layer.core.errors import ModuleError
from access_layer.core.rpc import FakeRpc
from access_layer.front import llm as llm_mod
from access_layer.front.llm import default_temperature, make_llm

REPO_ROOT = (Path(__file__).resolve().parents[2] / "source")


# ---------- request capture for make_llm ----------


class _FakeResp:
    status = 200

    def __enter__(self) -> "_FakeResp":
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def read(self) -> bytes:
        return json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()


class _Capture:
    def __init__(self) -> None:
        self.bodies: list[dict[str, Any]] = []
        self.urls: list[str] = []
        self.auth: list[str | None] = []

    def open(self, req: Any, timeout: float) -> _FakeResp:
        self.urls.append(req.full_url)
        self.auth.append(req.get_header("Authorization"))
        self.bodies.append(json.loads(req.data.decode()))
        return _FakeResp()


@pytest.fixture
def capture(monkeypatch: pytest.MonkeyPatch) -> _Capture:
    cap = _Capture()
    monkeypatch.setattr(llm_mod, "_NO_REDIRECT_OPENER", cap)
    return cap


MSGS = [{"role": "user", "content": "hi"}]


@pytest.mark.parametrize(
    "base_url, model, expected",
    [
        ("https://api.anthropic.com/v1", "claude-opus-5-5", None),
        ("https://api.openai.com/v1", "gpt-5.4-mini", None),
        ("https://api.x.ai/v1", "grok-4.3", None),
        ("https://generativelanguage.googleapis.com/v1beta/openai", "gemini-flash-latest", 0.0),
        ("http://127.0.0.1:8080/v1", "local-model", 0.0),
        ("https://openrouter.ai/api/v1", "anthropic/claude-opus-5.5", None),
        ("https://openrouter.ai/api/v1", "openai/gpt-5.4-mini", None),
        ("https://openrouter.ai/api/v1", "x-ai/grok-4.3", None),
        ("https://openrouter.ai/api/v1", "google/gemini-2.5-flash", 0.0),
    ],
)
def test_default_temperature_per_provider(base_url: str, model: str, expected: float | None) -> None:
    assert default_temperature(base_url, model) == expected


def test_anthropic_request_omits_temperature_and_uses_bearer(capture: _Capture) -> None:
    call = make_llm("https://api.anthropic.com/v1", "claude-opus-5-5", "sk-ant-test", temperature=None)
    assert call(MSGS) == "ok"
    assert capture.urls == ["https://api.anthropic.com/v1/chat/completions"]
    assert capture.auth == ["Bearer sk-ant-test"]
    assert "temperature" not in capture.bodies[0]


def test_default_call_keeps_temperature_zero(capture: _Capture) -> None:
    make_llm("http://127.0.0.1:8080/v1", "local-model", None)(MSGS)
    assert capture.bodies[0]["temperature"] == 0


def test_sampling_fields_are_sent_and_checked(capture: _Capture) -> None:
    call = make_llm(
        "http://127.0.0.1:8080/v1",
        "local-model",
        None,
        temperature=0.2,
        sampling={"top_p": 0.9, "max_tokens": 512, "repeat_penalty": 1.1},
    )
    call(MSGS)
    body = capture.bodies[0]
    assert body["temperature"] == 0.2 and body["top_p"] == 0.9
    assert body["max_tokens"] == 512 and body["repeat_penalty"] == 1.1
    for bad in ({"top_p": 2}, {"max_tokens": 1.5}, {"seed": 1}, {"repeat_penalty": -1}):
        with pytest.raises(ModuleError) as e:
            make_llm("http://127.0.0.1:8080/v1", "m", None, sampling=bad)
        assert e.value.code == "bad_config"
    with pytest.raises(ModuleError):
        make_llm("http://127.0.0.1:8080/v1", "m", None, temperature=3)


# ---------- settings files ----------


def test_example_settings_list_the_new_providers() -> None:
    s = load_settings(REPO_ROOT / "examples" / "app_settings.json")
    by_id = {o.id: o for o in s.model_options}
    assert by_id["anthropic-claude"].api_key_env == "ACCESS_LAYER_ANTHROPIC_API_KEY"
    assert by_id["openai"].api_key_env == "ACCESS_LAYER_OPENAI_API_KEY"
    assert by_id["xai-grok"].api_key_env == "ACCESS_LAYER_XAI_API_KEY"
    assert by_id["anthropic-claude"].effective_temperature() is None
    assert by_id["gemini-flash"].effective_temperature() == 0.0
    # Each provider keeps its own key variable, so adding one never overwrites another.
    envs = [p["api_key_env"] for p in CLOUD_PROVIDERS.values()]
    assert len(envs) == len(set(envs))


def _write_settings(tmp_path: Path, model_options: list[dict[str, Any]]) -> Path:
    (tmp_path / "address_book.json").write_text(json.dumps({"Alice": "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"}))
    (tmp_path / "policy.json").write_text(json.dumps({"caps": {"ETH": {"per_request": "1", "per_recipient": "1"}}}))
    cfg = {
        "rpc": "http://127.0.0.1:8545",
        "address_book": "address_book.json",
        "policy": "policy.json",
        "model_options": model_options,
        "model_default": model_options[0]["id"],
    }
    sp = tmp_path / "app_settings.json"
    sp.write_text(json.dumps(cfg))
    return sp


LOCAL = {"id": "gemma", "label": "Gemma (local)", "kind": "local", "base_url": "http://127.0.0.1:8080/v1", "model": "local-model"}


def test_settings_accept_and_check_sampling_fields(tmp_path: Path) -> None:
    sp = _write_settings(tmp_path, [{**LOCAL, "temperature": 0.3, "top_p": 0.9, "max_tokens": 256, "repeat_penalty": 1.1}])
    opt = load_settings(sp).model_options[0]
    assert opt.effective_temperature() == 0.3
    assert opt.sampling() == {"top_p": 0.9, "max_tokens": 256, "repeat_penalty": 1.1}
    sp = _write_settings(tmp_path, [{**LOCAL, "top_p": 5}])
    with pytest.raises(ModuleError) as e:
        load_settings(sp)
    assert e.value.code == "bad_settings"


# ---------- page setup ----------


class _Bridge:
    def __init__(self) -> None:
        self.runtime_setup: dict[str, Any] = {}
        self.provider_options: dict[str, Any] = {}

    def set_cloud_reader_available(self, available: bool) -> None:
        pass

    def set_ask_before_every_signing(self, value: bool) -> None:
        pass

    def set_provider_options(self, **kwargs: Any) -> None:
        self.provider_options = dict(kwargs)

    def set_runtime_setup(self, **kwargs: Any) -> None:
        self.runtime_setup = dict(kwargs)


def _session(tmp_path: Path, model_options: list[dict[str, Any]]) -> tuple[AppSession, Path]:
    sp = _write_settings(tmp_path, model_options)
    settings = load_settings(sp)
    session = AppSession(
        bridge=_Bridge(),
        tagger=lambda text, ab: (text, {}),
        planner=lambda *a, **k: None,
        llm=make_llm("http://127.0.0.1:8080/v1", "local-model", None),
        rpc=FakeRpc(lambda m, p: "0x1"),
        address_book=settings.address_book,
        policy=settings.policy,
        model_options=settings.model_options,
        model_default=settings.model_default,
        cloud_model_default=settings.cloud_model_default,
        settings_path=str(sp),
        env_path=str(tmp_path / ".env"),
    )
    return session, sp


BASE = {"cloud_threshold": 10}


def test_add_anthropic_from_the_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture: _Capture) -> None:
    monkeypatch.delenv("ACCESS_LAYER_ANTHROPIC_API_KEY", raising=False)
    session, sp = _session(tmp_path, [LOCAL])
    preset = CLOUD_PROVIDERS["anthropic"]
    note = session.apply_page_setup(
        {
            **BASE,
            "cloud_model": "anthropic-claude",
            "provider": "anthropic",
            "model": preset["model"],
            "base_url": preset["base_url"],
            "api_key": "sk-ant-fake",
        }
    )
    assert note == "Settings saved."
    opt = session._model_by_id["anthropic-claude"]
    assert opt.kind == "cloud" and opt.api_key_env == "ACCESS_LAYER_ANTHROPIC_API_KEY"
    assert opt.label == "Anthropic Claude: claude-opus-5-5 (cloud)"
    # The key goes to its own entry in the OS keystore, never into the settings file or .env.
    from access_layer.app import secrets_store

    assert secrets_store.get("ACCESS_LAYER_ANTHROPIC_API_KEY") == "sk-ant-fake"
    assert not (tmp_path / ".env").exists() or "sk-ant-fake" not in (tmp_path / ".env").read_text(encoding="utf-8")
    assert "sk-ant-fake" not in sp.read_text(encoding="utf-8")
    # The client leaves temperature out for Claude.
    session._llm_clients["anthropic-claude"](MSGS)
    assert "temperature" not in capture.bodies[-1]
    assert capture.urls[-1] == "https://api.anthropic.com/v1/chat/completions"


def test_unknown_provider_refused(tmp_path: Path) -> None:
    session, _ = _session(tmp_path, [LOCAL])
    with pytest.raises(ModuleError) as e:
        session.apply_page_setup(
            {**BASE, "cloud_model": "other", "provider": "nope", "model": "m", "base_url": "https://example.com/v1", "api_key": "k"}
        )
    assert e.value.code == "bad_setup"


def test_oa_takes_any_offered_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session, sp = _session(tmp_path, [LOCAL])
    redeemed: list[tuple[str, str]] = []
    from types import SimpleNamespace

    def fake_redeem(code: str, env: str, model_id: str | None = None) -> tuple[Path, Any]:
        redeemed.append((code, model_id))
        out = tmp_path / "tickets.json"
        # Same shape as the real method: (tickets file, redeem result).
        return out, SimpleNamespace(out_path=out, already_redeemed=False)

    monkeypatch.setattr(session, "_redeem_oa_ticket_code", fake_redeem)
    session.apply_page_setup(
        {
            **BASE,
            "cloud_model": "zkapi-anthropic-claude-haiku-5-5",
            "model": "anthropic/claude-haiku-5.5",
            "base_url": "https://openrouter.ai/api/v1",
            "ticket_code": "FAKE-TICKET",
        }
    )
    opt = session._model_by_id["zkapi-anthropic-claude-haiku-5-5"]
    assert opt.kind == "oa" and opt.model == "anthropic/claude-haiku-5.5"
    assert opt.label == "anthropic/claude-haiku-5.5 via OA chat (Open Anonymity)"
    assert opt.effective_temperature() is None
    assert redeemed == [("FAKE-TICKET", "zkapi-anthropic-claude-haiku-5-5")]
    # Changing the model later updates the label too.
    session.apply_page_setup({**BASE, "cloud_model": opt.id, "model": "x-ai/grok-4.3"})
    assert session._model_by_id[opt.id].label == "x-ai/grok-4.3 via OA chat (Open Anonymity)"


def test_llama_settings_reach_the_backend_and_file(tmp_path: Path, capture: _Capture) -> None:
    session, sp = _session(tmp_path, [LOCAL])
    session.apply_page_setup(
        {
            **BASE,
            "local_model": {
                "id": "gemma",
                "base_url": "http://127.0.0.1:8081/v1",
                "temperature": 0.4,
                "top_p": 0.8,
                "max_tokens": 300,
                "repeat_penalty": 1.2,
            },
        }
    )
    opt = session._model_by_id["gemma"]
    assert opt.base_url == "http://127.0.0.1:8081/v1"
    session._get_llm_client(opt)(MSGS)
    body = capture.bodies[-1]
    assert capture.urls[-1] == "http://127.0.0.1:8081/v1/chat/completions"
    assert (body["temperature"], body["top_p"], body["max_tokens"], body["repeat_penalty"]) == (0.4, 0.8, 300, 1.2)
    saved = json.loads(sp.read_text(encoding="utf-8"))["model_options"][0]
    assert saved["temperature"] == 0.4 and saved["max_tokens"] == 300 and saved["base_url"].endswith(":8081/v1")
    # The settings file still loads.
    assert load_settings(sp).model_options[0].top_p == 0.8
    # Clearing a number goes back to the default.
    session.apply_page_setup({**BASE, "local_model": {"id": "gemma", "temperature": None, "top_p": None}})
    assert session._model_by_id["gemma"].effective_temperature() == 0.0
    assert "temperature" not in json.loads(sp.read_text(encoding="utf-8"))["model_options"][0]


@pytest.mark.parametrize(
    "local_model",
    [
        {"id": "gemma", "base_url": "https://evil.example.com/v1"},
        {"id": "gemma", "base_url": "http://10.0.0.5:8080/v1"},
        {"id": "gemma", "top_p": 3},
        {"id": "gemma", "n_ctx": 4096},
        {"id": "missing"},
    ],
)
def test_llama_settings_refused(tmp_path: Path, local_model: dict[str, Any]) -> None:
    session, _ = _session(tmp_path, [LOCAL])
    with pytest.raises(ModuleError) as e:
        session.apply_page_setup({**BASE, "local_model": local_model})
    assert e.value.code == "bad_setup"


def test_context_size_read_from_llama_props() -> None:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            body = json.dumps({"default_generation_settings": {"n_ctx": 16384}}).encode()
            self.send_response(200 if self.path == "/props" else 404)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: Any) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        assert _read_llama_context_size(f"http://127.0.0.1:{port}/v1") == 16384
    finally:
        server.shutdown()
    # Never asks another computer; unknown when nothing is listening.
    assert _read_llama_context_size("https://api.openai.com/v1") is None
    assert _read_llama_context_size(f"http://127.0.0.1:{port}/v1") is None


# ---------- reasoning effort (Normal API) ----------


def test_reasoning_effort_is_sent_and_checked(capture: _Capture) -> None:
    make_llm("https://api.openai.com/v1", "gpt-6.1-terra", "sk-x", temperature=None, reasoning_effort="high")(MSGS)
    assert capture.bodies[0]["reasoning_effort"] == "high"
    make_llm("https://api.openai.com/v1", "gpt-6.1-terra", "sk-x", temperature=None)(MSGS)
    assert "reasoning_effort" not in capture.bodies[1]
    with pytest.raises(ModuleError):
        make_llm("https://api.openai.com/v1", "m", "k", reasoning_effort="turbo")


@pytest.mark.parametrize(
    "provider, model, expected",
    [
        ("gemini", "gemini-4-neon", ["low", "medium", "high", "xhigh"]),
        ("gemini", "gemini-4-argon", ["low", "medium", "high"]),
        # Google rejects minimal on gemini-3.8-flash with HTTP 400 (seen 4 Dec); other 3.x Flash models keep it.
        ("gemini", "gemini-3.8-flash", ["low", "medium", "high"]),
        ("gemini", "gemini-3-flash-preview", ["minimal", "low", "medium", "high"]),
        ("openai", "gpt-6.1-sol", ["low", "medium", "high", "xhigh", "max"]),
        ("openai", "gpt-6.2-astra", ["minimal", "low", "medium", "high", "xhigh", "max"]),
        ("openai", "gpt-oss-120b", ["low", "medium", "high"]),
        ("xai", "grok-4.7", ["low", "medium", "high", "xhigh"]),
        ("xai", "grok-4.3", ["none", "low", "medium"]),
        ("xai", "grok-4.20-0309-reasoning", []),
        ("anthropic", "claude-sonnet-5-5", []),
    ],
)
def test_effort_levels_per_model(provider: str, model: str, expected: list[str]) -> None:
    from access_layer.app.model_directory import effort_levels

    assert effort_levels(provider, model) == expected


def test_page_sets_effort_and_it_is_saved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture: _Capture) -> None:
    monkeypatch.delenv("ACCESS_LAYER_XAI_API_KEY", raising=False)
    session, sp = _session(tmp_path, [LOCAL])
    add = {**BASE, "cloud_model": "xai-grok", "provider": "xai", "model": "grok-4.7", "base_url": "https://api.x.ai/v1", "api_key": "xai-fake"}
    session.apply_page_setup({**add, "reasoning_effort": "xhigh"})
    assert session._model_by_id["xai-grok"].reasoning_effort == "xhigh"
    session._llm_clients["xai-grok"](MSGS)
    assert capture.bodies[-1]["reasoning_effort"] == "xhigh"
    saved = {o["id"]: o for o in json.loads(sp.read_text(encoding="utf-8"))["model_options"]}
    assert saved["xai-grok"]["reasoning_effort"] == "xhigh"
    setup_entry = next(m for m in session._cloud_setup_models() if m["id"] == "xai-grok")
    assert setup_entry["reasoning_effort"] == "xhigh" and setup_entry["efforts"] == ["low", "medium", "high", "xhigh"]
    # A model that does not take the old value drops it; a value the model does not take is refused.
    session.apply_page_setup({**BASE, "cloud_model": "xai-grok", "model": "grok-4.5"})
    assert session._model_by_id["xai-grok"].reasoning_effort is None
    with pytest.raises(ModuleError) as e:
        session.apply_page_setup({**BASE, "cloud_model": "xai-grok", "model": "grok-4.5", "reasoning_effort": "xhigh"})
    assert e.value.code == "bad_setup"
    # "" goes back to the provider default and is removed from the file.
    session.apply_page_setup({**BASE, "cloud_model": "xai-grok", "model": "grok-4.7", "reasoning_effort": "low"})
    session.apply_page_setup({**BASE, "cloud_model": "xai-grok", "model": "grok-4.7", "reasoning_effort": ""})
    saved = {o["id"]: o for o in json.loads(sp.read_text(encoding="utf-8"))["model_options"]}
    assert "reasoning_effort" not in saved["xai-grok"]
    # Reloading the file keeps a saved value.
    session.apply_page_setup({**BASE, "cloud_model": "xai-grok", "model": "grok-4.7", "reasoning_effort": "medium"})
    assert {o.id: o for o in load_settings(sp).model_options}["xai-grok"].reasoning_effort == "medium"


def test_effort_only_for_cloud_options_in_settings(tmp_path: Path) -> None:
    with pytest.raises(ModuleError) as e:
        _session(tmp_path, [{**LOCAL, "reasoning_effort": "high"}])
    assert e.value.code == "bad_settings"


def test_page_has_effort_select() -> None:
    panel = (REPO_ROOT / "web" / "src" / "components" / "SetupPanel.tsx").read_text(encoding="utf-8")
    assert 'id="setup-effort-select"' in panel and "Provider default" in panel


def test_bridge_set_runtime_setup_preserves_effort_and_strips_secrets() -> None:
    from access_layer.bridge.server import BridgeServer

    bridge = BridgeServer()
    bridge.set_runtime_setup(
        cloud_threshold=10,
        cloud_planner_ask=False,
        allow_remote_extractor=False,
        ask_before_every_signing=True,
        models=[
            {
                "id": "xai-grok",
                "label": "xAI Grok: grok-4.7 (cloud)",
                "kind": "cloud",
                "base_url": "https://api.x.ai/v1",
                "model": "grok-4.7",
                "timeout_seconds": 30,
                "key_set": True,
                "reasoning_effort": "xhigh",
                "efforts": ["low", "medium", "high", "xhigh"],
                "api_key": "sk-secret-must-not-leak",
                "ticket_code": "TICKET-SECRET",
            },
            {
                "id": "zkapi-open",
                "label": "grok-4.7 via OA chat (Open Anonymity)",
                "kind": "oa",
                "base_url": "https://openrouter.ai/api/v1",
                "model": "x-ai/grok-4.7",
                "timeout_seconds": 60,
                "key_set": False,
                "reasoning_effort": "",
                "efforts": None,
            },
        ],
    )
    assert bridge._runtime_setup is not None
    models = bridge._runtime_setup["models"]
    assert models[0]["reasoning_effort"] == "xhigh"
    assert models[0]["efforts"] == ["low", "medium", "high", "xhigh"]
    assert "api_key" not in models[0]
    assert "ticket_code" not in models[0]
    assert models[1]["reasoning_effort"] is None
    assert models[1]["efforts"] == []
