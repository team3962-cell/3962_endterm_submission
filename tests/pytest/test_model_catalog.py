"""Live model lists: every model a provider (or Open Anonymity) offers, from its own endpoint."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from websockets.asyncio.client import connect

from access_layer.app import model_catalog as mc
from access_layer.app.model_directory import documented_models
from access_layer.app.session import AppSession, ModelOption
from access_layer.bridge import BridgeServer
from access_layer.core import FakeRpc, ModuleError, PolicyConfig
from access_layer.front.llm import make_llm
from access_layer.net import transport as net_transport
from access_layer.net.transport import NetworkSettings

REPO = (Path(__file__).resolve().parents[2] / "source")
KEY = "sk-catalog-sentinel-123"


class _Http:
    def __init__(self, routes: dict[str, tuple[int, Any]]) -> None:
        self.routes = routes
        self.calls: list[tuple[str, dict[str, str]]] = []

    def __call__(self, url: str, headers: dict[str, str], timeout: float) -> tuple[int, Any]:
        self.calls.append((url, dict(headers)))
        for prefix, answer in self.routes.items():
            if url.startswith(prefix):
                return answer
        raise AssertionError(f"unexpected url {url}")


def test_openai_lists_every_model_newest_first_with_bearer() -> None:
    http = _Http(
        {
            "https://api.openai.com/v1/models": (
                200,
                {"data": [
                    {"id": "gpt-5.6-terra", "created": 100},
                    {"id": "gpt-6.1-terra", "created": 300},
                    {"id": "text-embedding-3-large", "created": 50},
                    {"id": "gpt-image-2.6-flare", "created": 400},
                    {"id": "gpt-realtime-2.1", "created": 400},
                    {"id": "gpt-4o", "created": 10},
                    {"id": "gpt-6.1-terra", "created": 300},
                ]},
            )
        }
    )
    models = mc.list_provider_models("openai", KEY, http=http)
    # Only current chat models: no embedding, image, realtime or deprecated (gpt-4o) models.
    assert [m["id"] for m in models] == ["gpt-6.1-terra", "gpt-5.6-terra"]
    url, headers = http.calls[0]
    assert headers == {"Authorization": f"Bearer {KEY}"} and KEY not in url


def test_gemini_strips_prefix_and_uses_header_not_url() -> None:
    http = _Http(
        {
            "https://generativelanguage.googleapis.com/v1beta/models": (
                200,
                {"models": [
                    {"name": "models/gemini-3.8-flash", "displayName": "Gemini 3.8 Flash"},
                    {"name": "models/gemini-3.5-flash", "displayName": "Gemini 3.5 Flash"},
                ]},
            )
        }
    )
    models = mc.list_provider_models("gemini", KEY, http=http)
    assert [m["id"] for m in models] == ["gemini-3.8-flash", "gemini-3.5-flash"]
    assert models[0]["label"] == "Gemini 3.8 Flash"
    url, headers = http.calls[0]
    assert headers == {"x-goog-api-key": KEY} and KEY not in url


def test_anthropic_headers_and_dates() -> None:
    http = _Http(
        {
            "https://api.anthropic.com/v1/models": (
                200,
                {"data": [
                    {"id": "claude-sonnet-5-5", "display_name": "Claude Sonnet 5.5", "created_at": "2026-09-01T00:00:00Z"},
                    {"id": "claude-opus-5-5", "display_name": "Claude Opus 5.5", "created_at": "2026-10-01T00:00:00Z"},
                ]},
            )
        }
    )
    models = mc.list_provider_models("anthropic", KEY, http=http)
    assert [m["id"] for m in models] == ["claude-opus-5-5", "claude-sonnet-5-5"]
    assert http.calls[0][1] == {"x-api-key": KEY, "anthropic-version": "2023-06-01"}


@pytest.mark.parametrize(
    "answer, code, text",
    [
        ((401, None), "models_unavailable", "refused the API key"),
        (
            (400, {"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.", "details": [{"reason": "API_KEY_INVALID"}]}}),
            "models_unavailable",
            "refused the API key",
        ),
        ((500, None), "models_unavailable", "HTTP 500"),
        ((200, {"x": 1}), "models_unavailable", "unexpected shape"),
    ],
)
def test_provider_errors_never_echo_the_key(answer: tuple[int, Any], code: str, text: str) -> None:
    with pytest.raises(ModuleError) as e:
        mc.list_provider_models("xai", KEY, http=_Http({"https://api.x.ai/v1/models": answer}))
    assert e.value.code == code and text in e.value.message and KEY not in e.value.message


def test_provider_needs_a_known_provider_and_a_key() -> None:
    with pytest.raises(ModuleError) as e:
        mc.list_provider_models("evil", KEY, http=_Http({}))
    assert e.value.code == "bad_provider"
    with pytest.raises(ModuleError) as e:
        mc.list_provider_models("openai", None, http=_Http({}))
    assert e.value.code == "missing_api_key"


def test_oa_lists_every_offered_model_with_vendor_and_names() -> None:
    http = _Http(
        {
            mc.OA_MODEL_TICKETS_URL: (200, {"openai/gpt-6.1-terra": 3, "x-ai/grok-4.7": 3, "qwen/qwen-4": 1, "bad id!": 1, "free/x": 0, "google/gemini-3-pro-image": 3, "openai/gpt-4o": 1, "x-ai/grok-4.7:batch": 1, "anthropic/claude-opus-4.5": 3}),
            mc.OPENROUTER_MODELS_URL: (200, {"data": [{"id": "x-ai/grok-4.7", "name": "Grok 4.7", "created": 200}, {"id": "openai/gpt-6.1-terra", "name": "GPT-6.1 Terra", "created": 300}]}),
        }
    )
    models = mc.list_oa_models(http=http)
    assert [m["id"] for m in models] == ["openai/gpt-6.1-terra", "x-ai/grok-4.7", "qwen/qwen-4"]
    assert models[0] == {"id": "openai/gpt-6.1-terra", "vendor": "openai", "label": "GPT-6.1 Terra", "created": 300, "tickets": 3}
    assert models[2]["vendor"] == "qwen" and models[2]["label"] is None


def test_oa_works_without_openrouter_names() -> None:
    http = _Http({mc.OA_MODEL_TICKETS_URL: (200, {"google/gemini-3.8-flash": 1}), mc.OPENROUTER_MODELS_URL: (503, None)})
    assert [m["id"] for m in mc.list_oa_models(http=http)] == ["google/gemini-3.8-flash"]


class _Bridge:
    def set_cloud_reader_available(self, available: bool) -> None: ...
    def set_ask_before_every_signing(self, value: bool) -> None: ...
    def set_provider_options(self, **kwargs: Any) -> None: ...
    def set_runtime_setup(self, **kwargs: Any) -> None: ...


def _session(options: list[ModelOption]) -> AppSession:
    return AppSession(
        bridge=_Bridge(),
        tagger=lambda text, ab: (text, {}),
        planner=lambda *a, **k: None,
        llm=make_llm("http://127.0.0.1:8080/v1", "local-model", None),
        rpc=FakeRpc(lambda m, p: "0x1"),
        address_book={},
        policy=PolicyConfig(),
        model_options=options,
    )


LOCAL = ModelOption(id="local", label="Local", kind="local", base_url="http://127.0.0.1:8080/v1", model="m")


def test_session_key_order_pasted_then_saved_then_env(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []
    monkeypatch.setattr("access_layer.app.session.list_provider_models", lambda p, k: seen.append((p, k)) or [])
    saved = ModelOption(id="openai", label="OpenAI", kind="cloud", base_url="https://api.openai.com/v1", model="x", api_key="sk-saved")
    s = _session([LOCAL, saved])
    s.list_models_for_page({"target": "openai", "api_key": " sk-pasted "})
    s.list_models_for_page({"target": "openai"})
    monkeypatch.setenv("ACCESS_LAYER_XAI_API_KEY", "xai-env")
    s.list_models_for_page({"target": "xai"})
    monkeypatch.delenv("ACCESS_LAYER_ANTHROPIC_API_KEY", raising=False)
    docs = s.list_models_for_page({"target": "anthropic"})  # no key anywhere: the docs list, no network
    assert seen == [("openai", "sk-pasted"), ("openai", "sk-saved"), ("xai", "xai-env")]
    assert docs[0]["source"] == "docs" and "claude-sonnet-5-5" in {m["id"] for m in docs}
    for bad in ({"target": "https://evil.example"}, {"target": "openai", "api_key": "has space"}):
        with pytest.raises(ModuleError):
            s.list_models_for_page(bad)


def test_tor_blocked_provider_with_key_falls_back_to_docs_list(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tor on + a provider marked tor: false + a saved key: the documented list, not an error, no network."""
    monkeypatch.setattr(
        "access_layer.app.session.list_provider_models",
        lambda p, k: pytest.fail("the live list must not be fetched when the host blocks Tor"),
    )
    gemini = ModelOption(
        id="gemini-flash", label="Gemini", kind="cloud",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        model="gemini-flash-latest", api_key="g-saved", tor=False,
    )
    # The session marks the provider's host Tor-impossible process-wide; undo that for later tests.
    try:
        s = _session([LOCAL, gemini])
        s.network = NetworkSettings(mode="tor")
        models = s.list_models_for_page({"target": "gemini"})
    finally:
        net_transport.set_tor_impossible_hosts(())
    assert len(models) > 1
    assert all(m["source"] == "docs_tor" for m in models)
    assert [m["id"] for m in models] == [m["id"] for m in documented_models("gemini")]


