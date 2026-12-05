"""FIX41 tests: choose the web search provider (DuckDuckGo, SearXNG, Tavily) from the page."""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any
import urllib.error

import pytest
from websockets.asyncio.client import connect

from access_layer.app.egress import EgressRecorder
from access_layer.app.session import AppSession, SearchOption, load_settings
from access_layer.bridge import BridgePrompt, BridgeServer
from access_layer.core.contracts import SignRequest, ToolContext
from access_layer.core.errors import ModuleError
from access_layer.core.rpc import FakeRpc
from access_layer.dag import DictEntry, Node
from access_layer.front import PlanResult
from access_layer.tools import TOOLS
from access_layer.webfetch.search import (
    DuckDuckGoHtmlProvider,
    SearXNGProvider,
    TavilyProvider,
)

ROOT = (Path(__file__).resolve().parents[2] / "source")
ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"


class _RecordingBridge:
    def __init__(self, prompts: list[BridgePrompt]) -> None:
        self._prompts = list(prompts)
        self.account = ACCOUNT
        self.chain_id = prompts[0].chain_id if prompts else 1
        self.statuses: list[tuple[str, str, dict[str, Any] | None]] = []
        self.provider_options: dict[str, Any] = {}

    def set_cloud_reader_available(self, available: bool) -> None:
        pass

    def set_ask_before_every_signing(self, value: bool) -> None:
        pass

    def set_provider_options(self, **kwargs: Any) -> None:
        self.provider_options = dict(kwargs)

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def wait_connected(self, timeout: float = 60) -> str:
        return self.account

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


def _write_settings_files(
    tmp_path: Path,
    extra: dict[str, Any] | None = None,
) -> Path:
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
    }
    if extra:
        cfg.update(extra)
    settings_path = tmp_path / "app_settings.json"
    settings_path.write_text(json.dumps(cfg), encoding="utf-8")
    return settings_path


def _make_rpc() -> FakeRpc:
    def _handler(method: str, params: list[Any]) -> Any:
        if method == "eth_chainId":
            return "0x1"
        if method == "eth_getBalance":
            return hex(5 * 10**18)
        return "0x0"

    return FakeRpc(_handler)


def _make_search_plan(query: str = "ethereum mainnet chain id") -> Any:
    call_str = f'websearch("{query}", "text")'

    def _planner(tagged: str, address_book: dict[str, str], llm: Any, choose: Any, **kwargs: Any) -> PlanResult:
        return PlanResult(
            nodes=[
                Node(
                    id="n1",
                    type="tool",
                    call=call_str,
                )
            ],
            entries=[],
            answer="<output_1>",
            dag_text=f"n1: {call_str}",
        )

    return _planner


class _StubLlm:
    base_url = "http://127.0.0.1:8080/v1"
    model = "local-model"


def _make_session(
    settings: Any,
    *,
    bridge: Any,
    planner: Any,
    extractor_factory: Any,
    search_providers: dict[str, Any] | None = None,
    fetch_url: Any = None,
) -> AppSession:
    return AppSession(
        bridge=bridge,
        tagger=lambda text, ab: (text, {}),
        planner=planner,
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
        search_providers=search_providers,
        fetch_url=fetch_url,
        run_record_dir=settings.run_record_dir,
        extractor_factory=extractor_factory,
    )


# ---------------------------------------------------------------------------
# 1. Settings
# ---------------------------------------------------------------------------

def test_settings_valid_search_options_parse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-TEST-123456789")
    sp = _write_settings_files(
        tmp_path,
        {
            "search_options": [
                {"id": "duckduckgo", "label": "DuckDuckGo (no key)", "kind": "duckduckgo"},
                {"id": "searxng-local", "label": "SearXNG (local)", "kind": "searxng", "url": "http://127.0.0.1:8888"},
                {"id": "tavily", "label": "Tavily (API key)", "kind": "tavily", "api_key_env": "TAVILY_API_KEY"},
            ],
            "search_default": "duckduckgo",
        },
    )
    settings = load_settings(sp)
    assert len(settings.search_options) == 3
    assert settings.search_default == "duckduckgo"
    assert settings.search_options[1].url == "http://127.0.0.1:8888"
    assert settings.search_options[2].api_key == "tvly-TEST-123456789"
    assert "tvly-TEST-123456789" in settings.all_secrets
    assert "tvly-TEST-123456789" not in repr(settings.search_options[2])


