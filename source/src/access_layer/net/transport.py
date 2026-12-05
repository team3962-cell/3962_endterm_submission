"""net.transport: every outbound HTTP(S) request of the app goes through here (FIX44).

Purpose:
    One network layer so no request leaves this computer from the user's own IP address without the
    user knowing. In Tor mode every non-loopback request goes through Tor's SOCKS5 port with remote
    DNS (socks5h: the hostname is resolved by Tor, never by the local DNS server). Loopback hosts
    (llama-server, Anvil, Helios's local RPC) always go direct and never through Tor.

    - Circuit isolation: Tor's default IsolateSOCKSAuth gives each distinct SOCKS username/password
      its own circuit. Each run gets a new random credential (new_run_isolation); an OA chat key mint
      uses a credential of its own (fresh_isolation). Credentials are never logged.
    - Tor not reachable: the request fails with `tor_unavailable`. Never a silent direct connection.
    - Blocked by the site (HTTP 403 / 429, a 503 with a Cloudflare or captcha page, a TLS or
      connection reset): one retry on a new circuit; then, with own_ip_fallback "ask" and a run
      in progress, the user is asked once per host for the rest of this prompt whether to send
      requests to that host from their own IP. Yes: that host goes direct (route "own_ip") for
      the rest of the prompt; nothing is stored on disk or across prompts. No, "never", or no
      run to ask in: `tor_blocked`. Hosts marked `"tor": false` in settings (or blocked twice in
      the same prompt) skip Tor attempts completely; outside a run they fail with `tor_impossible`
      without trying Tor or going direct. The model never sees or decides this.
    - Direct mode ("direct") sends everything from the user's IP (Anvil-only work and tests).

    Until configure() is called the mode is "direct", so library use and tests keep their old
    behaviour; the app configures the mode from settings at start-up (default "tor").

Inputs / Outputs:
    - urlopen(url_or_request, data=None, timeout=..., *, purpose, handlers=(), isolation=None)
    - build_opener(*handlers, purpose) -> object with .open(request, data=None, timeout=...)
    - configure(NetworkSettings), current_settings(), tor_active()
    - set_tor_impossible_hosts(hosts), is_tor_impossible(host)
    - run_scope(asker, listener, *, tor_impossible=None): hooks for one prompt (the own-IP question, route reporting)
    - new_run_isolation(), fresh_isolation(), probe_socks(timeout) -> (ok, detail), check_tor(timeout) -> (ok, detail)

Failure codes:
    - ModuleError("net.transport", "pysocks_missing", ...): PySocks is not installed in Tor mode.
    - ModuleError("net.transport", "tor_unavailable", ...): the SOCKS port did not answer.
    - ModuleError("net.transport", "tor_blocked", ...): the host refused Tor and the request was
      not sent from the user's IP.
    - ModuleError("net.transport", "tor_impossible", ...): a host known not to work over Tor was
      requested outside a prompt (no Tor attempt and no direct request were made).
    - ModuleError("net.transport", "bad_network_settings", ...): invalid settings block.
"""
from __future__ import annotations

import contextlib
import functools
import hmac
import http.client
import io
import ipaddress
import json
import logging
import secrets
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Iterator, Optional

try:
    import socks  # PySocks
except ImportError:
    socks = None  # type: ignore[assignment]

from ..core.errors import ModuleError

MODULE = "net.transport"
log = logging.getLogger("access_layer.net")

PYSOCKS_MISSING_MESSAGE = (
    "PySocks is not installed, so requests cannot go through Tor. "
    "Run: .venv/bin/python -m pip install -r source/requirements.txt "
    "(Windows: .venv\\Scripts\\python.exe -m pip install -r source/requirements.txt), "
    "or switch Settings > Network to Use my own IP."
)

NETWORK_MODES = ("tor", "direct")
OWN_IP_FALLBACKS = ("ask", "never")
# Only services configured by the user may offer the per-prompt "Use my IP" fallback (C13, FIX51).
# Arbitrary web pages ("web page") and any unknown purpose never ask and never go direct in Tor mode.
OWN_IP_ASK_PURPOSES: frozenset[str] = frozenset({
    "RPC",
    "cloud model",
    "planning",
    "model list",
    "web search",
    "web search DuckDuckGo",
    "web search SearXNG",
    "web search Tavily",
    "OA ticket station",
    "watching transaction receipt",
})
DEFAULT_SOCKS = "socks5h://127.0.0.1:9050"
# The one User-Agent every outbound request sends (FIX61/FIX62): Firefox 140 ESR on Windows, the
# base of Tor Browser 15 and a common desktop browser. Never the app's name or Python's version.
GENERIC_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) Gecko/20100101 Firefox/140.0"
TOR_CHECK_URL = "https://check.torproject.org/api/ip"
# Tor's default IsolateSOCKSAuth isolates by the username/password pair; the password is constant.
_SOCKS_PASSWORD = "access-layer"
_BLOCK_BODY_MARKERS = (
    "cloudflare",
    "cf-ray",
    "captcha",
    "attention required",
    "access denied",
    "are you a robot",
    "unusual traffic",
    "blocked",
)

Asker = Callable[[str, str], bool]  # (host, purpose) -> True to use the user's IP for this host for this prompt
RouteListener = Callable[[str, str], None]  # (host, route) with route "tor" or "own_ip"