@pytest.mark.asyncio
async def test_bridge_list_models_round_trip() -> None:
    def handler(msg: dict) -> list[dict]:
        if msg["target"] == "openai":
            raise ModuleError("app.model_catalog", "models_unavailable", "The provider refused the API key.")
        return [{"id": "x-ai/grok-4.7", "vendor": "x-ai", "label": "Grok 4.7", "created": 1, "tickets": 3}]

    srv = BridgeServer(port=0, cloud_reader_available=True)
    srv.set_models_handler(handler)
    await srv.start()
    try:
        ws = await connect(f"ws://127.0.0.1:{srv.port}/", origin="http://127.0.0.1:5173")
        await ws.send(json.dumps({"v": 1, "type": "hello", "address": None, "chainId": None, "wallet": ""}))
        await asyncio.wait_for(ws.recv(), 2)  # hello reply
        await ws.send(json.dumps({"v": 1, "type": "list_models", "request_id": "r1", "target": "oa"}))
        ok = json.loads(await asyncio.wait_for(ws.recv(), 3))
        assert ok["type"] == "model_list" and ok["request_id"] == "r1" and ok["ok"] is True
        assert ok["models"][0]["id"] == "x-ai/grok-4.7"
        await ws.send(json.dumps({"v": 1, "type": "list_models", "request_id": "r2", "target": "openai", "api_key": KEY}))
        bad = json.loads(await asyncio.wait_for(ws.recv(), 3))
        assert bad["ok"] is False and bad["models"] == [] and KEY not in json.dumps(bad)
        await ws.close()
    finally:
        await srv.stop()


