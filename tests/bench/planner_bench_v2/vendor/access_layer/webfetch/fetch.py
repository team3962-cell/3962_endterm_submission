"""Safe HTTP/HTTPS GET fetcher with SSRF blocking, size/time limits, and visible-text filtering.

Purpose:
    Build a `Callable[[str], str]` URL fetcher that performs a single HTTP(S) GET (no cookies,
    generic User-Agent, safe redirects only), blocks loopback/private/link-local hosts, enforces
    timeout, size, and text content-type limits, and passes the response through `visible_text`.

Inputs / Outputs:
    - make_fetcher(proxy=None, timeout=15, max_bytes=2_000_000, *, resolver=None, opener=None)
      -> Callable[[str], str]

Failure codes:
    - ModuleError("webfetch.fetch", "bad_url", ...): non-http/https URL, missing host, or unsafe redirect.
    - ModuleError("webfetch.fetch", "proxy_unsupported", ...): proxy scheme unsupported by stdlib urllib.
    - ModuleError("webfetch.fetch", "blocked_host", ...): host is or resolves to loopback/private/link-local IP.
    - ModuleError("webfetch.fetch", "timeout", ...): request timed out.
    - ModuleError("webfetch.fetch", "too_large", ...): Content-Length or body exceeds max_bytes.
    - ModuleError("webfetch.fetch", "bad_content_type", ...): missing or non-text Content-Type.
    - ModuleError("webfetch.fetch", "http_error", ...): non-2xx HTTP status.
    - ModuleError("webfetch.fetch", "fetch_failed", ...): DNS resolution or network transport failure.
"""
from __future__ import annotations
from contextlib import nullcontext
import ipaddress
import re
import socket
import time
from typing import Any, Callable, Iterable, Optional
import urllib.error
import urllib.parse
import urllib.request

from ..core import ModuleError
from .. import visibility
from .visible_text import visible_text

MODULE = "webfetch.fetch"
DEFAULT_USER_AGENT = "Mozilla/5.0 (compatible; AccessLayer/1.0)"
_TEXT_APPLICATION_TYPES = frozenset({"application/xhtml+xml", "application/xml", "application/json"})
_HTML_MIME_TYPES = frozenset({"text/html", "application/xhtml+xml"})
_CHARSET_RE = re.compile(r"charset\s*=\s*['\"]?([A-Za-z0-9._-]+)['\"]?", re.I)


class _HtmlVisibleText(str):
    """String subtype carrying HTML visibility filter counts without exposing hidden text."""

    hidden_count: int
    unresolved_count: int
    flags: tuple[str, ...]

    def __new__(
        cls,
        text: str,
        *,
        hidden_count: int = 0,
        unresolved_count: int = 0,
        flags: tuple[str, ...] = (),
    ) -> _HtmlVisibleText:
        obj = super().__new__(cls, text)
        obj.hidden_count = hidden_count
        obj.unresolved_count = unresolved_count
        obj.flags = tuple(flags)
        return obj


def _default_resolver(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos if info[4]]


def _is_blocked_ip(ip_str: str) -> bool:
    clean = ip_str.split("%", 1)[0]
    ip = ipaddress.ip_address(clean)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        if _is_blocked_ip(str(ip.ipv4_mapped)):
            return True
    return (
        ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or ip.is_unspecified
        or ip.is_multicast
        or ip.is_reserved
    )


def _validate_url_syntax(url: str) -> urllib.parse.SplitResult:
    if not isinstance(url, str) or not url or any(ch.isspace() or ord(ch) < 0x20 for ch in url):
        raise ModuleError(MODULE, "bad_url", f"invalid URL: {url!r}")
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ModuleError(MODULE, "bad_url", f"unsupported URL scheme {parsed.scheme!r}", {"url": url})
    try:
        host = parsed.hostname
        _ = parsed.port
    except ValueError as e:
        raise ModuleError(MODULE, "bad_url", f"malformed URL host or port: {e}", {"url": url}) from e
    if not host:
        raise ModuleError(MODULE, "bad_url", "URL has no host", {"url": url})
    return parsed