def _err(code: str, message: str, **details: Any) -> ModuleError:
    return ModuleError(MODULE, code, message, details)


def _is_loopback_host(host: str) -> bool:
    from ..app.egress import is_loopback_host  # local import: app.egress imports nothing from net

    return is_loopback_host(host)


def _parse_ip_any_form(cleaned: str) -> Optional[ipaddress._BaseAddress]:
    """Parse an IP the way a resolver would: normal forms, IPv6, and the short/decimal/hex/octal IPv4 forms."""
    try:
        return ipaddress.ip_address(cleaned)
    except ValueError:
        pass
    if cleaned and not any(ch.isspace() for ch in cleaned) and all(c in "0123456789abcdefx." for c in cleaned):
        try:
            return ipaddress.IPv4Address(socket.inet_aton(cleaned))  # 127.1, 2130706433, 0x7f000001, 0177.0.0.1
        except (OSError, ValueError):
            pass
    return None


def _is_local_redirect_target(host: str) -> bool:
    """True for loopback, private, link-local and unspecified targets, in any spelling (never a redirect target from a remote host)."""
    cleaned = (host or "").strip().lower().strip("[]").rstrip(".")
    if not cleaned:
        return False
    if _is_loopback_host(cleaned) or cleaned == "localhost" or cleaned.endswith(".localhost"):
        return True
    addr = _parse_ip_any_form(cleaned.split("%", 1)[0])
    if addr is None:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return bool(addr.is_loopback or addr.is_private or addr.is_link_local or addr.is_unspecified)


_SECRET_HEADER_PARTS = ("authorization", "cookie", "auth", "token", "ticket", "api-key", "apikey", "secret", "session")


def drop_secret_headers(req: urllib.request.Request) -> None:
    """Remove credentials from a request that is about to go to another host (Authorization, Cookie, custom auth headers)."""
    for store in (req.headers, req.unredirected_hdrs):
        for name in list(store):
            low = str(name).lower()
            if any(part in low for part in _SECRET_HEADER_PARTS):
                del store[name]


def _host_credential(base: str, host: str) -> str:
    """Derive a per-destination-host SOCKS credential so distinct hosts get distinct Tor circuits (E-1)."""
    return hmac.new(base.encode("utf-8"), host.encode("utf-8"), "sha256").hexdigest()[:32]


@dataclass(frozen=True)
class NetworkSettings:
    mode: str = "tor"
    socks: str = DEFAULT_SOCKS
    own_ip_fallback: str = "ask"

    @property
    def socks_host(self) -> str:
        return urllib.parse.urlsplit(self.socks).hostname or "127.0.0.1"

    @property
    def socks_port(self) -> int:
        return urllib.parse.urlsplit(self.socks).port or 9050


def parse_network_settings(raw: Any) -> NetworkSettings:
    """Validate the settings "network" block: {"mode", "socks", "own_ip_fallback"} (all optional)."""
    if raw is None:
        return NetworkSettings()
    if not isinstance(raw, dict):
        raise _err("bad_network_settings", "network must be an object")
    extra = set(raw) - {"mode", "socks", "own_ip_fallback", "_note"}
    if extra:
        raise _err("bad_network_settings", f"unknown network fields: {sorted(extra)}")
    mode = raw.get("mode", "tor")
    if mode not in NETWORK_MODES:
        raise _err("bad_network_settings", f"network.mode must be one of {list(NETWORK_MODES)}")
    fallback = raw.get("own_ip_fallback", "ask")
    if fallback not in OWN_IP_FALLBACKS:
        raise _err("bad_network_settings", f"network.own_ip_fallback must be one of {list(OWN_IP_FALLBACKS)}")
    proxy = raw.get("socks", DEFAULT_SOCKS)
    if not isinstance(proxy, str):
        raise _err("bad_network_settings", "network.socks must be a string such as socks5h://127.0.0.1:9050")
    parts = urllib.parse.urlsplit(proxy.strip())
    if parts.scheme != "socks5h":
        # socks5h: Tor resolves the hostname. Plain socks5 would resolve it on this computer.
        raise _err("bad_network_settings", "network.socks must use socks5h:// so Tor resolves hostnames")
    try:
        port = parts.port
    except ValueError:
        port = None
    if not parts.hostname or port is None or parts.path not in ("", "/") or parts.username or parts.password:
        raise _err("bad_network_settings", "network.socks must look like socks5h://127.0.0.1:9050")
    return NetworkSettings(mode=mode, socks=f"socks5h://{parts.hostname}:{port}", own_ip_fallback=fallback)


class _State:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.settings = NetworkSettings(mode="direct")
        self.run_credential = secrets.token_hex(16)
        self.asker: Optional[Asker] = None
        self.listener: Optional[RouteListener] = None
        # Hosts known from settings not to work over Tor (lowercase hostnames).
        self.tor_impossible_hosts: frozenset[str] = frozenset()
        # Extra Tor-impossible hosts active for the current run_scope only.
        self.scope_tor_impossible_hosts: frozenset[str] = frozenset()
        # Per-prompt state (reset by new_run_isolation and run_scope; never persisted).
        self.in_run_scope: bool = False
        self.run_allowed_hosts: set[str] = set()
        self.run_denied_hosts: set[str] = set()
        self.run_block_counts: dict[str, int] = {}
        self.run_learned_impossible: set[str] = set()
        self.host_locks: dict[str, threading.Lock] = {}