@pytest.mark.asyncio
async def test_bridge_list_models_waits_for_session_after_pin() -> None:
    """Right after the PIN the session is still loading: the request waits for it instead of failing
    with "Model lists are not available" (the page then showed only the saved OA chat provider)."""
    srv = BridgeServer(port=0, cloud_reader_available=True)
    await srv.start()
    try:
        ws = await connect(f"ws://127.0.0.1:{srv.port}/", origin="http://127.0.0.1:5173")
        await ws.send(json.dumps({"v": 1, "type": "hello", "address": None, "chainId": None, "wallet": ""}))
        await asyncio.wait_for(ws.recv(), 2)
        await ws.send(json.dumps({"v": 1, "type": "list_models", "request_id": "r1", "target": "oa"}))
        await asyncio.sleep(0.3)  # the session registers its handler a moment later
        srv.set_models_handler(lambda msg: [{"id": "google/gemini-x", "vendor": "google", "label": None, "created": 1}])
        ok = json.loads(await asyncio.wait_for(ws.recv(), 3))
        assert ok["type"] == "model_list" and ok["ok"] is True and ok["models"][0]["id"] == "google/gemini-x"
        await ws.close()
    finally:
        await srv.stop()


def test_bridge_list_models_gives_up_with_a_retry_message() -> None:
    sent: list[tuple] = []
    srv = BridgeServer(port=0)
    srv._send_model_list = lambda *a: sent.append(a)  # type: ignore[method-assign]
    srv._run_list_models(None, {"request_id": "r1", "target": "oa"}, wait_seconds=0.01)
    assert sent and sent[0][2] is False and "still starting" in sent[0][4]