@pytest.mark.parametrize(
    "extra, expected_code",
    [
        (
            {
                "search_options": [{"id": "bing", "label": "Bing", "kind": "bing"}],
                "search_default": "bing",
            },
            "bad_settings",
        ),
        (
            {
                "search_options": [{"id": "ddg", "label": "DDG", "kind": "duckduckgo", "extra": 1}],
            },
            "bad_settings",
        ),
        (
            {
                "search_options": [
                    {"id": "ddg", "label": "DDG 1", "kind": "duckduckgo"},
                    {"id": "ddg", "label": "DDG 2", "kind": "duckduckgo"},
                ],
            },
            "bad_settings",
        ),
        (
            {
                "search_options": [{"id": "ddg", "label": "DDG", "kind": "duckduckgo"}],
                "search_default": "missing",
            },
            "bad_settings",
        ),
        (
            {
                "search_options": [
                    {"id": "sx", "label": "SearXNG", "kind": "searxng", "url": "http://searx.example.org"},
                ],
            },
            "bad_settings",
        ),
        (
            {
                "search_options": [
                    {"id": "tavily", "label": "Tavily", "kind": "tavily", "api_key": "tvly-TEST"},
                ],
            },
            "key_in_settings_file",
        ),
        (
            {
                "search_options": [
                    {"id": "tavily", "label": "Tavily", "kind": "tavily", "api_key_env": "tvly-TEST"},
                ],
            },
            "key_in_settings_file",
        ),
        (
            {"search_default": "duckduckgo"},
            "bad_settings",
        ),
    ],
)
def test_settings_invalid_search_options_rejected(
    tmp_path: Path, extra: dict[str, Any], expected_code: str
) -> None:
    sp = _write_settings_files(tmp_path, extra)
    with pytest.raises(ModuleError) as exc:
        load_settings(sp)
    assert exc.value.code == expected_code


# ---------------------------------------------------------------------------
# 2. Tavily provider
# ---------------------------------------------------------------------------

def test_tavily_provider_posts_basic_payload_and_formats_results() -> None:
    captured: dict[str, Any] = {}

    def fake_requester(url: str, headers: dict[str, str], payload: dict[str, Any]) -> str:
        captured["url"] = url
        captured["headers"] = dict(headers)
        captured["payload"] = dict(payload)
        return json.dumps(
            {
                "results": [
                    {
                        "title": "Ethereum Docs",
                        "url": "https://ethereum.org/en/",
                        "content": "Ethereum mainnet chain ID is 1.",
                    }
                ]
            }
        )

    provider = TavilyProvider("tvly-TEST-SECRET", requester=fake_requester)
    out = provider.search("ethereum mainnet chain id")
    assert captured["url"] == "https://api.tavily.com/search"
    assert captured["headers"]["Authorization"] == "Bearer tvly-TEST-SECRET"
    assert captured["headers"]["Content-Type"] == "application/json"
    assert captured["payload"] == {
        "query": "ethereum mainnet chain id",
        "search_depth": "basic",
        "max_results": 5,
        "include_answer": False,
        "include_raw_content": False,
    }
    assert "Ethereum Docs" in out
    assert "https://ethereum.org/en/" in out
    assert "Ethereum mainnet chain ID is 1." in out


@pytest.mark.parametrize("status_code", [401, 403, 429])
def test_tavily_provider_http_errors_map_to_search_unavailable_without_key(status_code: int) -> None:
    secret = "tvly-TEST-SECRET-999"

    def fake_requester(url: str, headers: dict[str, str], payload: dict[str, Any]) -> str:
        raise ModuleError(
            "webfetch.fetch",
            "http_error",
            f"HTTP {status_code} with Bearer {secret}",
            {"status": status_code, "url": url},
        )

    provider = TavilyProvider(secret, requester=fake_requester)
    with pytest.raises(ModuleError) as exc:
        provider.search("weth address")
    assert exc.value.code == "search_unavailable"
    assert secret not in exc.value.message
    assert secret not in str(exc.value.details)


# ---------------------------------------------------------------------------
# 3. SearXNG provider
# ---------------------------------------------------------------------------