_STATE = _State()


def _normalize_hosts(hosts: Iterable[str]) -> frozenset[str]:
    out: set[str] = set()
    for raw in hosts:
        if not isinstance(raw, str):
            continue
        cleaned = raw.strip().lower()
        if cleaned:
            out.add(cleaned)
    return frozenset(out)


def _host_lock(host: str) -> threading.Lock:
    with _STATE.lock:
        lock = _STATE.host_locks.get(host)
        if lock is None:
            lock = threading.Lock()
            _STATE.host_locks[host] = lock
        return lock


def configure(settings: NetworkSettings) -> None:
    """Set the network mode for the whole app (called once at start-up and from the Settings page)."""
    with _STATE.lock:
        _STATE.settings = settings


def set_tor_impossible_hosts(hosts: Iterable[str]) -> None:
    """Register hostnames known from settings not to work over Tor (skip Tor attempts for them)."""
    normalized = _normalize_hosts(hosts)
    with _STATE.lock:
        _STATE.tor_impossible_hosts = normalized


def is_tor_impossible(host: str) -> bool:
    """Return True if *host* is marked Tor-impossible in settings or learned in this prompt."""
    key = (host or "").strip().lower()
    if not key:
        return False
    with _STATE.lock:
        return (
            key in _STATE.tor_impossible_hosts
            or key in _STATE.scope_tor_impossible_hosts
            or key in _STATE.run_learned_impossible
        )


def current_settings() -> NetworkSettings:
    with _STATE.lock:
        return _STATE.settings


def tor_active() -> bool:
    return current_settings().mode == "tor"


def new_run_isolation() -> None:
    """Start a new Tor circuit and fresh per-prompt own-IP memory for the next prompt."""
    with _STATE.lock:
        _STATE.run_credential = secrets.token_hex(16)
        _STATE.run_allowed_hosts.clear()
        _STATE.run_denied_hosts.clear()
        _STATE.run_block_counts.clear()
        _STATE.run_learned_impossible.clear()


def own_ip_allowed(host: str) -> bool:
    """Did the user allow their own IP for this host for the current prompt? (Then a new circuit changes nothing.)"""
    with _STATE.lock:
        return (host or "").strip().lower().rstrip(".") in _STATE.run_allowed_hosts


def fresh_isolation() -> str:
    """A credential used once (e.g. one OA chat key mint) so it gets a circuit of its own."""
    return secrets.token_hex(16)


@contextlib.contextmanager
def run_scope(
    asker: Optional[Asker],
    listener: Optional[RouteListener],
    *,
    tor_impossible: Optional[Iterable[str]] = None,
) -> Iterator[None]:
    """Install the own-IP question, route listener, and per-prompt host memory for one prompt; restore afterwards."""
    extra_impossible = _normalize_hosts(tor_impossible) if tor_impossible is not None else frozenset()
    with _STATE.lock:
        prev = (
            _STATE.in_run_scope,
            _STATE.asker,
            _STATE.listener,
            _STATE.scope_tor_impossible_hosts,
            _STATE.run_allowed_hosts,
            _STATE.run_denied_hosts,
            _STATE.run_block_counts,
            _STATE.run_learned_impossible,
        )
        _STATE.in_run_scope = True
        _STATE.asker = asker
        _STATE.listener = listener
        _STATE.scope_tor_impossible_hosts = extra_impossible
        _STATE.run_allowed_hosts = set()
        _STATE.run_denied_hosts = set()
        _STATE.run_block_counts = {}
        _STATE.run_learned_impossible = set()
    try:
        yield
    finally:
        with _STATE.lock:
            (
                _STATE.in_run_scope,
                _STATE.asker,
                _STATE.listener,
                _STATE.scope_tor_impossible_hosts,
                _STATE.run_allowed_hosts,
                _STATE.run_denied_hosts,
                _STATE.run_block_counts,
                _STATE.run_learned_impossible,
            ) = prev


# ---------------------------------------------------------------------------------------------
# SOCKS5 connections (PySocks socket, Python's default TLS verification)


class _SocksHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host: str, port: Optional[int] = None, *, socks_kw: dict[str, Any], **kw: Any) -> None:
        super().__init__(host, port, **kw)
        self._socks_kw = socks_kw

    def connect(self) -> None:
        self.sock = _socks_connect(self.host, self.port, self.timeout, self._socks_kw)


class _SocksHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host: str, port: Optional[int] = None, *, socks_kw: dict[str, Any], **kw: Any) -> None:
        super().__init__(host, port, **kw)
        self._socks_kw = socks_kw

    def connect(self) -> None:
        raw = _socks_connect(self.host, self.port, self.timeout, self._socks_kw)
        # self._context is Python's default HTTPS context: certificates and hostnames are verified.
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


def _socks_connect(host: str, port: int, timeout: Any, socks_kw: dict[str, Any]) -> socket.socket:
    if socks is None:
        raise _err("pysocks_missing", PYSOCKS_MISSING_MESSAGE)
    to = timeout if isinstance(timeout, (int, float)) else None
    return socks.create_connection(
        (host, port),
        timeout=to,
        proxy_type=socks.SOCKS5,
        proxy_addr=socks_kw["host"],
        proxy_port=socks_kw["port"],
        proxy_rdns=True,  # the hostname goes to Tor; no local DNS lookup for it
        proxy_username=socks_kw["username"],
        proxy_password=_SOCKS_PASSWORD,
    )


