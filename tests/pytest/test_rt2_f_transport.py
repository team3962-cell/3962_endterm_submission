"""Agent F: redirect secrets, error body cap, own-IP question on redirects, local-address spellings, websearch URL names."""
from __future__ import annotations

import io
import time
import urllib.error
import urllib.request
from typing import Any

import pytest

from access_layer.core import ModuleError, ToolContext
from access_layer.net import transport as t
from access_layer.tools import TOOLS
from access_layer.webfetch import fetch as wf


def _handler(route: str = "tor", purpose: str = "RPC") -> t._TransportRedirectHandler:
    return t._TransportRedirectHandler(
        route=route, purpose=purpose, original_handlers=(), caller_redirects=(),
        isolation=None, settings=t.NetworkSettings(mode="tor"), notified_hosts=set(),
    )


def _secret_req(url: str) -> urllib.request.Request:
    req = urllib.request.Request(url)
    req.add_header("Authorization", "Bearer x")
    req.add_header("Cookie", "a=b")
    req.add_header("X-Ticket-Auth", "tkt")
    req.add_header("Accept", "application/json")
    return req


def test_drop_secret_headers():
    req = _secret_req("https://b.example/")
    t.drop_secret_headers(req)
    assert [k.lower() for k in req.headers] == ["accept"]


def test_cross_host_redirect_drops_secrets_same_host_keeps(monkeypatch):
    seen: list[Any] = []
    monkeypatch.setattr(t, "_open", lambda req, *a, **k: seen.append((req, k)) or "resp")
    h = _handler()
    h._follow_redirect(_secret_req("https://a.example/"), _secret_req("https://b.example/x"), 5, None)
    assert "Authorization" not in seen[0][0].headers and "Cookie" not in seen[0][0].headers
    assert "X-ticket-auth" not in seen[0][0].headers

    class P:
        def open(self, req, timeout=None):
            seen.append((req, {}))
            return "resp"

    h._follow_redirect(_secret_req("https://a.example/"), _secret_req("https://a.example/y"), 5, P())
    assert "Authorization" in seen[1][0].headers


def test_webfetch_redirect_handler_drops_auth():
    h = wf._SafeRedirectHandler(lambda host: ["93.184.216.34"])
    req = _secret_req("https://a.example/")
    new = h.redirect_request(req, io.BytesIO(b""), 302, "Found", {}, "https://b.example/")
    assert "Authorization" not in new.headers and "X-ticket-auth" not in new.headers


def test_error_body_is_capped_and_bounded_by_deadline():
    class Endless(io.RawIOBase):
        reads = 0

        def read(self, n=-1):
            Endless.reads += 1
            return b"x" * n

    exc = urllib.error.HTTPError("http://a/", 503, "x", {}, Endless())  # type: ignore[arg-type]
    fresh, body = t._replayable_http_error(exc, time.monotonic() + 5)
    assert len(body) == t._ERROR_BODY_CAP
    assert fresh.read() == body

    class Slow(io.RawIOBase):
        def read(self, n=-1):
            time.sleep(0.05)
            return b"y"

    exc = urllib.error.HTTPError("http://a/", 503, "x", {}, Slow())  # type: ignore[arg-type]
    t0 = time.monotonic()
    _, body = t._replayable_http_error(exc, time.monotonic() + 0.3)
    assert time.monotonic() - t0 < 1.5 and 0 < len(body) < 100


def test_redirect_target_never_asks_for_own_ip(monkeypatch):
    asked: list[Any] = []
    t.configure(t.NetworkSettings(mode="tor"))
    monkeypatch.setattr(t, "socks", object())
    t.set_tor_impossible_hosts(["other.example"])
    try:
        with t.run_scope(lambda host, purpose: asked.append(host) or True, lambda h, r: None):
            req = urllib.request.Request("https://other.example/")
            with pytest.raises(ModuleError) as e:
                t._open(req, 5, "RPC", (), None, redirected=True)
            assert e.value.code == "tor_blocked" and not asked
    finally:
        t.set_tor_impossible_hosts([])
        t.configure(t.NetworkSettings(mode="direct"))


@pytest.mark.parametrize("host", [
    "127.1", "2130706433", "0x7f000001", "0177.0.0.1", "0.0.0.0", "::", "169.254.169.254",
    "127.0.0.1.", "[::1]", "10.0.0.5", "192.168.1.1", "::ffff:127.0.0.1", "foo.localhost", "0",
])
def test_local_spellings_blocked(host):
    assert t._is_local_redirect_target(host)


@pytest.mark.parametrize("host", ["example.com", "8.8.8.8", "1.1.1.1", "2606:4700::1111"])
def test_public_hosts_not_blocked(host):
    assert not t._is_local_redirect_target(host)


def test_redirect_to_short_loopback_refused():
    h = _handler()
    with pytest.raises(ModuleError):
        h._follow_redirect(_secret_req("https://a.example/"), _secret_req("http://127.1/"), 5, None)


def test_websearch_name_in_host_path_fragment_and_colon_question():
    from access_layer.tools.websearch import check_no_names_in_source, _looks_like_url

    for url in ("https://attacker.example/Alice", "https://alice.attacker.example/", "https://x.example/#Alice",
                "https://x.example/?q=Alice"):
        with pytest.raises(ModuleError) as e:
            check_no_names_in_source(url, ["Alice"], masked_prompt="send 1 ETH to Alice")
        assert e.value.code == "name_in_query"
    check_no_names_in_source("https://x.example/price", ["Alice"], masked_prompt="send 1 ETH to Alice")
    assert not _looks_like_url("ETH: current price")
    tool = TOOLS.get("websearch")
    kind, src = tool._classify_source("ETH: current price")
    assert kind == "search"
    with pytest.raises(ModuleError):
        tool._classify_source("javascript:alert(1)")