def test_searxng_provider_gets_json_and_caps_at_8_results() -> None:
    captured_urls: list[str] = []

    def fake_fetcher(url: str) -> str:
        captured_urls.append(url)
        results = [
            {"title": f"Result {i}", "url": f"https://example.org/{i}", "content": f"Snippet {i}"}
            for i in range(12)
        ]
        return json.dumps({"results": results})

    provider = SearXNGProvider("http://127.0.0.1:8888", fetcher=fake_fetcher)
    out = provider.search("uniswap v2 router")
    assert len(captured_urls) == 1
    assert captured_urls[0] == "http://127.0.0.1:8888/search?q=uniswap+v2+router&format=json"
    assert "Result 0" in out
    assert "Result 7" in out
    assert "Result 8" not in out


def test_searxng_provider_403_and_connection_refused_map_to_search_unavailable() -> None:
    def fake_403(url: str) -> str:
        raise ModuleError("webfetch.fetch", "http_error", "HTTP 403", {"status": 403, "url": url})

    p403 = SearXNGProvider("http://127.0.0.1:8888", fetcher=fake_403)
    with pytest.raises(ModuleError) as exc403:
        p403.search("eth price")
    assert exc403.value.code == "search_unavailable"
    assert "disabled" in exc403.value.message.lower()

    def fake_refused(url: str) -> str:
        raise ModuleError("webfetch.fetch", "fetch_failed", "Connection refused", {"url": url})

    pref = SearXNGProvider("http://127.0.0.1:8888", fetcher=fake_refused)
    with pytest.raises(ModuleError) as excref:
        pref.search("eth price")
    assert excref.value.code == "search_unavailable"
    assert "not running" in excref.value.message.lower()


def test_searxng_provider_falls_back_to_html_when_json_returns_403() -> None:
    captured_urls: list[str] = []

    def fake_fetcher(url: str) -> str:
        captured_urls.append(url)
        if "format=json" in url:
            raise ModuleError("webfetch.fetch", "http_error", "HTTP 403", {"status": 403, "url": url})
        articles = "".join(
            f'<article class="result result-default">'
            f'<h3><a href="https://example.org/{i}"><span class="highlight">Hit</span> {i}</a></h3>'
            f'<p class="content">Snippet {i}</p>'
            f"</article>"
            for i in range(10)
        )
        return f"<html><body><div id='urls'>{articles}</div></body></html>"

    provider = SearXNGProvider("http://127.0.0.1:8888", fetcher=fake_fetcher)
    out = provider.search("ethereum")
    assert captured_urls == [
        "http://127.0.0.1:8888/search?q=ethereum&format=json",
        "http://127.0.0.1:8888/search?q=ethereum",
    ]
    assert "Hit 0\nhttps://example.org/0\nSnippet 0" in out
    assert "Hit 7" in out
    assert "Hit 8" not in out


# ---------------------------------------------------------------------------
# 4. Bridge hello & prompt validation
# ---------------------------------------------------------------------------

def test_hello_carries_search_options_availability_and_no_url_or_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    sp = _write_settings_files(
        tmp_path,
        {
            "search_options": [
                {"id": "duckduckgo", "label": "DuckDuckGo (no key)", "kind": "duckduckgo"},
                {"id": "searxng-local", "label": "SearXNG (local)", "kind": "searxng", "url": "http://127.0.0.1:8888"},
                {"id": "tavily", "label": "Tavily (API key)", "kind": "tavily", "api_key_env": "TAVILY_API_KEY"},
            ],
            "search_default": "duckduckgo",
        },
    )
    settings = load_settings(sp)
    bridge = _RecordingBridge([])
    _make_session(
        settings,
        bridge=bridge,
        planner=lambda *a, **kw: None,
        extractor_factory=lambda *a, **kw: (lambda text, qt, q: "not_found"),
    )
    opts = bridge.provider_options["search_options"]
    assert bridge.provider_options["search_default"] == "duckduckgo"
    assert len(opts) == 3
    for entry in opts:
        assert "url" not in entry
        assert "api_key" not in entry
        assert "api_key_env" not in entry
    tavily_entry = next(o for o in opts if o["id"] == "tavily")
    assert tavily_entry["available"] is False
    assert tavily_entry["reason"] == "missing_api_key"

    # Also verify BridgeServer wire hello & unknown search refusal.
    async def _wire_check() -> None:
        server = BridgeServer(
            port=0,
            search_options=opts,
            search_default="duckduckgo",
        )
        await server.start()
        port = server._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
        try:
            async with connect(
                f"ws://127.0.0.1:{port}/",
                origin="http://127.0.0.1:5173",
            ) as ws:
                await ws.send(
                    json.dumps(
                        {
                            "v": 1,
                            "type": "hello",
                            "account": ACCOUNT,
                            "chain_id": 1,
                        }
                    )
                )
                hello_msg = json.loads(await ws.recv())
                assert hello_msg["type"] == "hello"
                assert hello_msg["search_default"] == "duckduckgo"
                assert len(hello_msg["search_options"]) == 3
                for item in hello_msg["search_options"]:
                    assert "url" not in item
                    assert "api_key" not in item

                await ws.send(
                    json.dumps(
                        {
                            "v": 1,
                            "type": "prompt",
                            "id": "p1",
                            "text": "search",
                            "search": "unknown-provider",
                        }
                    )
                )
                err_msg = json.loads(await ws.recv())
                assert err_msg["type"] == "status"
                assert err_msg["phase"] == "error"
                assert err_msg["detail"]["code"] == "bad_prompt"
        finally:
            await server.stop()

    asyncio.run(_wire_check())


