"""FIX61: one generic browser header set (gzip-capable, bomb-safe) and a new Tor circuit on a DuckDuckGo bot check."""
from __future__ import annotations

import gzip
import io
import urllib.error
import zlib
from email.message import Message

import pytest

from access_layer.core import ModuleError
from access_layer.net import transport as net_transport
from access_layer.webfetch import fetch as fetch_mod
from access_layer.webfetch import search as search_mod
from access_layer.webfetch.fetch import default_headers, http_request, make_fetcher

PAGE = b"<html><body><p>Total due: 12 USDC</p></body></html>"
BOT_PAGE = (
    "<html><body>Unfortunately, bots use DuckDuckGo too. Please complete the following challenge "
    "to confirm this search was made by a human.</body></html>"
)
RESULTS_PAGE = "<html><body><a class='result__a' href='https://example.com/'>Example</a></body></html>"


class _Resp:
    def __init__(self, body: bytes, headers: dict[str, str]):
        self._buf = io.BytesIO(body)
        msg = Message()
        for k, v in {"Content-Type": "text/html; charset=utf-8", **headers}.items():
            msg[k] = v
        self.headers = msg

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def geturl(self) -> str:
        return ""

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Opener:
    def __init__(self, body: bytes, headers: dict[str, str] | None = None):
        self.body, self.resp_headers, self.requests = body, headers or {}, []

    def open(self, req, timeout=15):
        self.requests.append(req)
        return _Resp(self.body, self.resp_headers)


def _fetch(opener, **kw):
    return make_fetcher(resolver=lambda _h: ["93.184.216.34"], opener=opener, **kw)


# --- headers: generic, consistent, nothing extra ---

def test_default_headers_are_one_generic_browser_set():
    h = default_headers()
    assert set(h) == {"User-Agent", "Accept", "Accept-Language", "Accept-Encoding"}
    assert h["User-Agent"].startswith("Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:")
    assert "Firefox/" in h["User-Agent"] and "Chrome" not in h["User-Agent"]
    assert h["Accept-Language"] == "en-US,en;q=0.5"
    low = " ".join(h.values()).lower()
    for marker in ("access", "layer", "python", "urllib", "ethereum"):
        assert marker not in low


def test_page_fetch_sends_exactly_the_generic_headers():
    opener = _Opener(PAGE)
    _fetch(opener)("https://example.com/")
    sent = {k.lower(): v for k, v in opener.requests[0].header_items()}
    assert sent == {k.lower(): v for k, v in default_headers().items()}
    assert "cookie" not in sent and "referer" not in sent


def test_http_request_keeps_caller_accept_for_json_apis():
    opener = _Opener(b'{"results": []}', {"Content-Type": "application/json"})
    http_request("https://example.com/search?q=x", headers={"Accept": "application/json"}, opener=opener,
                  resolver=lambda _h: ["93.184.216.34"])
    sent = {k.lower(): v for k, v in opener.requests[0].header_items()}
    assert sent["accept"] == "application/json"
    assert sent["user-agent"] == default_headers()["User-Agent"]


# --- gzip / deflate, with a size cap after unpacking ---

@pytest.mark.parametrize(
    "encoding,packer",
    [
        ("gzip", gzip.compress),
        ("deflate", zlib.compress),
        ("deflate", lambda b: zlib.compress(b)[2:-4]),  # raw deflate, as some servers send
    ],
)
def test_compressed_page_is_unpacked(encoding, packer):
    out = _fetch(_Opener(packer(PAGE), {"Content-Encoding": encoding}))("https://example.com/")
    assert "Total due: 12 USDC" in str(out)


def test_gzip_bomb_is_refused_not_unpacked():
    bomb = gzip.compress(b"A" * 5_000_000)  # about 5 kB packed, 5 MB unpacked
    with pytest.raises(ModuleError) as exc:
        _fetch(_Opener(bomb, {"Content-Encoding": "gzip"}), max_bytes=100_000)("https://example.com/")
    assert exc.value.code == "too_large"


def test_unknown_encoding_is_refused():
    with pytest.raises(ModuleError) as exc:
        _fetch(_Opener(b"\x00\x01", {"Content-Encoding": "br"}))("https://example.com/")
    assert exc.value.code == "bad_encoding"


def test_gzipped_503_captcha_page_still_counts_as_a_tor_block():
    body = gzip.compress(b"<html>Attention Required! | Cloudflare captcha</html>")
    msg = Message()
    msg["Content-Encoding"] = "gzip"
    exc = urllib.error.HTTPError("https://example.com/", 503, "Service Unavailable", msg, io.BytesIO(body))
    assert net_transport._looks_blocked(exc, body) is True


