"""FIX74 regression tests: network transport and egress panel (D-1, D-2, D-3, D-5, D-6, D-7, E-1, E-2, G-3)."""
from __future__ import annotations

import base64
import hashlib
import http.server
import json
import socket
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Iterator

import pytest
from Crypto.PublicKey import RSA

from access_layer.app import model_catalog, oa_tickets
from access_layer.app.egress import EgressRecorder, is_loopback_host
from access_layer.app.session import _read_llama_context_size
from access_layer.core import ModuleError
from access_layer.core.rpc import HttpRpcClient
from access_layer.net import transport as t
from access_layer.webfetch.fetch import make_fetcher

from fake_socks import FakeSocks, http_response


class _BodyDrainingFakeSocks(FakeSocks):
    """FakeSocks that also drains any POST request body so Windows loopback never RSTs the client."""

    def _handle(self, conn: socket.socket) -> None:
        import struct

        try:
            conn.settimeout(5)
            ver, nmethods = self._recv(conn, 2)
            methods = self._recv(conn, nmethods)
            username = ""
            if 2 in methods:
                conn.sendall(b"\x05\x02")
                _v, ulen = self._recv(conn, 2)
                username = self._recv(conn, ulen).decode()
                (plen,) = self._recv(conn, 1)
                self._recv(conn, plen)
                conn.sendall(b"\x01\x00")
            else:
                conn.sendall(b"\x05\x00")
            _v, _cmd, _rsv, atyp = self._recv(conn, 4)
            if atyp == 3:
                (ln,) = self._recv(conn, 1)
                host = self._recv(conn, ln).decode()
                hostname_sent = True
            elif atyp == 1:
                host = socket.inet_ntoa(self._recv(conn, 4))
                hostname_sent = False
            else:
                host = socket.inet_ntop(socket.AF_INET6, self._recv(conn, 16))
                hostname_sent = False
            (port,) = struct.unpack("!H", self._recv(conn, 2))
            from fake_socks import Connect

            self.connects.append(Connect(username, host, port, hostname_sent))
            conn.sendall(b"\x05\x00\x00\x01" + socket.inet_aton("127.0.0.1") + struct.pack("!H", port))
            data = b""
            while b"\r\n\r\n" not in data and len(data) < 65536:
                chunk = conn.recv(4096)
                if not chunk or (not data and chunk[:1] == b"\x16"):
                    break
                data += chunk
            if b"\r\n\r\n" in data:
                head_bytes, rest = data.split(b"\r\n\r\n", 1)
                content_length = 0
                for line in head_bytes.decode("latin-1", "replace").split("\r\n")[1:]:
                    if line.lower().startswith("content-length:"):
                        try:
                            content_length = int(line.split(":", 1)[1].strip())
                        except ValueError:
                            content_length = 0
                while len(rest) < content_length:
                    chunk = conn.recv(min(4096, content_length - len(rest)))
                    if not chunk:
                        break
                    rest += chunk
            if data.startswith((b"GET", b"POST", b"HEAD", b"PUT")):
                idx = min(self._served, len(self.responses) - 1)
                self._served += 1
                conn.sendall(self.responses[idx])
        except Exception:  # noqa: BLE001
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass


@pytest.fixture
def socks_srv() -> Iterator[FakeSocks]:
    srv = _BodyDrainingFakeSocks()
    yield srv
    srv.close()


@pytest.fixture
def tor(socks_srv: FakeSocks) -> Iterator[FakeSocks]:
    t.configure(t.parse_network_settings({"mode": "tor", "socks": socks_srv.url}))
    t.new_run_isolation()
    yield socks_srv
    t.configure(t.NetworkSettings(mode="direct"))


def _guard_direct(monkeypatch: pytest.MonkeyPatch, *, allow_ports: set[int] | None = None) -> None:
    """Fail if any socket connect or DNS lookup escapes loopback (or hits a disallowed port)."""
    real_connect = socket.socket.connect
    real_getaddrinfo = socket.getaddrinfo
    real_gethostbyname = socket.gethostbyname

    def connect(self: socket.socket, address: Any) -> Any:
        host = address[0] if isinstance(address, tuple) else str(address)
        port = address[1] if isinstance(address, tuple) and len(address) > 1 else None
        if host not in ("127.0.0.1", "::1", "localhost"):
            raise AssertionError(f"direct connection to {address}")
        if allow_ports is not None and port not in allow_ports:
            raise AssertionError(f"unexpected loopback connection to port {port} (allowed: {allow_ports})")
        return real_connect(self, address)

    def getaddrinfo(host: Any, *a: Any, **k: Any) -> Any:
        if host not in ("127.0.0.1", "::1", "localhost", None):
            raise AssertionError(f"local DNS lookup (getaddrinfo) for {host}")
        return real_getaddrinfo(host, *a, **k)

    def gethostbyname(host: Any) -> Any:
        if host not in ("127.0.0.1", "localhost"):
            raise AssertionError(f"local DNS lookup (gethostbyname) for {host}")
        return real_gethostbyname(host)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(socket, "gethostbyname", gethostbyname)