# ---------------------------------------------------------------------------
# 5. Run path: default, selected provider, unknown id, unavailable tavily
# ---------------------------------------------------------------------------

def test_run_uses_selected_search_provider_and_refuses_unknown_or_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "tvly-TEST-RUN-KEY-123"
    monkeypatch.setenv("TAVILY_API_KEY", secret)

    called: list[str] = []

    def fake_ddg(q: str) -> str:
        called.append(f"ddg:{q}")
        return "Ethereum mainnet chain id is 1 from DuckDuckGo."

    def fake_tavily(q: str) -> str:
        called.append(f"tavily:{q}")
        return "Ethereum mainnet chain id is 1 from Tavily."

    fake_tavily.endpoint = "https://api.tavily.com/search"  # type: ignore[attr-defined]
    fake_ddg.endpoint = "https://html.duckduckgo.com/html/"  # type: ignore[attr-defined]

    sp = _write_settings_files(
        tmp_path,
        {
            "search_options": [
                {"id": "duckduckgo", "label": "DuckDuckGo (no key)", "kind": "duckduckgo"},
                {"id": "tavily", "label": "Tavily (API key)", "kind": "tavily", "api_key_env": "TAVILY_API_KEY"},
            ],
            "search_default": "duckduckgo",
        },
    )
    settings = load_settings(sp)

    # Run 1: explicit search="tavily"
    bridge1 = _RecordingBridge([BridgePrompt(id="p1", text="what is ethereum mainnet chain id", account=ACCOUNT, chain_id=1, search="tavily")])
    sess1 = _make_session(
        settings,
        bridge=bridge1,
        planner=_make_search_plan(),
        extractor_factory=lambda *a, **kw: (lambda text, qt, q: "1"),
        search_providers={"duckduckgo": fake_ddg, "tavily": fake_tavily},
    )
    sess1.run_once()
    assert called == ["tavily:ethereum mainnet chain id"], f"statuses={bridge1.statuses}"
    done_status = next(d for _, ph, d in bridge1.statuses if ph == "done")
    assert done_status is not None
    assert done_status["egress"]["records"][0]["host"] == "api.tavily.com"
    assert done_status["egress"]["records"][0]["label"] == "Tavily (API key)"

    # Run 2: omitted search -> uses default (duckduckgo)
    called.clear()
    bridge2 = _RecordingBridge([BridgePrompt(id="p2", text="what is ethereum mainnet chain id", account=ACCOUNT, chain_id=1)])
    sess2 = _make_session(
        settings,
        bridge=bridge2,
        planner=_make_search_plan(),
        extractor_factory=lambda *a, **kw: (lambda text, qt, q: "1"),
        search_providers={"duckduckgo": fake_ddg, "tavily": fake_tavily},
    )
    sess2.run_once()
    assert called == ["ddg:ethereum mainnet chain id"]

    # Run 3: unknown search id -> refused bad_prompt
    bridge3 = _RecordingBridge([BridgePrompt(id="p3", text="hi", account=ACCOUNT, chain_id=1, search="nope")])
    sess3 = _make_session(
        settings,
        bridge=bridge3,
        planner=_make_search_plan(),
        extractor_factory=lambda *a, **kw: (lambda text, qt, q: "1"),
    )
    sess3.run_once()
    err3 = next(d for _, ph, d in bridge3.statuses if ph == "error")
    assert err3 is not None and err3["code"] == "bad_prompt"

    # Run 4: unavailable tavily (env unset) -> refused missing_api_key
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    settings_nokey = load_settings(sp)
    bridge4 = _RecordingBridge([BridgePrompt(id="p4", text="hi", account=ACCOUNT, chain_id=1, search="tavily")])
    sess4 = _make_session(
        settings_nokey,
        bridge=bridge4,
        planner=_make_search_plan(),
        extractor_factory=lambda *a, **kw: (lambda text, qt, q: "1"),
    )
    sess4.run_once()
    err4 = next(d for _, ph, d in bridge4.statuses if ph == "error")
    assert err4 is not None and err4["code"] == "missing_api_key"