def _check_host_allowed(host: str, resolver: Callable[[str], Iterable[str]]) -> None:
    lower = host.rstrip(".").lower()
    if lower == "localhost" or lower.endswith(".localhost"):
        raise ModuleError(MODULE, "blocked_host", f"refusing local host {host!r}", {"host": host})
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
        is_literal = True
    except ValueError:
        is_literal = False

    if is_literal:
        if "%" in host or _is_blocked_ip(host):
            raise ModuleError(MODULE, "blocked_host", f"refusing blocked IP {host!r}", {"host": host})
        return

    try:
        addrs = list(resolver(host))
    except OSError as e:
        raise ModuleError(MODULE, "fetch_failed", f"DNS resolution failed for {host!r}: {e}", {"host": host}) from e
    if not addrs:
        raise ModuleError(MODULE, "fetch_failed", f"DNS returned no addresses for {host!r}", {"host": host})
    for addr in addrs:
        try:
            blocked = "%" in addr or _is_blocked_ip(addr)
        except ValueError as e:
            raise ModuleError(MODULE, "blocked_host", f"invalid resolved address {addr!r}", {"host": host}) from e
        if blocked:
            raise ModuleError(MODULE, "blocked_host", f"host {host!r} resolved to blocked address {addr}",
                              {"host": host, "address": addr})


def _validate_target(url: str, resolver: Callable[[str], Iterable[str]]) -> urllib.parse.SplitResult:
    parsed = _validate_url_syntax(url)
    assert parsed.hostname is not None
    _check_host_allowed(parsed.hostname, resolver)
    return parsed


def _close_quietly(fp: Any) -> None:
    if fp is not None and hasattr(fp, "close"):
        try:
            fp.close()
        except Exception:
            pass


def _get_redirect_location(headers: Any) -> Optional[str]:
    if headers is None:
        return None
    for name in ("location", "uri"):
        if hasattr(headers, "get"):
            val = headers.get(name)
            if val is not None:
                return str(val)
        if hasattr(headers, "items"):
            for k, v in headers.items():
                if str(k).lower() == name and v is not None:
                    return str(v)
    return None


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    max_redirections = 5

    def __init__(self, resolver: Callable[[str], Iterable[str]]) -> None:
        self._resolver = resolver

    def http_error_302(self, req, fp, code, msg, headers):
        loc = _get_redirect_location(headers)
        if loc is not None:
            if not loc.strip():
                _close_quietly(fp)
                raise ModuleError(MODULE, "bad_url", f"empty redirect URL: {loc!r}", {"url": loc})
            try:
                parsed = urllib.parse.urlsplit(loc)
            except ValueError as e:
                _close_quietly(fp)
                raise ModuleError(MODULE, "bad_url", f"malformed redirect URL {loc!r}: {e}", {"url": loc}) from e
            scheme = parsed.scheme.lower()
            if scheme and scheme not in ("http", "https"):
                _close_quietly(fp)
                raise ModuleError(
                    MODULE,
                    "bad_url",
                    f"unsupported redirect URL scheme {scheme!r}",
                    {"url": loc, "scheme": scheme},
                )
        return super().http_error_302(req, fp, code, msg, headers)

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        deadline = getattr(req, "_webfetch_deadline", None)
        remaining: Optional[float] = None
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ModuleError(MODULE, "timeout", f"timed out fetching {newurl}", {"url": newurl})
            if fp is not None:
                _set_response_timeout(fp, remaining)
        _validate_target(newurl, self._resolver)
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ModuleError(MODULE, "timeout", f"timed out fetching {newurl}", {"url": newurl})
            req.timeout = remaining
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None:
            new_req.remove_header("Cookie")
            if deadline is not None and remaining is not None:
                setattr(new_req, "_webfetch_deadline", deadline)
                new_req.timeout = remaining
        return new_req