class _SocksHandler(urllib.request.HTTPHandler, urllib.request.HTTPSHandler):
    def __init__(self, socks_kw: dict[str, Any]) -> None:
        urllib.request.HTTPHandler.__init__(self)
        urllib.request.HTTPSHandler.__init__(self)
        self._socks_kw = socks_kw

    def http_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(functools.partial(_SocksHTTPConnection, socks_kw=self._socks_kw), req)

    def https_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(
            functools.partial(_SocksHTTPSConnection, socks_kw=self._socks_kw), req, context=self._context
        )


# ---------------------------------------------------------------------------------------------
# Opening requests


def _host_of(req: urllib.request.Request) -> str:
    return (urllib.parse.urlsplit(req.full_url).hostname or "").lower()


def _notify(host: str, route: str) -> None:
    listener = _STATE.listener
    if listener is not None:
        try:
            listener(host, route)
        except Exception:  # noqa: BLE001 - reporting must never break a request
            log.warning("route listener failed for %s", host)


def _notify_redirect(old_host: str, new_host: str, new_url: str, purpose: str) -> None:
    listener = _STATE.listener
    owner = getattr(listener, "__self__", None)
    record_redirect = getattr(owner, "record_redirect", None)
    if callable(record_redirect):
        try:
            record_redirect(from_host=old_host, to_host=new_host, url=new_url, purpose=purpose)
        except Exception:  # noqa: BLE001 - reporting must never break a request
            log.warning("redirect listener failed for %s -> %s", old_host, new_host)


class _RedirectParentProxy:
    def __init__(self, handler: "_TransportRedirectHandler", orig_req: urllib.request.Request, real_parent: Any) -> None:
        self._handler = handler
        self._orig_req = orig_req
        self._real_parent = real_parent

    def open(self, new_req: urllib.request.Request, data: Any = None, timeout: Any = socket._GLOBAL_DEFAULT_TIMEOUT) -> Any:  # type: ignore[attr-defined]
        if data is not None and isinstance(new_req, urllib.request.Request):
            new_req.data = data
        return self._handler._follow_redirect(self._orig_req, new_req, timeout, self._real_parent)