class _LocalHttpServer:
    """Minimal loopback HTTP server capturing incoming requests."""

    def __init__(self, handler_fn: Any) -> None:
        self.requests: list[tuple[str, str, dict[str, str]]] = []
        outer = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                outer.requests.append(("GET", self.path, {k.lower(): v for k, v in self.headers.items()}))
                status, body = handler_fn("GET", self.path, b"")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length else b""
                outer.requests.append(("POST", self.path, {k.lower(): v for k, v in self.headers.items()}))
                status, body = handler_fn("POST", self.path, raw)
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return None

        self._srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = self._srv.server_address[1]
        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._srv.shutdown()
        self._srv.server_close()


class _FakeFtpListener:
    """Loopback TCP listener recording whether any direct FTP connection arrives."""

    def __init__(self) -> None:
        self.connections = 0
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._sock.listen(5)
        self._stop = False
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while not self._stop:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            self.connections += 1
            try:
                conn.sendall(b"421 bye\r\n")
            except OSError:
                pass
            conn.close()

    def close(self) -> None:
        self._stop = True
        try:
            self._sock.close()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# D-1 (High): non-http(s) redirects refused; no FTP/File/Data handlers
# ---------------------------------------------------------------------------


def test_d1_openers_omit_ftp_file_data_handlers(tor: FakeSocks) -> None:
    disallowed = (urllib.request.FTPHandler, urllib.request.FileHandler, urllib.request.DataHandler)
    caller_bad = (urllib.request.FTPHandler(), urllib.request.FileHandler(), urllib.request.DataHandler())

    direct = t._direct_opener(caller_bad)
    assert not any(isinstance(h, disallowed) for h in direct.handlers)
    assert not any(isinstance(h, urllib.request.ProxyHandler) for h in direct.handlers)

    tor_op = t._tor_opener(caller_bad, t.fresh_isolation(), t.current_settings())
    assert not any(isinstance(h, disallowed) for h in tor_op.handlers)
    assert not any(isinstance(h, urllib.request.ProxyHandler) for h in tor_op.handlers)