# ---------------------------------------------------------------------------
# 6. Key scrubbing across logs, egress records, and run records
# ---------------------------------------------------------------------------

def test_tavily_key_scrubbed_from_logs_egress_and_run_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "tvly-TEST-SCRUB-987654"
    monkeypatch.setenv("TAVILY_API_KEY", secret)
    rr_dir = tmp_path / "run_records"
    sp = _write_settings_files(
        tmp_path,
        {
            "search_options": [
                {"id": "tavily", "label": "Tavily (API key)", "kind": "tavily", "api_key_env": "TAVILY_API_KEY"},
            ],
            "search_default": "tavily",
            "run_record_dir": str(rr_dir),
        },
    )
    settings = load_settings(sp)

    def fake_tavily_fail(q: str) -> str:
        raise ModuleError("webfetch.search", "search_unavailable", f"error leaking {secret}")

    fake_tavily_fail.endpoint = "https://api.tavily.com/search"  # type: ignore[attr-defined]

    bridge = _RecordingBridge([BridgePrompt(id="p1", text="what is eth chain id", account=ACCOUNT, chain_id=1, search="tavily")])
    sess = _make_session(
        settings,
        bridge=bridge,
        planner=_make_search_plan(),
        extractor_factory=lambda *a, **kw: (lambda text, qt, q: "1"),
        search_providers={"tavily": fake_tavily_fail},
    )
    with caplog.at_level(logging.DEBUG):
        sess.run_once()

    assert secret not in caplog.text
    for _, _, detail in bridge.statuses:
        assert secret not in json.dumps(detail or {})
    record_files = list(rr_dir.glob("*.json"))
    assert len(record_files) == 1
    assert secret not in record_files[0].read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 7. Contact name in query refused BEFORE any provider is called (FIX28/30)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("kind", ["duckduckgo", "searxng", "tavily"])
def test_contact_name_in_query_refused_before_provider_called(kind: str) -> None:
    called = False

    if kind == "duckduckgo":
        def fake_fetch(url: str) -> str:
            nonlocal called
            called = True
            return ""
        provider: Any = DuckDuckGoHtmlProvider(fetcher=fake_fetch)
    elif kind == "searxng":
        def fake_fetch(url: str) -> str:
            nonlocal called
            called = True
            return json.dumps({"results": []})
        provider = SearXNGProvider("http://127.0.0.1:8888", fetcher=fake_fetch)
    else:
        def fake_req(url: str, headers: dict[str, str], payload: dict[str, Any]) -> str:
            nonlocal called
            called = True
            return json.dumps({"results": []})
        provider = TavilyProvider("tvly-TEST", requester=fake_req)

    ctx = ToolContext(
        rpc=_make_rpc(),
        chain_id=1,
        account=ACCOUNT,
        address_book={"Alice": "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"},
        search=provider.search,
        extract=lambda text, qt, q: "not_found",
        config={"_masked_prompt": "<user>look up Alice address</user>"},
    )
    tool = TOOLS.get("websearch")
    assert tool is not None
    with pytest.raises(ModuleError) as exc:
        tool.run({"source": "Alice wallet address", "type": "text"}, ctx)
    assert exc.value.code == "name_in_query"
    assert called is False