class _TransportRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Enforce per-host Tor / own-IP consent and route reporting across cross-host redirects (C12)."""

    def __init__(
        self,
        *,
        route: str,
        purpose: str,
        original_handlers: tuple[Any, ...],
        caller_redirects: tuple[urllib.request.HTTPRedirectHandler, ...],
        isolation: Optional[str],
        settings: NetworkSettings,
        notified_hosts: set[str],
    ) -> None:
        super().__init__()
        self._route = route
        self._purpose = purpose
        self._original_handlers = original_handlers
        self._caller_redirects = caller_redirects
        self._isolation = isolation
        self._settings = settings
        self._notified_hosts = notified_hosts

    def _note_origin_host(self, old_host: str) -> None:
        if self._route in ("tor", "own_ip") and old_host and not _is_loopback_host(old_host):
            if old_host not in self._notified_hosts:
                self._notified_hosts.add(old_host)
                _notify(old_host, self._route)

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> Optional[urllib.request.Request]:
        scheme = (urllib.parse.urlsplit(newurl).scheme or "").lower()
        if scheme not in ("http", "https"):
            old_host = _host_of(req)
            new_host = (urllib.parse.urlsplit(newurl).hostname or "").lower()
            self._note_origin_host(old_host)
            raise _err(
                "tor_blocked",
                f"{old_host} redirected to a {scheme or 'non-http'}:// URL; refused",
                host=new_host,
                from_host=old_host,
                scheme=scheme,
                purpose=self._purpose,
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)

    def _follow_redirect(
        self,
        orig_req: urllib.request.Request,
        new_req: urllib.request.Request,
        timeout: Any,
        real_parent: Any,
    ) -> Any:
        old_host = _host_of(orig_req)
        new_host = _host_of(new_req)
        new_scheme = (urllib.parse.urlsplit(new_req.full_url).scheme or new_req.type or "").lower()
        if new_scheme not in ("http", "https"):
            self._note_origin_host(old_host)
            raise _err(
                "tor_blocked",
                f"{old_host} redirected to a {new_scheme or 'non-http'}:// URL; refused",
                host=new_host,
                from_host=old_host,
                scheme=new_scheme,
                purpose=self._purpose,
            )
        if not (_is_loopback_host(old_host) or _is_local_redirect_target(old_host)) and _is_local_redirect_target(new_host):
            self._note_origin_host(old_host)
            raise _err(
                "tor_blocked",
                f"{old_host} redirected to a local address ({new_host}); refused",
                host=new_host,
                from_host=old_host,
                purpose=self._purpose,
            )
        old_scheme = (urllib.parse.urlsplit(orig_req.full_url).scheme or "").lower()
        if new_host != old_host or (old_scheme == "https" and new_scheme == "http"):
            drop_secret_headers(new_req)
        if new_host == old_host:
            return real_parent.open(new_req, timeout=timeout)

        # Cross-host redirect: record that old_host was contacted before leaving it.
        self._note_origin_host(old_host)

        # On an own-IP path in Tor mode, never silently follow a redirect to another non-loopback host
        # unless that target host is itself already allowed for own IP in this prompt.
        if (
            self._route == "own_ip"
            and self._settings.mode != "direct"
            and new_host
            and not _is_loopback_host(new_host)
        ):
            with _STATE.lock:
                target_allowed = self._purpose in OWN_IP_ASK_PURPOSES and new_host in _STATE.run_allowed_hosts
            if not target_allowed:
                raise _err(
                    "tor_blocked",
                    (
                        f"{old_host} redirected to {new_host} ({self._purpose}), "
                        "which was not allowed to use your own IP for this prompt."
                    ),
                    host=new_host,
                    from_host=old_host,
                    purpose=self._purpose,
                )

        if new_host and not _is_loopback_host(new_host):
            _notify_redirect(old_host, new_host, new_req.full_url, self._purpose)

        effective_timeout = timeout
        if effective_timeout is socket._GLOBAL_DEFAULT_TIMEOUT:  # type: ignore[attr-defined]
            effective_timeout = getattr(new_req, "timeout", socket._GLOBAL_DEFAULT_TIMEOUT)  # type: ignore[attr-defined]
        return _open(
            new_req,
            effective_timeout,
            self._purpose,
            self._original_handlers,
            self._isolation,
            redirected=True,
        )

    def _handle_redirect(
        self,
        code_method: str,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
    ) -> Any:
        real_parent = self.parent
        proxy = _RedirectParentProxy(self, req, real_parent)
        if self._caller_redirects:
            for h in self._caller_redirects:
                fn = getattr(h, code_method, None)
                if fn is None:
                    continue
                prev_parent = getattr(h, "parent", None)
                h.parent = proxy
                try:
                    res = fn(req, fp, code, msg, headers)
                finally:
                    h.parent = prev_parent
                if res is not None:
                    return res
            return None
        raw_loc = (headers.get("location") or headers.get("uri")) if headers is not None else None
        if isinstance(raw_loc, str) and raw_loc.strip():
            resolved = urllib.parse.urljoin(req.full_url, raw_loc.strip())
            scheme = (urllib.parse.urlsplit(resolved).scheme or "").lower()
            if scheme not in ("http", "https"):
                old_host = _host_of(req)
                new_host = (urllib.parse.urlsplit(resolved).hostname or "").lower()
                self._note_origin_host(old_host)
                raise _err(
                    "tor_blocked",
                    f"{old_host} redirected to a {scheme or 'non-http'}:// URL; refused",
                    host=new_host,
                    from_host=old_host,
                    scheme=scheme,
                    purpose=self._purpose,
                )
        self.parent = proxy
        try:
            return getattr(super(), code_method)(req, fp, code, msg, headers)
        finally:
            self.parent = real_parent

    def http_error_301(self, req: Any, fp: Any, code: int, msg: str, headers: Any) -> Any:
        return self._handle_redirect("http_error_301", req, fp, code, msg, headers)

    def http_error_302(self, req: Any, fp: Any, code: int, msg: str, headers: Any) -> Any:
        return self._handle_redirect("http_error_302", req, fp, code, msg, headers)

    def http_error_303(self, req: Any, fp: Any, code: int, msg: str, headers: Any) -> Any:
        return self._handle_redirect("http_error_303", req, fp, code, msg, headers)

    def http_error_307(self, req: Any, fp: Any, code: int, msg: str, headers: Any) -> Any:
        return self._handle_redirect("http_error_307", req, fp, code, msg, headers)

    def http_error_308(self, req: Any, fp: Any, code: int, msg: str, headers: Any) -> Any:
        return self._handle_redirect("http_error_308", req, fp, code, msg, headers)


def _with_redirect_guard(
    handlers: tuple[Any, ...],
    *,
    route: str,
    purpose: str,
    isolation: Optional[str],
    settings: NetworkSettings,
    notified_hosts: set[str],
) -> tuple[Any, ...]:
    if any(isinstance(h, _TransportRedirectHandler) for h in handlers):
        return handlers
    caller_redirects: list[urllib.request.HTTPRedirectHandler] = []
    other: list[Any] = []
    for h in handlers:
        if isinstance(h, urllib.request.HTTPRedirectHandler):
            caller_redirects.append(h)
        else:
            other.append(h)
    guard = _TransportRedirectHandler(
        route=route,
        purpose=purpose,
        original_handlers=handlers,
        caller_redirects=tuple(caller_redirects),
        isolation=isolation,
        settings=settings,
        notified_hosts=notified_hosts,
    )
    return (*other, guard)


_DISALLOWED_HANDLERS = (
    urllib.request.FTPHandler,
    urllib.request.FileHandler,
    urllib.request.DataHandler,
)


def _build_http_opener(*handlers: Any) -> urllib.request.OpenerDirector:
    """Build an OpenerDirector for HTTP(S) only — never FTPHandler, FileHandler, or DataHandler (D-1)."""
    opener = urllib.request.OpenerDirector()
    default_classes: list[type[Any]] = [
        urllib.request.ProxyHandler,
        urllib.request.UnknownHandler,
        urllib.request.HTTPHandler,
        urllib.request.HTTPDefaultErrorHandler,
        urllib.request.HTTPRedirectHandler,
        urllib.request.HTTPErrorProcessor,
    ]
    if hasattr(http.client, "HTTPSConnection"):
        default_classes.append(urllib.request.HTTPSHandler)
    safe_handlers = [
        h
        for h in handlers
        if not (
            (isinstance(h, type) and issubclass(h, _DISALLOWED_HANDLERS))
            or isinstance(h, _DISALLOWED_HANDLERS)
        )
    ]
    skip: set[type[Any]] = set()
    for klass in default_classes:
        for check in safe_handlers:
            if isinstance(check, type):
                if issubclass(check, klass):
                    skip.add(klass)
            elif isinstance(check, klass):
                skip.add(klass)
    for klass in default_classes:
        if klass not in skip:
            opener.add_handler(klass())
    for h in safe_handlers:
        opener.add_handler(h() if isinstance(h, type) else h)
    return opener


def _direct_opener(handlers: tuple[Any, ...]) -> urllib.request.OpenerDirector:
    guarded = _with_redirect_guard(
        handlers,
        route="own_ip",
        purpose="direct",
        isolation=None,
        settings=current_settings(),
        notified_hosts=set(),
    )
    # ProxyHandler({}) stops HTTP(S)_PROXY env vars and the Windows system proxy from
    # capturing loopback or direct requests (D-2), while preserving an explicit caller ProxyHandler.
    if any(isinstance(h, urllib.request.ProxyHandler) for h in guarded):
        return _build_http_opener(*guarded)
    return _build_http_opener(urllib.request.ProxyHandler({}), *guarded)


def _tor_safe_handlers(handlers: tuple[Any, ...]) -> tuple[Any, ...]:
    """Drop handlers that could open a connection around Tor.

    A plain HTTPHandler / HTTPSHandler passed by a caller would compete with the SOCKS handler (urllib
    may pick it and connect directly), and a ProxyHandler could send the request to another proxy.
    FTP/File/Data handlers are always dropped. Redirect, cookie and error handlers are kept.
    """
    kept = []
    for h in handlers:
        if isinstance(h, _SocksHandler):
            continue
        if isinstance(
            h,
            (
                urllib.request.HTTPHandler,
                urllib.request.HTTPSHandler,
                urllib.request.ProxyHandler,
                *_DISALLOWED_HANDLERS,
            ),
        ):
            continue
        kept.append(h)
    return tuple(kept)


def _tor_opener(handlers: tuple[Any, ...], credential: str, settings: NetworkSettings) -> urllib.request.OpenerDirector:
    socks_kw = {"host": settings.socks_host, "port": settings.socks_port, "username": credential}
    guarded = _with_redirect_guard(
        _tor_safe_handlers(handlers),
        route="tor",
        purpose="tor",
        isolation=credential,
        settings=settings,
        notified_hosts=set(),
    )
    # ProxyHandler({}) stops HTTP(S)_PROXY environment variables from rerouting the request.
    return _build_http_opener(
        urllib.request.ProxyHandler({}), *guarded, _SocksHandler(socks_kw)
    )


def _proxy_unreachable(exc: BaseException) -> bool:
    if socks is None:
        return False
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    return isinstance(reason, socks.ProxyConnectionError)


def _looks_blocked(exc: BaseException, body: bytes = b"") -> bool:
    """Does this failure look like the site refusing Tor (not like an ordinary error)?"""
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (403, 429):
            return True
        if exc.code == 503:
            headers = {k.lower(): str(v).lower() for k, v in (exc.headers or {}).items()}
            if headers.get("content-encoding", "").strip() in ("gzip", "x-gzip", "deflate"):
                # Requests ask for gzip (FIX61): unpack at most 20 kB so the markers below are seen.
                try:
                    body = zlib.decompressobj(zlib.MAX_WBITS | 32).decompress(body, 20000)
                except zlib.error:
                    body = b""
            text = body[:20000].decode("utf-8", "replace").lower()
            return (
                any(m in text for m in _BLOCK_BODY_MARKERS)
                or "cf-ray" in headers
                or "cloudflare" in headers.get("server", "")
            )
        return False
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    block_types: tuple[type[BaseException], ...] = (ssl.SSLError, ConnectionResetError, ConnectionAbortedError)
    if socks is not None:
        block_types = (*block_types, socks.GeneralProxyError, socks.SOCKS5Error)
    return isinstance(reason, block_types)


_ERROR_BODY_CAP = 65536


def _replayable_http_error(exc: urllib.error.HTTPError, deadline: Optional[float] = None) -> tuple[urllib.error.HTTPError, bytes]:
    """Read at most 64 kB of the error body, before the deadline, and return an HTTPError whose body can still be read."""
    chunks: list[bytes] = []
    total = 0
    try:
        while total < _ERROR_BODY_CAP:
            if deadline is not None and time.monotonic() >= deadline:
                break
            n = min(8192, _ERROR_BODY_CAP - total)
            chunk = exc.read1(n) if hasattr(exc, "read1") else exc.read(n)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
    except Exception:  # noqa: BLE001
        pass
    body = b"".join(chunks)
    try:
        exc.close()
    except Exception:  # noqa: BLE001
        pass
    fresh = urllib.error.HTTPError(exc.url, exc.code, exc.msg, exc.headers, io.BytesIO(body))
    return fresh, body


def _open(
    req: urllib.request.Request,
    timeout: Any,
    purpose: str,
    handlers: tuple[Any, ...],
    isolation: Optional[str],
    redirected: bool = False,
) -> Any:
    scheme = (urllib.parse.urlsplit(req.full_url).scheme or req.type or "").lower()
    host = _host_of(req)
    if scheme not in ("http", "https"):
        raise _err(
            "tor_blocked",
            f"non-HTTP scheme {scheme or 'unknown'}:// refused",
            host=host,
            scheme=scheme,
            purpose=purpose,
        )
    if not req.has_header("User-agent"):
        # Without this, urllib sends "Python-urllib/3.x" (the Python version). Every request gets
        # the same common browser User-Agent instead (FIX62).
        req.add_header("User-Agent", GENERIC_USER_AGENT)
    settings = current_settings()
    if not host or _is_loopback_host(host):
        guarded = _with_redirect_guard(
            handlers,
            route="loopback",
            purpose=purpose,
            isolation=isolation,
            settings=settings,
            notified_hosts=set(),
        )
        return _direct_opener(guarded).open(req, timeout=timeout)
    if settings.mode == "direct":
        notified: set[str] = set()
        guarded = _with_redirect_guard(
            handlers,
            route="own_ip",
            purpose=purpose,
            isolation=isolation,
            settings=settings,
            notified_hosts=notified,
        )
        resp = _direct_opener(guarded).open(req, timeout=timeout)
        if host not in notified:
            _notify(host, "own_ip")
        return resp
    if socks is None:
        _notify(host, "not_sent")
        raise _err("pysocks_missing", PYSOCKS_MISSING_MESSAGE)

    # A redirect target was not configured by the user: it never earns the own-IP question.
    can_ask_own_ip = purpose in OWN_IP_ASK_PURPOSES and not redirected
    page_blocked_msg = (
        f"{host} doesn't allow Tor, so I skipped this page. "
        "If you need it, turn Tor off in Settings > Providers & Toolchain > Network and ask again."
    )

    with _STATE.lock:
        already_allowed = host in _STATE.run_allowed_hosts
        already_denied = host in _STATE.run_denied_hosts
        known_impossible = (
            host in _STATE.tor_impossible_hosts
            or host in _STATE.scope_tor_impossible_hosts
            or host in _STATE.run_learned_impossible
        )
        asker = _STATE.asker
        if isolation:
            credential = isolation
        elif _STATE.in_run_scope:
            credential = _host_credential(_STATE.run_credential, host)
        else:
            credential = fresh_isolation()

    if can_ask_own_ip and already_allowed:
        notified = set()
        guarded = _with_redirect_guard(
            handlers,
            route="own_ip",
            purpose=purpose,
            isolation=isolation,
            settings=settings,
            notified_hosts=notified,
        )
        resp = _direct_opener(guarded).open(req, timeout=timeout)
        if host not in notified:
            _notify(host, "own_ip")
        return resp
    if already_denied:
        _notify(host, "not_sent")
        raise _err(
            "tor_blocked",
            (
                f"{host} ({purpose}) doesn't work over Tor and was not allowed to use your own IP for this prompt."
                if can_ask_own_ip
                else page_blocked_msg
            ),
            host=host,
            purpose=purpose,
        )

    last: Optional[BaseException] = None
    if known_impossible:
        # Never try Tor for a host known not to work with Tor.
        if not can_ask_own_ip:
            _notify(host, "not_sent")
            raise _err(
                "tor_blocked",
                page_blocked_msg,
                host=host,
                purpose=purpose,
            )
        if asker is None:
            _notify(host, "not_sent")
            raise _err(
                "tor_impossible",
                f"{host} ({purpose}) doesn't work over Tor; you'll be asked when a prompt needs it.",
                host=host,
                purpose=purpose,
            )
    else:
        for attempt in (1, 2):
            notified = set()
            guarded = _with_redirect_guard(
                handlers,
                route="tor",
                purpose=purpose,
                isolation=isolation,
                settings=settings,
                notified_hosts=notified,
            )
            try:
                resp = _tor_opener(guarded, credential, settings).open(req, timeout=timeout)
                if host not in notified:
                    _notify(host, "tor")
                return resp
            except urllib.error.HTTPError as exc:
                err_deadline = time.monotonic() + (timeout if isinstance(timeout, (int, float)) and timeout > 0 else 30.0)
                fresh, body = _replayable_http_error(exc, err_deadline)
                if not _looks_blocked(exc, body):
                    if host not in notified:
                        _notify(host, "tor")
                    raise fresh from None
                last = fresh
            except (urllib.error.URLError, OSError) as exc:
                if _proxy_unreachable(exc):
                    _notify(host, "not_sent")
                    raise _err(
                        "tor_unavailable",
                        (
                            f"Tor is not reachable at {settings.socks_host}:{settings.socks_port}. Start Tor, or "
                            "switch Settings > Providers & Toolchain > Network to your own IP."
                        ),
                        socks=f"{settings.socks_host}:{settings.socks_port}",
                    ) from None
                if not _looks_blocked(exc):
                    raise
                last = exc
            with _STATE.lock:
                if _STATE.in_run_scope:
                    count = _STATE.run_block_counts.get(host, 0) + 1
                    _STATE.run_block_counts[host] = count
                    if count >= 2:
                        _STATE.run_learned_impossible.add(host)
            if attempt == 1:
                credential = fresh_isolation()  # one retry on a new circuit
                log.info("%s (%s) failed through Tor; retrying once on a new circuit", host, purpose)

    if can_ask_own_ip and settings.own_ip_fallback == "ask" and asker is not None:
        host_lock = _host_lock(host)
        with host_lock:
            with _STATE.lock:
                if host in _STATE.run_allowed_hosts:
                    allowed: Optional[bool] = True
                elif host in _STATE.run_denied_hosts:
                    allowed = False
                else:
                    allowed = None
            if allowed is None:
                try:
                    allowed = bool(asker(host, purpose))
                except ModuleError:
                    _notify(host, "not_sent")
                    raise
                except Exception:  # noqa: BLE001
                    allowed = False
                with _STATE.lock:
                    if allowed:
                        _STATE.run_allowed_hosts.add(host)
                    else:
                        _STATE.run_denied_hosts.add(host)
        if allowed:
            log.info("%s (%s): the user allowed your own IP for this prompt", host, purpose)
            notified = set()
            guarded = _with_redirect_guard(
                handlers,
                route="own_ip",
                purpose=purpose,
                isolation=isolation,
                settings=settings,
                notified_hosts=notified,
            )
            resp = _direct_opener(guarded).open(req, timeout=timeout)
            if host not in notified:
                _notify(host, "own_ip")
            return resp
    if not can_ask_own_ip:
        msg = page_blocked_msg
    elif last is not None:
        detail = f"HTTP {last.code}" if isinstance(last, urllib.error.HTTPError) else type(last).__name__
        msg = f"{host} ({purpose}) refused the request through Tor ({detail}); it was not sent from your own IP."
    else:
        msg = f"{host} ({purpose}) doesn't work over Tor; it was not sent from your own IP."
    _notify(host, "not_sent")
    raise _err(
        "tor_blocked",
        msg,
        host=host,
        purpose=purpose,
    )


def urlopen(
    url: Any,
    data: Optional[bytes] = None,
    timeout: Any = socket._GLOBAL_DEFAULT_TIMEOUT,  # type: ignore[attr-defined]
    *,
    purpose: str,
    handlers: tuple[Any, ...] = (),
    isolation: Optional[str] = None,
) -> Any:
    """urllib.request.urlopen through the network layer (Tor, or direct for loopback)."""
    req = url if isinstance(url, urllib.request.Request) else urllib.request.Request(url, data=data)
    if data is not None and isinstance(url, urllib.request.Request):
        req.data = data
    return _open(req, timeout, purpose, tuple(handlers), isolation)


class _Opener:
    def __init__(self, handlers: tuple[Any, ...], purpose: str, isolation: Optional[str] = None) -> None:
        self._handlers = handlers
        self._purpose = purpose
        self._isolation = isolation

    def open(self, url: Any, data: Optional[bytes] = None, timeout: Any = socket._GLOBAL_DEFAULT_TIMEOUT) -> Any:  # type: ignore[attr-defined]
        return urlopen(url, data, timeout, purpose=self._purpose, handlers=self._handlers, isolation=self._isolation)


def build_opener(*handlers: Any, purpose: str, isolation: Optional[str] = None) -> _Opener:
    """urllib.request.build_opener through the network layer; keeps the caller's handlers.

    isolation: a credential from fresh_isolation() to use a Tor circuit of its own (default: this run's).
    """
    return _Opener(tuple(handlers), purpose, isolation)


def probe_socks(timeout: float = 2.0) -> tuple[bool, str]:
    """Fast local check: open a TCP connection to the SOCKS5 port and send a SOCKS5 greeting.

    Sends the RFC 1928 client greeting (version 5, 1 auth method: no-auth, ``b"\\x05\\x01\\x00"``)
    and checks for a valid 2-byte SOCKS5 method-selection reply (``reply[0] == 0x05`` and
    ``reply[1] != 0xff``). This confirms Tor (or another SOCKS5 proxy) is listening locally
    without waiting for a Tor circuit or remote DNS.
    """
    settings = current_settings()
    where = f"{settings.socks_host}:{settings.socks_port}"
    try:
        with socket.create_connection((settings.socks_host, settings.socks_port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            sock.sendall(b"\x05\x01\x00")
            reply = b""
            while len(reply) < 2:
                chunk = sock.recv(2 - len(reply))
                if not chunk:
                    break
                reply += chunk
    except OSError:
        return False, f"NOT reachable at {where}"
    if len(reply) == 2 and reply[0] == 0x05 and reply[1] != 0xFF:
        return True, f"running at {where}"
    return False, f"NOT reachable at {where} (not a SOCKS5 proxy)"


def check_tor(timeout: float = 20.0) -> tuple[bool, str]:
    """Ask check.torproject.org through the SOCKS port whether requests leave through Tor."""
    if socks is None:
        return False, PYSOCKS_MISSING_MESSAGE
    settings = current_settings()
    where = f"{settings.socks_host}:{settings.socks_port}"
    try:
        opener = _tor_opener((), fresh_isolation(), settings)
        req = urllib.request.Request(TOR_CHECK_URL, headers={"User-Agent": GENERIC_USER_AGENT})
        with opener.open(req, timeout=timeout) as resp:
            data = json.loads(resp.read(10000).decode("utf-8", "replace"))
    except Exception as exc:  # noqa: BLE001
        if _proxy_unreachable(exc):
            return False, f"NOT reachable at {where}"
        return False, f"reached {where}, but the Tor check failed ({type(exc).__name__})"
    if isinstance(data, dict) and data.get("IsTor") is True:
        return True, "connected (exit IP is a Tor exit)"
    return False, f"reached {where}, but the exit is not a Tor exit"