@pytest.mark.parametrize("url", ["ftp://attacker.example.test/x", "file:///etc/passwd", "data:text/plain,hi"])
def test_d1_direct_non_http_scheme_refused(tor: FakeSocks, monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    _guard_direct(monkeypatch, allow_ports={tor.port})
    with pytest.raises(ModuleError) as exc:
        t.urlopen(url, timeout=5, purpose="RPC")
    assert exc.value.code == "tor_blocked"
    assert tor.connects == []


@pytest.mark.parametrize(
    "location_tpl",
    [
        "ftp://unmask.attacker.example:{ftp_port}/x",
        "ftp://rpc.provider.example:{ftp_port}/same-host",
        "file:///etc/passwd",
        "data:text/html,<script>alert(1)</script>",
    ],
)
def test_d1_redirect_to_non_http_scheme_refused_for_all_callers(
    tor: FakeSocks, monkeypatch: pytest.MonkeyPatch, location_tpl: str
) -> None:
    ftp = _FakeFtpListener()
    try:
        _guard_direct(monkeypatch, allow_ports={tor.port})
        location = location_tpl.format(ftp_port=ftp.port)
        asked: list[tuple[str, str]] = []
        rec = EgressRecorder()

        callers = [
            (
                "urlopen",
                lambda: t.urlopen("http://rpc.provider.example/raw", timeout=5, purpose="RPC"),
                "tor_blocked",
            ),
            (
                "rpc",
                lambda: HttpRpcClient("http://rpc.provider.example/rpc", timeout=5).call("eth_chainId", []),
                "tor_blocked",
            ),
            (
                "model_catalog",
                lambda: model_catalog._http_get("http://api.provider.example/v1/models", {}, 5),
                "tor_blocked",
            ),
            (
                "oa_tickets",
                lambda: oa_tickets._http_json("GET", "http://org.station.example/chat/model-tickets", None, 5),
                "tor_blocked",
            ),
        ]

        with t.run_scope(lambda h, p: asked.append((h, p)) or True, rec.note_route):
            for name, fn, expected_code in callers:
                tor.connects.clear()
                tor.responses = [http_response(302, b"", {"Location": location})]
                with pytest.raises((ModuleError, oa_tickets.TicketRedeemError)) as exc:
                    fn()
                assert exc.value.code == expected_code, f"{name} got {exc.value!r}"
                assert len(tor.connects) == 1, f"{name} made {len(tor.connects)} Tor connects"
                assert ftp.connections == 0, f"{name} made a direct FTP connection!"

        assert asked == []
        assert not any(r["kind"] == "redirect" for r in rec.to_dict()["records"])
    finally:
        ftp.close()


# ---------------------------------------------------------------------------
# D-2: loopback and direct requests ignore HTTP(S)_PROXY; llama /props via transport
# ---------------------------------------------------------------------------


def test_d2_loopback_ignores_env_proxy_in_tor_and_direct_modes(
    tor: FakeSocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    srv = _LocalHttpServer(lambda _m, _p, _b: (200, b'{"default_generation_settings":{"n_ctx":16384}}'))
    try:
        monkeypatch.setenv("HTTP_PROXY", "http://10.0.0.1:3128")
        monkeypatch.setenv("HTTPS_PROXY", "http://10.0.0.1:3128")
        _guard_direct(monkeypatch, allow_ports={srv.port, tor.port})

        # Tor mode: loopback request goes directly to 127.0.0.1, never 10.0.0.1 or Tor.
        with t.urlopen(f"http://127.0.0.1:{srv.port}/v1/models", timeout=5, purpose="local model") as resp:
            assert b"16384" in resp.read()
        assert tor.connects == []

        # _read_llama_context_size goes through transport.urlopen (ignores proxy, sends GENERIC_USER_AGENT).
        n_ctx = _read_llama_context_size(f"http://127.0.0.1:{srv.port}/v1", timeout=5.0)
        assert n_ctx == 16384
        assert srv.requests[-1][1] == "/props"
        assert srv.requests[-1][2].get("user-agent") == t.GENERIC_USER_AGENT

        # Direct mode: loopback also ignores HTTP_PROXY.
        t.configure(t.NetworkSettings(mode="direct"))
        with t.urlopen(f"http://127.0.0.1:{srv.port}/v1/models", timeout=5, purpose="local model") as resp:
            assert b"16384" in resp.read()
    finally:
        srv.close()


# ---------------------------------------------------------------------------
# D-3 + E-1: per-host circuits in a run; fresh circuit outside run; redeem_ticket_code
# ---------------------------------------------------------------------------


def test_e1_d3_per_host_circuits_inside_run_and_fresh_outside_run(tor: FakeSocks) -> None:
    t.new_run_isolation()
    with t.run_scope(None, None):
        for url, purpose in (
            ("http://rpc.example.test/", "RPC"),
            ("http://model.example.test/", "cloud model"),
            ("http://search.example.test/", "web search DuckDuckGo"),
            ("http://rpc.example.test/second", "RPC"),
            ("http://model.example.test/second", "cloud model"),
        ):
            with t.urlopen(url, timeout=5, purpose=purpose) as resp:
                assert resp.read() == b"ok"

    run_users = [c.username for c in tor.connects]
    assert len(run_users) == 5
    # Same host inside the same run shares a circuit; different hosts get distinct circuits.
    assert run_users[0] == run_users[3]
    assert run_users[1] == run_users[4]
    assert len({run_users[0], run_users[1], run_users[2]}) == 3

    # Calls outside run_scope never reuse the prior run's circuits, and each call gets a fresh circuit.
    with t.urlopen("http://rpc.example.test/outside1", timeout=5, purpose="RPC") as resp:
        assert resp.read() == b"ok"
    with t.urlopen("http://rpc.example.test/outside2", timeout=5, purpose="RPC") as resp:
        assert resp.read() == b"ok"
    outside1, outside2 = tor.connects[5].username, tor.connects[6].username
    assert outside1 not in set(run_users)
    assert outside2 not in set(run_users)
    assert outside1 != outside2


def test_e1_cross_host_redirect_gets_destination_host_circuit(tor: FakeSocks) -> None:
    tor.responses = [
        http_response(302, b"", {"Location": "http://b.example.test/dest"}),
        http_response(200, b"done"),
    ]
    t.new_run_isolation()
    with t.run_scope(None, None):
        with t.urlopen("http://a.example.test/src", timeout=5, purpose="web page") as resp:
            assert resp.read() == b"done"
    assert [c.host for c in tor.connects] == ["a.example.test", "b.example.test"]
    assert tor.connects[0].username != tor.connects[1].username


def test_d3_redeem_ticket_code_uses_one_fresh_circuit_separate_from_last_run(
    tor: FakeSocks, tmp_path: Path
) -> None:
    # Step 1: run a prompt so run_credential is active for org.station.test.
    t.new_run_isolation()
    with t.run_scope(None, None):
        with t.urlopen("http://org.station.test/prior", timeout=5, purpose="OA ticket station") as resp:
            assert resp.read() == b"ok"
    prior_user = tor.connects[0].username

    # Step 2: redeem_ticket_code outside run_scope (GET public-key + POST alpha-register).
    key = RSA.generate(2048)
    pub_b64 = base64.urlsafe_b64encode(key.publickey().export_key(format="DER")).decode()
    key_id = hashlib.sha256(base64.urlsafe_b64decode(pub_b64)).hexdigest()
    pk_body = json.dumps({"public_key": pub_b64, "key_id": key_id, "algorithm": "RSA-PSS", "can_issue": True}).encode()
    # Second response can return HTTP 400 (already redeemed) — we only need both HTTP calls to hit Tor.
    reg_body = json.dumps({"detail": "ticket code already used"}).encode()
    tor._served = 0
    tor.responses = [
        http_response(200, pk_body, {"Content-Type": "application/json"}),
        http_response(400, reg_body, {"Content-Type": "application/json"}),
    ]

    with pytest.raises(oa_tickets.TicketRedeemError):
        oa_tickets.redeem_ticket_code(
            "abcdEFGHijklMNOPqrst0001",
            tmp_path / "tickets.json",
            org_api_base="http://org.station.test",
            timeout=5.0,
        )

    assert len(tor.connects) == 3
    get_user = tor.connects[1].username
    post_user = tor.connects[2].username
    assert get_user == post_user  # one fresh isolation shared across the redemption calls
    assert get_user != prior_user  # never reuses the last prompt's circuit


def test_e1_fetch_model_ticket_cost_uses_fresh_isolation_inside_run(tor: FakeSocks) -> None:
    tor.responses = [
        http_response(200, b"ok"),
        http_response(200, json.dumps({"google/gemini-2.5-pro": 2}).encode(), {"Content-Type": "application/json"}),
    ]
    t.new_run_isolation()
    with t.run_scope(None, None):
        with t.urlopen("http://org.station.test/other", timeout=5, purpose="OA ticket station") as resp:
            assert resp.read() == b"ok"
        cost = oa_tickets.fetch_model_ticket_cost("google/gemini-2.5-pro", org_api_base="http://org.station.test")
    assert cost == 2
    assert len(tor.connects) == 2
    assert tor.connects[0].username != tor.connects[1].username


# ---------------------------------------------------------------------------
# E-2: HttpRpcClient always sends constant JSON-RPC id 1
# ---------------------------------------------------------------------------


def test_e2_http_rpc_client_always_sends_id_1(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[bytes] = []

    class _FakeResp:
        def read(self) -> bytes:
            return b'{"jsonrpc":"2.0","id":1,"result":"0x1"}'

        def __enter__(self) -> "_FakeResp":
            return self

        def __exit__(self, *a: Any) -> None:
            return None

    def fake_urlopen(req: urllib.request.Request, **kw: Any) -> _FakeResp:
        assert req.data is not None
        captured.append(req.data)
        return _FakeResp()

    monkeypatch.setattr(t, "urlopen", fake_urlopen)
    client = HttpRpcClient("https://rpc.example.test", timeout=5)
    for method in ("eth_chainId", "eth_blockNumber", "eth_getBalance"):
        assert client.call(method, []) == "0x1"
    assert len(captured) == 3
    assert {json.loads(raw)["id"] for raw in captured} == {1}


# ---------------------------------------------------------------------------
# D-6: refuse remote -> loopback / *.localhost redirects; narrow is_loopback_host
# ---------------------------------------------------------------------------


def test_d6_is_loopback_host_rejects_subdomain_localhost() -> None:
    assert is_loopback_host("localhost")
    assert is_loopback_host("LOCALHOST")
    assert is_loopback_host("127.0.0.1")
    assert is_loopback_host("127.1.2.3")
    assert is_loopback_host("::1")
    assert is_loopback_host("[::1]")
    assert not is_loopback_host("x.localhost")
    assert not is_loopback_host("a.tracking.localhost")
    assert not is_loopback_host("example.com")


@pytest.mark.parametrize(
    "target",
    [
        "http://127.0.0.1:1/probe",
        "http://localhost:1/probe",
        "http://[::1]:1/probe",
        "http://x.localhost/probe",
        "http://a1b2.tracking.localhost:8080/probe",
    ],
)
def test_d6_remote_redirect_to_loopback_or_sub_localhost_refused(
    tor: FakeSocks, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    _guard_direct(monkeypatch, allow_ports={tor.port})
    tor.responses = [http_response(302, b"", {"Location": target})]
    rec = EgressRecorder()
    with t.run_scope(None, rec.note_route):
        with pytest.raises(ModuleError) as exc:
            HttpRpcClient("http://rpc.example.test/", timeout=5).call("eth_chainId", [])
    assert exc.value.code == "tor_blocked"
    assert len(tor.connects) == 1
    assert not any(r["kind"] == "redirect" for r in rec.to_dict()["records"])


# ---------------------------------------------------------------------------
# D-5: cross-host redirects recorded in egress panel as kind="redirect"
# ---------------------------------------------------------------------------


def test_d5_cross_host_redirect_appears_in_egress_panel_via_tor(tor: FakeSocks) -> None:
    tor.responses = [
        http_response(302, b"", {"Location": "http://b.example.test/landing?ref=1"}),
        http_response(200, b"<html><body>hello</body></html>", {"Content-Type": "text/html"}),
    ]
    rec = EgressRecorder()
    fetch = make_fetcher(timeout=5)
    with t.run_scope(None, rec.note_route):
        rec.record_web_page(url="http://a.example.test/article")
        body = fetch("http://a.example.test/article")
    assert "hello" in body

    records = rec.to_dict()["records"]
    redirects = [r for r in records if r["kind"] == "redirect"]
    assert len(redirects) == 1
    assert redirects[0]["host"] == "b.example.test"
    assert redirects[0]["route"] == "tor"
    assert "A Tor exit IP address (not yours)" in redirects[0]["disclosed"]
    assert "http://b.example.test/landing?ref=1" in redirects[0]["sent"]
    # Both hosts went through Tor, so neither has a local DNS row.
    assert not any(r["kind"] == "dns" for r in records)


def test_d5_cross_host_redirect_on_rpc_recorded_too(tor: FakeSocks) -> None:
    tor.responses = [
        http_response(302, b"", {"Location": "http://other-rpc.example.test/v1"}),
        http_response(200, b'{"jsonrpc":"2.0","id":1,"result":"0x1"}', {"Content-Type": "application/json"}),
    ]
    rec = EgressRecorder()
    with t.run_scope(None, rec.note_route):
        rec.record_rpc(url="http://rpc.provider.example/", method="eth_chainId")
        res = HttpRpcClient("http://rpc.provider.example/", timeout=5).call("eth_chainId", [])
    assert res == "0x1"
    redirects = [r for r in rec.to_dict()["records"] if r["kind"] == "redirect"]
    assert len(redirects) == 1
    assert redirects[0]["host"] == "other-rpc.example.test"
    assert redirects[0]["route"] == "tor"


# ---------------------------------------------------------------------------
# D-7: requests that failed before sending get route="not_sent" and no DNS row
# ---------------------------------------------------------------------------


def test_d7_tor_unavailable_marks_record_not_sent_and_drops_dns() -> None:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    closed_port = s.getsockname()[1]
    s.close()

    t.configure(t.parse_network_settings({"mode": "tor", "socks": f"socks5h://127.0.0.1:{closed_port}"}))
    try:
        rec = EgressRecorder()
        with t.run_scope(None, rec.note_route):
            rec.record_rpc(url="http://rpc.provider.example/", method="eth_chainId")
            with pytest.raises(ModuleError) as exc:
                t.urlopen("http://rpc.provider.example/", timeout=3, purpose="RPC")
        assert exc.value.code == "tor_unavailable"

        records = rec.to_dict()["records"]
        assert not any(r["kind"] == "dns" for r in records)
        rpc_rows = [r for r in records if r["kind"] == "rpc"]
        assert len(rpc_rows) == 1
        assert rpc_rows[0]["route"] == "not_sent"
        assert "User IP address" not in rpc_rows[0]["disclosed"]
        assert "Not sent" in rpc_rows[0]["disclosed"]
    finally:
        t.configure(t.NetworkSettings(mode="direct"))


def test_d7_tor_blocked_impossible_and_pysocks_missing_mark_not_sent(
    tor: FakeSocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. tor_impossible (outside own-IP asker)
    t.set_tor_impossible_hosts(["impossible.example.test"])
    try:
        rec1 = EgressRecorder()
        with t.run_scope(None, rec1.note_route):
            rec1.record_rpc(url="http://impossible.example.test/", method="eth_chainId")
            with pytest.raises(ModuleError) as e1:
                t.urlopen("http://impossible.example.test/", timeout=3, purpose="RPC")
        assert e1.value.code == "tor_impossible"
        rows1 = rec1.to_dict()["records"]
        assert not any(r["kind"] == "dns" for r in rows1)
        assert rows1[0]["route"] == "not_sent"
        assert "User IP address" not in rows1[0]["disclosed"]
    finally:
        t.set_tor_impossible_hosts(())

    # 2. tor_blocked (own_ip_fallback="never")
    tor.responses = [http_response(403, b"Cloudflare Attention Required", {"Server": "cloudflare"})]
    t.configure(t.parse_network_settings({"mode": "tor", "socks": tor.url, "own_ip_fallback": "never"}))
    rec2 = EgressRecorder()
    with t.run_scope(None, rec2.note_route):
        rec2.record_search(url="http://blocked.example.test/q", query="eth")
        with pytest.raises(ModuleError) as e2:
            t.urlopen("http://blocked.example.test/q", timeout=3, purpose="web search")
    assert e2.value.code == "tor_blocked"
    rows2 = rec2.to_dict()["records"]
    assert not any(r["kind"] == "dns" for r in rows2)
    assert rows2[0]["route"] == "not_sent"
    assert "User IP address" not in rows2[0]["disclosed"]

    # 3. pysocks_missing
    monkeypatch.setattr(t, "socks", None)
    rec3 = EgressRecorder()
    with t.run_scope(None, rec3.note_route):
        rec3.record_web_page(url="http://nosocks.example.test/")
        with pytest.raises(ModuleError) as e3:
            t.urlopen("http://nosocks.example.test/", timeout=3, purpose="web page")
    assert e3.value.code == "pysocks_missing"
    rows3 = rec3.to_dict()["records"]
    assert not any(r["kind"] == "dns" for r in rows3)
    assert rows3[0]["route"] == "not_sent"


def test_d7_not_sent_never_overrides_tor_or_own_ip() -> None:
    rec = EgressRecorder()
    rec.record_rpc(url="https://rpc.example.test/", method="eth_chainId")
    rec.note_route("rpc.example.test", "tor")
    rec.note_route("rpc.example.test", "not_sent")
    assert rec.route_by_host["rpc.example.test"] == "tor"

    rec2 = EgressRecorder()
    rec2.record_rpc(url="https://rpc2.example.test/", method="eth_chainId")
    rec2.note_route("rpc2.example.test", "not_sent")
    rec2.note_route("rpc2.example.test", "own_ip")
    rec2.note_route("rpc2.example.test", "not_sent")
    assert rec2.route_by_host["rpc2.example.test"] == "own_ip"


# ---------------------------------------------------------------------------
# G-3: EgressRecorder._scrub runs screening.secret_scanner.scan_and_redact
# ---------------------------------------------------------------------------


def test_g3_egress_recorder_scrubs_unconfigured_secrets_with_secret_scanner() -> None:
    # Public Anvil test key #0 (not passed in secrets=).
    priv_key = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
    mnemonic = "abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon about"

    rec = EgressRecorder()
    rec.record_search(url="https://html.duckduckgo.com/html/", query=f"balance for {priv_key}")
    rec.record_web_page(url=f"https://example.test/check?k={priv_key}")
    rec.record_redirect(from_host="a.test", to_host="b.test", url=f"https://b.test/?seed={mnemonic}")

    payload = json.dumps(rec.to_dict())
    assert priv_key not in payload
    assert "ac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80" not in payload
    assert mnemonic not in payload
    assert "[REDACTED:" in payload