# ---------------------------------------------------------------------------
# 8. Legacy settings without search_options behave as before (DuckDuckGo)
# ---------------------------------------------------------------------------

def test_settings_without_search_options_behave_as_before(tmp_path: Path) -> None:
    sp = _write_settings_files(tmp_path)
    settings = load_settings(sp)
    assert settings.search_options == ()
    bridge = _RecordingBridge([])
    _make_session(
        settings,
        bridge=bridge,
        planner=lambda *a, **kw: None,
        extractor_factory=lambda *a, **kw: (lambda text, qt, q: "not_found"),
    )
    assert bridge.provider_options.get("search_options") is None
    assert bridge.provider_options.get("search_default") is None


# ---------------------------------------------------------------------------
# 9. FL-049: Tavily without key still allows non-search and direct-URL runs
# ---------------------------------------------------------------------------

def test_tavily_without_key_allows_non_search_and_url_fetch_only_blocks_websearch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    sp = _write_settings_files(
        tmp_path,
        {
            "search_options": [
                {"id": "duckduckgo", "label": "DuckDuckGo (no key)", "kind": "duckduckgo"},
                {"id": "tavily", "label": "Tavily (API key)", "kind": "tavily", "api_key_env": "TAVILY_API_KEY"},
            ],
            "search_default": "tavily",
        },
    )
    settings = load_settings(sp)

    # 1. Balance check succeeds even with Tavily selected and no key.
    def _balance_planner(tagged: Any, address_book: dict[str, str], llm: Any, choose: Any, **kwargs: Any) -> PlanResult:
        return PlanResult(
            nodes=[Node(id="n1", type="tool", call="get_bal(<currency_1>)")],
            entries=[DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"})],
            answer="<output_1>",
            dag_text="n1: get_bal(<currency_1>)",
        )

    bridge_bal = _RecordingBridge(
        [BridgePrompt(id="p-bal", text="check my balance", account=ACCOUNT, chain_id=1, search="tavily")]
    )
    sess_bal = _make_session(
        settings,
        bridge=bridge_bal,
        planner=_balance_planner,
        extractor_factory=lambda *a, **kw: (lambda text, qt, q: "1"),
    )
    sess_bal.run_once()
    assert any(ph == "done" for _rid, ph, _d in bridge_bal.statuses), bridge_bal.statuses

    # 2. Direct URL fetch does not need a search key.
    fetched_urls: list[str] = []

    def _fake_fetch(url: str) -> str:
        fetched_urls.append(url)
        return "Ethereum info from direct page."

    def _url_planner(tagged: Any, address_book: dict[str, str], llm: Any, choose: Any, **kwargs: Any) -> PlanResult:
        return PlanResult(
            nodes=[Node(id="n1", type="tool", call='websearch("https://example.com/info", "text")')],
            entries=[],
            answer="<output_1>",
            dag_text='n1: websearch("https://example.com/info", "text")',
        )

    bridge_url = _RecordingBridge(
        [BridgePrompt(id="p-url", text="read https://example.com/info", account=ACCOUNT, chain_id=1, search="tavily")]
    )
    sess_url = _make_session(
        settings,
        bridge=bridge_url,
        planner=_url_planner,
        extractor_factory=lambda *a, **kw: (lambda text, qt, q: "Ethereum info from direct page."),
        fetch_url=_fake_fetch,
    )
    sess_url.run_once()
    assert fetched_urls == ["https://example.com/info"]
    assert any(ph == "done" for _rid, ph, _d in bridge_url.statuses), bridge_url.statuses

    # 3. Actual web search query fails before execution/egress with missing_api_key.
    bridge_search = _RecordingBridge(
        [BridgePrompt(id="p-search", text="check ethereum gas", account=ACCOUNT, chain_id=1, search="tavily")]
    )
    sess_search = _make_session(
        settings,
        bridge=bridge_search,
        planner=_make_search_plan("ethereum gas"),
        extractor_factory=lambda *a, **kw: (lambda text, qt, q: "1"),
    )
    sess_search.run_once()
    err = next((d for _rid, ph, d in bridge_search.statuses if ph == "error"), None)
    assert err is not None and err["code"] == "missing_api_key"
    assert "Settings -> Web Search" in err["message"]
    assert err.get("egress") is None