def test_page_retries_a_failed_oa_list() -> None:
    panel = (REPO / "web" / "src" / "components" / "SetupPanel.tsx").read_text(encoding="utf-8")
    assert "OA_AUTO_RETRIES" in panel and "onFocus={retryOaListIfFailed}" in panel


def test_page_has_no_hard_coded_model_list() -> None:
    panel = (REPO / "web" / "src" / "components" / "SetupPanel.tsx").read_text(encoding="utf-8")
    assert "ZKAPI_MODEL_SUGGESTIONS" not in panel
    assert 'id="setup-api-type-select"' in panel  # Normal API or OA chat first
    assert 'id="setup-provider-select"' in panel and 'id="setup-model-select"' in panel
    assert "onListModels" in panel


def test_documented_lists_cover_every_family_and_skip_shut_down_models() -> None:
    from access_layer.app.model_directory import DEPRECATED, DOCUMENTED_MODELS, SOURCES, documented_models

    ids = {p: {m["id"] for m in documented_models(p)} for p in ("gemini", "openai", "anthropic", "xai")}
    assert {"gemini-4-argon", "gemini-4-neon", "gemini-3.8-flash", "gemini-3.1-pro-preview", "gemini-3.5-flash-lite"} <= ids["gemini"]
    assert {"gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.1-terra", "gpt-6-luna"} <= ids["openai"]
    assert {"claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-2"} <= ids["anthropic"]
    assert {"grok-4.7", "grok-4.6", "grok-4.3"} <= ids["xai"]
    # The docs mark these shut down or retired.
    assert not {"gemini-2.0-flash", "gemini-3-pro-preview"} & ids["gemini"]
    assert not {"o1", "gpt-4-turbo", "gpt-3.5-turbo"} & ids["openai"]
    assert not {"claude-sonnet-4-20250514", "claude-3-7-sonnet-20250219"} & ids["anthropic"]
    # Chat models only, nothing deprecated.
    assert not {"gemini-2.5-flash", "gemini-2.5-pro", "gemini-3.1-flash-image", "gemini-embedding-2"} & ids["gemini"]
    assert not {"gpt-4o", "gpt-5", "o3", "gpt-image-2.6-flare", "text-embedding-3-large", "chat-latest"} & ids["openai"]
    assert not {"grok-imagine-image", "grok-voice-3.0"} & ids["xai"]
    for provider, entries in DOCUMENTED_MODELS.items():
        assert SOURCES[provider]
        assert len({e[0] for e in entries}) == len(entries), provider  # no duplicates
        for mid, _label, cat, status in entries:
            assert mc._clean_id(mid) == mid and cat == "chat"
            assert status in ("stable", "preview", "legacy", "")
            assert mid not in DEPRECATED[provider] and mc._is_listed(provider, mid), mid
