"""FIX44 core: the network layer sends remote requests through Tor (a fake local SOCKS5 server here)."""
from __future__ import annotations

import socket
import urllib.error
import urllib.request
from typing import Any, Iterator

import pytest

from access_layer.core import ModuleError
from access_layer.net import transport as t

from fake_socks import FakeSocks, http_response

CLOUDFLARE_403 = http_response(403, b"<html><title>Attention Required! | Cloudflare</title></html>", {"Server": "cloudflare"})


@pytest.fixture
def socks_srv() -> Iterator[FakeSocks]:
    srv = FakeSocks()
    yield srv
    srv.close()


@pytest.fixture
def tor(socks_srv: FakeSocks) -> Iterator[FakeSocks]:
    t.configure(t.parse_network_settings({"mode": "tor", "socks": socks_srv.url}))
    t.new_run_isolation()
    yield socks_srv
    t.configure(t.NetworkSettings(mode="direct"))


def _guard_direct(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any socket connect or DNS lookup to a non-loopback place fails the test."""
    real_connect = socket.socket.connect
    real_getaddrinfo = socket.getaddrinfo

    def connect(self: socket.socket, address: Any) -> Any:
        host = address[0] if isinstance(address, tuple) else str(address)
        if host not in ("127.0.0.1", "::1", "localhost"):
            raise AssertionError(f"direct connection to {address}")
        return real_connect(self, address)

    def getaddrinfo(host: Any, *a: Any, **k: Any) -> Any:
        if host not in ("127.0.0.1", "::1", "localhost", None):
            raise AssertionError(f"local DNS lookup for {host}")
        return real_getaddrinfo(host, *a, **k)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


def test_remote_request_goes_through_tor_with_remote_dns(tor: FakeSocks, monkeypatch: pytest.MonkeyPatch) -> None:
    _guard_direct(monkeypatch)
    seen: list[tuple[str, str]] = []
    with t.run_scope(None, lambda host, route: seen.append((host, route))):
        with t.urlopen("http://api.example.test/v1/x", timeout=5, purpose="cloud model") as resp:
            assert resp.read() == b"ok"
    c = tor.connects[0]
    assert (c.host, c.port, c.hostname_sent) == ("api.example.test", 80, True)
    assert c.username  # circuit credential
    assert seen == [("api.example.test", "tor")]


def test_https_target_is_also_sent_by_name_through_tor(tor: FakeSocks, monkeypatch: pytest.MonkeyPatch) -> None:
    _guard_direct(monkeypatch)
    with pytest.raises(Exception):  # the fake server does not speak TLS
        t.urlopen("https://generativelanguage.googleapis.com/v1beta/models", timeout=5, purpose="model list")
    assert [(c.host, c.port, c.hostname_sent) for c in tor.connects][:1] == [
        ("generativelanguage.googleapis.com", 443, True)
    ]


def test_loopback_stays_direct(tor: FakeSocks) -> None:
    local = FakeSocks()  # used here as a plain HTTP server would be: we only need a refused/odd answer
    try:
        with pytest.raises(Exception):
            t.urlopen(f"http://127.0.0.1:{local.port}/v1/models", timeout=3, purpose="local model")
    finally:
        local.close()
    assert tor.connects == []  # nothing went to the Tor port


def test_tor_down_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()  # nothing listens here now
    t.configure(t.parse_network_settings({"mode": "tor", "socks": f"socks5h://127.0.0.1:{port}"}))
    try:
        with pytest.raises(ModuleError) as e:
            t.urlopen("http://api.example.test/", timeout=3, purpose="cloud model")
        assert e.value.code == "tor_unavailable"
    finally:
        t.configure(t.NetworkSettings(mode="direct"))


def test_ordinary_http_error_passes_through_with_body(tor: FakeSocks) -> None:
    tor.responses = [http_response(404, b'{"error":"nope"}')]
    with pytest.raises(urllib.error.HTTPError) as e:
        t.urlopen("http://api.example.test/", timeout=5, purpose="cloud model")
    assert e.value.code == 404 and e.value.read() == b'{"error":"nope"}'
    assert len(tor.connects) == 1  # no retry for an ordinary error


class _DirectStub:
    def __init__(self, calls: list[str]) -> None:
        self.calls = calls

    def open(self, req: urllib.request.Request, timeout: Any = None) -> Any:
        self.calls.append(req.full_url)
        return _Resp()


class _Resp:
    def read(self, *a: Any) -> bytes:
        return b"direct"

    def __enter__(self) -> "_Resp":
        return self

    def __exit__(self, *a: Any) -> None:
        return None


def test_blocked_retries_new_circuit_then_asks_yes(tor: FakeSocks, monkeypatch: pytest.MonkeyPatch) -> None:
    tor.responses = [CLOUDFLARE_403]
    direct: list[str] = []
    monkeypatch.setattr(t, "_direct_opener", lambda handlers: _DirectStub(direct))
    asked: list[tuple[str, str]] = []
    routes: list[tuple[str, str]] = []
    with t.run_scope(lambda host, purpose: asked.append((host, purpose)) or True, lambda h, r: routes.append((h, r))):
        with t.urlopen("http://search.example.test/q", timeout=5, purpose="web search Tavily") as resp:
            assert resp.read() == b"direct"
    assert len(tor.connects) == 2 and tor.connects[0].username != tor.connects[1].username  # new circuit
    assert asked == [("search.example.test", "web search Tavily")]
    assert direct == ["http://search.example.test/q"] and routes == [("search.example.test", "own_ip")]


def test_blocked_answer_no_fails_and_is_remembered_for_prompt(tor: FakeSocks, monkeypatch: pytest.MonkeyPatch) -> None:
    tor.responses = [CLOUDFLARE_403]
    direct: list[str] = []
    monkeypatch.setattr(t, "_direct_opener", lambda handlers: _DirectStub(direct))
    asked: list[str] = []
    with t.run_scope(lambda host, purpose: asked.append(host) or False, None):
        for _ in range(3):
            with pytest.raises(ModuleError) as e:
                t.urlopen("http://search.example.test/q", timeout=5, purpose="web search")
            assert e.value.code == "tor_blocked"
    assert asked == ["search.example.test"]  # asked once in this prompt; subsequent calls fail without asking
    assert direct == []


def test_blocked_answer_yes_covers_all_requests_in_prompt_and_resets_next_prompt(
    tor: FakeSocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    tor.responses = [CLOUDFLARE_403]
    direct: list[str] = []
    monkeypatch.setattr(t, "_direct_opener", lambda handlers: _DirectStub(direct))
    asked: list[tuple[str, str]] = []
    routes: list[tuple[str, str]] = []
    with t.run_scope(lambda host, purpose: asked.append((host, purpose)) or True, lambda h, r: routes.append((h, r))):
        for i in range(5):
            with t.urlopen(f"http://rpc.example.test/{i}", timeout=5, purpose="RPC") as resp:
                assert resp.read() == b"direct"
    assert asked == [("rpc.example.test", "RPC")]  # exactly 1 question for all 5 requests
    assert len(direct) == 5
    assert routes == [("rpc.example.test", "own_ip")] * 5
    assert len(tor.connects) == 2  # only the initial 2 attempts before asking

    # New prompt -> asked again (nothing stored across prompts)
    t.new_run_isolation()
    with t.run_scope(lambda host, purpose: asked.append((host, purpose)) or True, lambda h, r: routes.append((h, r))):
        with t.urlopen("http://rpc.example.test/next", timeout=5, purpose="RPC") as resp:
            assert resp.read() == b"direct"
    assert len(asked) == 2


def test_two_blocked_hosts_in_one_prompt_ask_once_each(tor: FakeSocks, monkeypatch: pytest.MonkeyPatch) -> None:
    tor.responses = [CLOUDFLARE_403]
    direct: list[str] = []
    monkeypatch.setattr(t, "_direct_opener", lambda handlers: _DirectStub(direct))
    asked: list[str] = []
    with t.run_scope(lambda host, purpose: asked.append(host) or True, None):
        for host in ("a.example.test", "b.example.test", "a.example.test", "b.example.test"):
            with t.urlopen(f"http://{host}/x", timeout=5, purpose="RPC") as resp:
                assert resp.read() == b"direct"
    assert asked == ["a.example.test", "b.example.test"]
    assert len(direct) == 4


def test_tor_impossible_host_skips_socks_completely_and_asks_once(
    tor: FakeSocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    direct: list[str] = []
    monkeypatch.setattr(t, "_direct_opener", lambda handlers: _DirectStub(direct))
    t.set_tor_impossible_hosts(["eth-sepolia-testnet.api.pocket.network"])
    try:
        asked: list[tuple[str, str]] = []
        routes: list[tuple[str, str]] = []
        with t.run_scope(
            lambda host, purpose: asked.append((host, purpose)) or True,
            lambda h, r: routes.append((h, r)),
        ):
            for i in range(3):
                with t.urlopen(
                    f"http://eth-sepolia-testnet.api.pocket.network/{i}", timeout=5, purpose="RPC"
                ) as resp:
                    assert resp.read() == b"direct"
        assert tor.connects == []  # zero SOCKS connection attempts
        assert asked == [("eth-sepolia-testnet.api.pocket.network", "RPC")]
        assert len(direct) == 3
        assert routes == [("eth-sepolia-testnet.api.pocket.network", "own_ip")] * 3
    finally:
        t.set_tor_impossible_hosts(())


def test_tor_impossible_host_outside_run_skips_tor_and_direct_with_clear_code(
    tor: FakeSocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(t, "_direct_opener", lambda handlers: (_ for _ in ()).throw(AssertionError("direct!")))
    t.set_tor_impossible_hosts(["eth-sepolia-testnet.api.pocket.network"])
    try:
        with pytest.raises(ModuleError) as e:
            t.urlopen("http://eth-sepolia-testnet.api.pocket.network/", timeout=5, purpose="RPC")
        assert e.value.code == "tor_impossible"
        assert tor.connects == []
    finally:
        t.set_tor_impossible_hosts(())


def test_tor_impossible_host_with_never_fallback_fails_tor_blocked_without_socks(
    socks_srv: FakeSocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(t, "_direct_opener", lambda handlers: (_ for _ in ()).throw(AssertionError("direct!")))
    t.configure(t.parse_network_settings({"mode": "tor", "socks": socks_srv.url, "own_ip_fallback": "never"}))
    t.set_tor_impossible_hosts(["eth-sepolia-testnet.api.pocket.network"])
    try:
        asked: list[str] = []
        with t.run_scope(lambda h, p: asked.append(h) or True, None):
            with pytest.raises(ModuleError) as e:
                t.urlopen("http://eth-sepolia-testnet.api.pocket.network/", timeout=5, purpose="RPC")
        assert e.value.code == "tor_blocked"
        assert asked == []
        assert socks_srv.connects == []
    finally:
        t.set_tor_impossible_hosts(())
        t.configure(t.NetworkSettings(mode="direct"))


def test_learned_tor_impossible_after_two_blocks_in_prompt(
    tor: FakeSocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    # First request: circuit 1 blocked (403), circuit 2 blocked (403) -> learned as Tor-impossible.
    # Second request (with own_ip_fallback="never" or asker=None): skips Tor completely (0 new SOCKS connects).
    tor.responses = [CLOUDFLARE_403]
    t.configure(t.parse_network_settings({"mode": "tor", "socks": tor.url, "own_ip_fallback": "never"}))
    with t.run_scope(None, None):
        with pytest.raises(ModuleError) as e1:
            t.urlopen("http://flaky.example.test/1", timeout=5, purpose="RPC")
        assert e1.value.code == "tor_blocked"
        assert len(tor.connects) == 2
        with pytest.raises(ModuleError) as e2:
            t.urlopen("http://flaky.example.test/2", timeout=5, purpose="RPC")
        assert e2.value.code in ("tor_blocked", "tor_impossible")
        assert len(tor.connects) == 2  # no further Tor attempts in this prompt


def test_concurrent_requests_to_same_blocked_host_ask_once(
    tor: FakeSocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    tor.responses = [CLOUDFLARE_403]
    direct: list[str] = []
    monkeypatch.setattr(t, "_direct_opener", lambda handlers: _DirectStub(direct))
    asked: list[str] = []
    gate = threading.Barrier(3)

    def slow_asker(host: str, purpose: str) -> bool:
        asked.append(host)
        threading.Event().wait(0.05)
        return True

    t.set_tor_impossible_hosts(["concurrent.example.test"])
    results: list[bytes] = []
    errors: list[BaseException] = []

    def worker(idx: int) -> None:
        try:
            gate.wait(2.0)
            with t.urlopen(f"http://concurrent.example.test/{idx}", timeout=5, purpose="RPC") as resp:
                results.append(resp.read())
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    try:
        with t.run_scope(slow_asker, None):
            threads = [threading.Thread(target=worker, args=(i,)) for i in range(3)]
            for th in threads:
                th.start()
            for th in threads:
                th.join(5.0)
        assert not errors
        assert results == [b"direct", b"direct", b"direct"]
        assert asked == ["concurrent.example.test"]
    finally:
        t.set_tor_impossible_hosts(())


def test_never_and_no_run_do_not_ask(socks_srv: FakeSocks, monkeypatch: pytest.MonkeyPatch) -> None:
    socks_srv.responses = [http_response(429, b"slow down")]
    monkeypatch.setattr(t, "_direct_opener", lambda handlers: (_ for _ in ()).throw(AssertionError("direct!")))
    t.configure(t.parse_network_settings({"mode": "tor", "socks": socks_srv.url, "own_ip_fallback": "never"}))
    try:
        asked: list[str] = []
        with t.run_scope(lambda h, p: asked.append(h) or True, None):
            with pytest.raises(ModuleError) as e:
                t.urlopen("http://api.example.test/", timeout=5, purpose="x")
        assert e.value.code == "tor_blocked" and asked == []
        t.configure(t.parse_network_settings({"mode": "tor", "socks": socks_srv.url, "own_ip_fallback": "ask"}))
        with pytest.raises(ModuleError) as e2:  # no run in progress: nobody to ask
            t.urlopen("http://api.example.test/", timeout=5, purpose="x")
        assert e2.value.code == "tor_blocked"
    finally:
        t.configure(t.NetworkSettings(mode="direct"))


def test_runs_and_keys_get_separate_circuits(tor: FakeSocks) -> None:
    with t.run_scope(None, None):
        t.urlopen("http://a.example.test/", timeout=5, purpose="x").read()
        t.urlopen("http://a.example.test/", timeout=5, purpose="x").read()
    t.new_run_isolation()
    with t.run_scope(None, None):
        t.urlopen("http://a.example.test/", timeout=5, purpose="x").read()
        t.urlopen("http://station.example.test/", timeout=5, purpose="zk", isolation=t.fresh_isolation()).read()
        t.urlopen("http://station.example.test/", timeout=5, purpose="zk", isolation=t.fresh_isolation()).read()
    users = [c.username for c in tor.connects]
    assert users[0] == users[1]  # same run, same host: same circuit
    assert len({users[1], users[2], users[3], users[4]}) == 4  # new run, and each key, get their own


def test_direct_mode_sends_from_own_ip(socks_srv: FakeSocks, monkeypatch: pytest.MonkeyPatch) -> None:
    direct: list[str] = []
    monkeypatch.setattr(t, "_direct_opener", lambda handlers: _DirectStub(direct))
    t.configure(t.parse_network_settings({"mode": "direct"}))
    routes: list[tuple[str, str]] = []
    with t.run_scope(None, lambda h, r: routes.append((h, r))):
        t.urlopen("http://api.example.test/", timeout=5, purpose="x").read()
    assert direct and socks_srv.connects == [] and routes == [("api.example.test", "own_ip")]


def test_opener_keeps_caller_handlers(tor: FakeSocks) -> None:
    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a: Any, **k: Any) -> None:
            return None

    tor.responses = [http_response(302, b"", {"Location": "http://elsewhere.example.test/"})]
    opener = t.build_opener(_NoRedirect(), purpose="cloud model")
    with pytest.raises(urllib.error.HTTPError) as e:
        opener.open(urllib.request.Request("http://api.example.test/"), timeout=5)
    assert e.value.code == 302
    assert [c.host for c in tor.connects] == ["api.example.test"]  # the redirect was not followed


@pytest.mark.parametrize(
    "raw, code",
    [
        ({"mode": "proxy"}, "bad_network_settings"),
        ({"socks": "socks5://127.0.0.1:9050"}, "bad_network_settings"),  # local DNS: refused
        ({"socks": "http://127.0.0.1:9050"}, "bad_network_settings"),
        ({"socks": "socks5h://127.0.0.1"}, "bad_network_settings"),
        ({"own_ip_fallback": "always"}, "bad_network_settings"),
        ({"extra": 1}, "bad_network_settings"),
        ("tor", "bad_network_settings"),
    ],
)
def test_bad_settings_refused(raw: Any, code: str) -> None:
    with pytest.raises(ModuleError) as e:
        t.parse_network_settings(raw)
    assert e.value.code == code


def test_settings_defaults_to_tor() -> None:
    s = t.parse_network_settings(None)
    assert (s.mode, s.socks, s.own_ip_fallback) == ("tor", "socks5h://127.0.0.1:9050", "ask")
    assert t.parse_network_settings({"socks": "socks5h://127.0.0.1:9150"}).socks_port == 9150


def test_caller_http_or_proxy_handlers_cannot_bypass_tor(tor: FakeSocks, monkeypatch: pytest.MonkeyPatch) -> None:
    _guard_direct(monkeypatch)
    handlers = (
        urllib.request.HTTPHandler(),
        urllib.request.HTTPSHandler(),
        urllib.request.ProxyHandler({"http": "http://10.0.0.1:3128", "https": "http://10.0.0.1:3128"}),
    )
    with t.urlopen("http://api.example.test/", timeout=5, purpose="x", handlers=handlers) as resp:
        assert resp.read() == b"ok"
    assert [c.host for c in tor.connects] == ["api.example.test"]


# ---------- every outbound path, through Tor, by hostname, no direct connection, no local DNS ----------


def _attempt(fn: Any) -> None:
    try:
        fn()
    except Exception:  # noqa: BLE001 - the fake SOCKS server is not the real service; we check routing only
        pass


def test_every_outbound_path_goes_through_tor(tor: FakeSocks, monkeypatch: pytest.MonkeyPatch) -> None:
    _guard_direct(monkeypatch)
    from access_layer.app import model_catalog, oa_tickets
    from access_layer.core.rpc import HttpRpcClient
    from access_layer.front.llm import make_llm
    from access_layer.webfetch.fetch import http_request, make_fetcher
    from access_layer.webfetch.search import DuckDuckGoHtmlProvider

    paths = {
        "cloud model": lambda: make_llm("https://api.openai.com/v1", "gpt-6.1-terra", "sk-test", temperature=None)(
            [{"role": "user", "content": "hi"}]
        ),
        "model list": lambda: model_catalog.list_oa_models(),
        "OA ticket station": lambda: oa_tickets._http_json("GET", "https://org.openanonymity.ai/chat/model-tickets", None, 5),
        "RPC": lambda: HttpRpcClient("https://ethereum-sepolia-rpc.publicnode.com", timeout=5).call("eth_chainId", []),
        "web search": lambda: DuckDuckGoHtmlProvider().search("ethereum"),
        "page fetch": lambda: make_fetcher(timeout=5)("https://example.org/page"),
        "web search API": lambda: http_request("https://api.tavily.com/search", method="POST", body=b"{}", timeout=5),
    }
    for name, fn in paths.items():
        before = len(tor.connects)
        _attempt(fn)
        new = tor.connects[before:]
        assert new, f"{name}: nothing went through Tor"
        assert all(c.hostname_sent for c in new), f"{name}: an address was resolved locally"


def test_fetch_in_tor_mode_refuses_local_names_without_dns(tor: FakeSocks, monkeypatch: pytest.MonkeyPatch) -> None:
    _guard_direct(monkeypatch)
    from access_layer.webfetch.fetch import make_fetcher

    fetch = make_fetcher(timeout=5)
    for url in ("http://router.local/", "http://intranet/", "http://db.internal/", "http://127.0.0.1:8080/", "http://10.0.0.5/", "http://localhost/"):
        with pytest.raises(ModuleError) as e:
            fetch(url)
        assert e.value.code == "blocked_host", url
    assert tor.connects == []  # refused before anything was sent


def test_pysocks_missing_in_tor_mode_refuses_and_direct_still_works(monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    monkeypatch.setattr(t, "socks", None)
    t.configure(t.parse_network_settings({"mode": "tor"}))
    try:
        with pytest.raises(ModuleError) as exc:
            t.urlopen("http://api.example.test/", timeout=3, purpose="cloud model")
        assert exc.value.code == "pysocks_missing"
        assert exc.value.message == t.PYSOCKS_MISSING_MESSAGE

        started = time.monotonic()
        ok, detail = t.check_tor()
        assert ok is False
        assert detail == t.PYSOCKS_MISSING_MESSAGE
        assert (time.monotonic() - started) < 1.0

        direct: list[str] = []
        monkeypatch.setattr(t, "_direct_opener", lambda handlers: _DirectStub(direct))
        t.configure(t.NetworkSettings(mode="direct"))
        with t.urlopen("http://api.example.test/ok", timeout=3, purpose="cloud model") as resp:
            assert resp.read() == b"direct"
        assert direct == ["http://api.example.test/ok"]
    finally:
        t.configure(t.NetworkSettings(mode="direct"))


def test_probe_socks_closed_port_returns_false_quickly() -> None:
    import time

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    t.configure(t.parse_network_settings({"mode": "tor", "socks": f"socks5h://127.0.0.1:{port}"}))
    try:
        started = time.monotonic()
        ok, detail = t.probe_socks(timeout=1.0)
        elapsed = time.monotonic() - started
        assert ok is False
        assert detail == f"NOT reachable at 127.0.0.1:{port}"
        assert elapsed < 1.5
    finally:
        t.configure(t.NetworkSettings(mode="direct"))


def test_probe_socks_against_fake_socks_succeeds(tor: FakeSocks) -> None:
    ok, detail = t.probe_socks(timeout=2.0)
    assert ok is True
    assert detail == f"running at 127.0.0.1:{tor.port}"