# --- DuckDuckGo: a bot check over Tor is retried on a new circuit ---

class _ScriptedFetchers:
    def __init__(self, pages):
        self.pages = list(pages)
        self.isolations = []

    def make(self, proxy=None, purpose="", isolation=None):
        self.isolations.append(isolation)
        page = self.pages.pop(0)
        return lambda _url: page


def _ddg(monkeypatch, pages, tor: bool):
    scripted = _ScriptedFetchers(pages)
    monkeypatch.setattr(search_mod, "make_fetcher", scripted.make)
    monkeypatch.setattr(search_mod.net_transport, "tor_active", lambda: tor)
    return scripted, search_mod.DuckDuckGoHtmlProvider()


def test_tor_bot_check_retries_on_fresh_circuits_then_succeeds(monkeypatch):
    scripted, ddg = _ddg(monkeypatch, [BOT_PAGE, BOT_PAGE, RESULTS_PAGE], tor=True)
    out = ddg.search("uniswap router sepolia")
    assert "Example" in str(out)
    assert scripted.isolations[0] is None  # first try: this run's own circuit
    assert all(scripted.isolations[1:]) and len(set(scripted.isolations[1:])) == 2  # then a new circuit each time


def test_tor_bot_check_gives_up_after_the_attempt_limit(monkeypatch):
    n = search_mod.DuckDuckGoHtmlProvider.TOR_ATTEMPTS
    scripted, ddg = _ddg(monkeypatch, [BOT_PAGE] * n, tor=True)
    with pytest.raises(ModuleError) as exc:
        ddg.search("q")
    assert exc.value.code == "search_blocked"
    assert len(scripted.isolations) == n
    assert "SearXNG" in exc.value.message


def test_direct_mode_never_retries(monkeypatch):
    scripted, ddg = _ddg(monkeypatch, [BOT_PAGE, RESULTS_PAGE], tor=False)
    with pytest.raises(ModuleError) as exc:
        ddg.search("q")
    assert exc.value.code == "search_blocked"
    assert len(scripted.isolations) == 1


def test_no_retry_when_the_user_already_allowed_own_ip_for_duckduckgo(monkeypatch):
    scripted, ddg = _ddg(monkeypatch, [BOT_PAGE, RESULTS_PAGE], tor=True)
    monkeypatch.setattr(search_mod.net_transport, "own_ip_allowed", lambda host: host == "html.duckduckgo.com")
    with pytest.raises(ModuleError):
        ddg.search("q")
    assert len(scripted.isolations) == 1


def test_own_ip_allowed_reads_the_per_prompt_answer(monkeypatch):
    with net_transport.run_scope(None, None):
        assert net_transport.own_ip_allowed("html.duckduckgo.com") is False
        net_transport._STATE.run_allowed_hosts.add("html.duckduckgo.com")
        assert net_transport.own_ip_allowed("HTML.duckduckgo.com") is True
    assert net_transport.own_ip_allowed("html.duckduckgo.com") is False


def test_model_list_requests_do_not_name_the_app():
    from access_layer.app import model_catalog

    assert model_catalog._USER_AGENT == default_headers()["User-Agent"]
    assert "access" not in model_catalog._USER_AGENT.lower()


def test_unknown_encoding_error_does_not_echo_a_long_header():
    with pytest.raises(ModuleError) as exc:
        _fetch(_Opener(b"\x00", {"Content-Encoding": "x" * 5000}))("https://example.com/")
    assert exc.value.code == "bad_encoding" and len(exc.value.message) < 200


def test_injected_fetcher_is_called_once(monkeypatch):
    monkeypatch.setattr(search_mod.net_transport, "tor_active", lambda: True)
    calls = []
    ddg = search_mod.DuckDuckGoHtmlProvider(fetcher=lambda u: calls.append(u) or BOT_PAGE)
    with pytest.raises(ModuleError):
        ddg.search("q")
    assert len(calls) == 1


def test_fresh_isolation_reaches_the_tor_opener(monkeypatch):
    seen = []
    monkeypatch.setattr(net_transport, "urlopen", lambda *a, **kw: seen.append(kw.get("isolation")))
    fetch_mod._build_default_opener(None, lambda _h: ["93.184.216.34"], purpose="web search DuckDuckGo",
                                    isolation="abc123").open("https://example.com/")
    assert seen == ["abc123"]