def _validate_proxy(proxy: str) -> str:
    if not isinstance(proxy, str) or not proxy or any(ch.isspace() or ord(ch) < 0x20 for ch in proxy):
        raise ModuleError(MODULE, "proxy_unsupported", f"invalid proxy URL: {proxy!r}")
    parsed = urllib.parse.urlsplit(proxy)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise ModuleError(
            MODULE,
            "proxy_unsupported",
            f"stdlib urllib cannot speak proxy scheme {scheme!r}; use an http/https proxy",
            {"scheme": scheme},
        )
    try:
        host = parsed.hostname
        _ = parsed.port
    except ValueError as e:
        raise ModuleError(MODULE, "proxy_unsupported", f"malformed proxy URL: {e}") from e
    if not host:
        raise ModuleError(MODULE, "proxy_unsupported", "proxy URL has no host")
    return proxy


def _build_default_opener(proxy: Optional[str], resolver: Callable[[str], Iterable[str]]) -> urllib.request.OpenerDirector:
    opener = urllib.request.OpenerDirector()
    if proxy is not None:
        opener.add_handler(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    else:
        opener.add_handler(urllib.request.ProxyHandler({}))
    opener.add_handler(urllib.request.HTTPHandler())
    opener.add_handler(urllib.request.HTTPSHandler())
    opener.add_handler(_SafeRedirectHandler(resolver))
    opener.add_handler(urllib.request.HTTPErrorProcessor())
    opener.add_handler(urllib.request.HTTPDefaultErrorHandler())
    return opener


def _header_get(headers: Any, name: str, default: str = "") -> str:
    if headers is None:
        return default
    if hasattr(headers, "get"):
        val = headers.get(name)
        return str(val) if val is not None else default
    return default


def _parse_content_type(content_type: str) -> tuple[str, str]:
    mime = content_type.split(";", 1)[0].strip().lower()
    if not (mime.startswith("text/") or mime in _TEXT_APPLICATION_TYPES):
        raise ModuleError(
            MODULE,
            "bad_content_type",
            f"non-text content type {mime or '<missing>'!r}",
            {"content_type": content_type},
        )
    m = _CHARSET_RE.search(content_type)
    return mime, (m.group(1) if m else "utf-8")


def _check_content_type(content_type: str) -> str:
    return _parse_content_type(content_type)[1]


def _set_response_timeout(resp: Any, remaining: float) -> None:
    cur = resp
    for _ in range(6):
        if cur is None:
            return
        if isinstance(cur, socket.socket):
            try:
                cur.settimeout(remaining)
            except OSError:
                pass
            return
        nxt = getattr(cur, "fp", None)
        if nxt is None:
            nxt = getattr(cur, "raw", None)
        if nxt is None:
            nxt = getattr(cur, "_sock", None)
        if nxt is cur:
            return
        cur = nxt


def _read_limited(
    resp: Any,
    max_bytes: int,
    deadline: Optional[float] = None,
    url: str = "",
) -> bytes:
    chunks: list[bytes] = []
    total = 0
    chunk_size = min(65536, max_bytes + 1)
    while True:
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ModuleError(MODULE, "timeout", f"timed out fetching {url}", {"url": url})
            _set_response_timeout(resp, remaining)
        try:
            chunk = resp.read(chunk_size)
            single_shot = False
        except TypeError:
            chunk = resp.read()
            single_shot = True
        if deadline is not None and time.monotonic() > deadline:
            raise ModuleError(MODULE, "timeout", f"timed out fetching {url}", {"url": url})
        if not chunk:
            break
        if isinstance(chunk, str):
            chunk = chunk.encode("utf-8")
        total += len(chunk)
        if total > max_bytes:
            raise ModuleError(MODULE, "too_large", f"response exceeds {max_bytes} bytes", {"max_bytes": max_bytes})
        chunks.append(chunk)
        if single_shot:
            break
    return b"".join(chunks)


def make_fetcher(
    proxy: Optional[str] = None,
    timeout: float = 15,
    max_bytes: int = 2_000_000,
    *,
    resolver: Optional[Callable[[str], Iterable[str]]] = None,
    opener: Any = None,
) -> Callable[[str], str]:
    """Return a single-GET URL fetcher that blocks local/private hosts and extracts visible text."""
    if timeout <= 0 or max_bytes <= 0:
        raise ModuleError(MODULE, "bad_config", "timeout and max_bytes must be positive")
    checked_proxy = _validate_proxy(proxy) if proxy is not None else None
    resolve = resolver if resolver is not None else _default_resolver
    transport = opener if opener is not None else _build_default_opener(checked_proxy, resolve)

    def fetch(url: str) -> str:
        deadline = time.monotonic() + timeout
        _validate_target(url, resolve)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ModuleError(MODULE, "timeout", f"timed out fetching {url}", {"url": url})
        req = urllib.request.Request(
            url,
            method="GET",
            headers={
                "User-Agent": DEFAULT_USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.1",
            },
        )
        setattr(req, "_webfetch_deadline", deadline)
        try:
            raw_open = (
                transport.open(req, timeout=remaining)
                if hasattr(transport, "open")
                else transport(req, timeout=remaining)
            )
            ctx_mgr = raw_open if hasattr(raw_open, "__enter__") else nullcontext(raw_open)
            with ctx_mgr as resp:
                if time.monotonic() > deadline:
                    raise ModuleError(MODULE, "timeout", f"timed out fetching {url}", {"url": url})
                final_url = resp.geturl() if hasattr(resp, "geturl") else None
                if isinstance(final_url, str) and final_url:
                    _validate_target(final_url, resolve)
                headers = getattr(resp, "headers", None) or (resp.info() if hasattr(resp, "info") else None)
                cl_raw = _header_get(headers, "Content-Length")
                if cl_raw:
                    try:
                        if int(cl_raw.strip()) > max_bytes:
                            raise ModuleError(
                                MODULE,
                                "too_large",
                                f"Content-Length {cl_raw} exceeds {max_bytes} bytes",
                                {"max_bytes": max_bytes, "content_length": cl_raw},
                            )
                    except ValueError:
                        pass
                mime, charset = _parse_content_type(_header_get(headers, "Content-Type"))
                raw_bytes = _read_limited(resp, max_bytes, deadline=deadline, url=url)
        except ModuleError:
            raise
        except urllib.error.HTTPError as e:
            raise ModuleError(MODULE, "http_error", f"HTTP {e.code} fetching {url}", {"status": e.code, "url": url}) from e
        except (TimeoutError, socket.timeout) as e:
            raise ModuleError(MODULE, "timeout", f"timed out fetching {url}", {"url": url}) from e
        except urllib.error.URLError as e:
            if isinstance(e.reason, (TimeoutError, socket.timeout)):
                raise ModuleError(MODULE, "timeout", f"timed out fetching {url}", {"url": url}) from e
            raise ModuleError(MODULE, "fetch_failed", f"failed fetching {url}: {e.reason}", {"url": url}) from e
        except OSError as e:
            raise ModuleError(MODULE, "fetch_failed", f"failed fetching {url}: {e}", {"url": url}) from e

        try:
            decoded = raw_bytes.decode(charset, errors="replace")
        except LookupError:
            decoded = raw_bytes.decode("utf-8", errors="replace")
        if mime in _HTML_MIME_TYPES:
            res = visibility.html_visible_text(decoded)
            return _HtmlVisibleText(
                res.text,
                hidden_count=res.hidden_count,
                unresolved_count=res.unresolved_count,
                flags=res.flags,
            )
        return visible_text(decoded)

    return fetch
