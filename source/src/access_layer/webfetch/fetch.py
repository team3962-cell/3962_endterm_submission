"""Safe HTTP/HTTPS GET fetcher with SSRF blocking, size/time limits, and visible-text filtering.

Purpose:
    Build a `Callable[[str], str]` URL fetcher that performs a single HTTP(S) GET (no cookies,
    generic User-Agent, safe redirects only), blocks loopback/private/link-local hosts, enforces
    timeout, size, and text content-type limits, and passes the response through `visible_text`.
    In Tor mode no local DNS lookup is made; local-only hostnames are refused by name and private
    addresses behind public names are left to the Tor exit policy.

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
import zlib

from .boilerplate import strip_boilerplate
from ..core import ModuleError
from ..net import transport as net_transport
from .. import visibility
from .visible_text import _HtmlVisibleText, non_html_visible_text, plain_tag_strip

MODULE = "webfetch.fetch"
# Headers of a common browser, and nothing else: naming our app would mark our requests and
# shrink the anonymity set (C14, FIX51). FIX61: the whole set is Firefox 140 ESR's defaults (the
# base of Tor Browser 15), so the headers agree with each other. A browser user agent sent with
# no Accept-Language or Accept-Encoding is a bot signal: DuckDuckGo answered 11 of 12 such
# searches with its bot check, and 0 of 12 once the full set was sent. No cookies, no Referer,
# no language beyond en-US (Tor Browser's own default).
DEFAULT_USER_AGENT = net_transport.GENERIC_USER_AGENT
DEFAULT_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
DEFAULT_ACCEPT_LANGUAGE = "en-US,en;q=0.5"
DEFAULT_ACCEPT_ENCODING = "gzip, deflate"


def default_headers() -> dict[str, str]:
    return {
        "User-Agent": DEFAULT_USER_AGENT,
        "Accept": DEFAULT_ACCEPT,
        "Accept-Language": DEFAULT_ACCEPT_LANGUAGE,
        "Accept-Encoding": DEFAULT_ACCEPT_ENCODING,
    }
_TEXT_APPLICATION_TYPES = frozenset({"application/xhtml+xml", "application/xml", "application/json"})
_HTML_MIME_TYPES = frozenset({"text/html", "application/xhtml+xml"})
_CHARSET_RE = re.compile(r"charset\s*=\s*['\"]?([A-Za-z0-9._-]+)['\"]?", re.I)
_LOCAL_ONLY_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa", ".intranet", ".corp")


def _default_resolver(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos if info[4]]


def _auto_resolver(host: str) -> list[str]:
    return _default_resolver(host)


def _check_name_without_dns(host: str) -> None:
    lower = host.rstrip(".").lower()
    if "." not in lower or lower.endswith(_LOCAL_ONLY_SUFFIXES):
        raise ModuleError(MODULE, "blocked_host", f"refusing local-only host {host!r}", {"host": host})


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

    if resolver is _auto_resolver and net_transport.tor_active():
        # Tor mode: no local DNS lookup (it would tell the local DNS server every host). Local-only
        # names are refused here; private addresses behind public names are refused by the Tor exit
        # (ExitPolicyRejectPrivate, Tor's default).
        _check_name_without_dns(host)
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
            old_p, new_p = urllib.parse.urlsplit(req.full_url), urllib.parse.urlsplit(new_req.full_url)
            if (old_p.hostname or "").lower() != (new_p.hostname or "").lower() or (
                old_p.scheme.lower() == "https" and new_p.scheme.lower() == "http"
            ):
                net_transport.drop_secret_headers(new_req)  # Authorization, custom auth headers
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


def _build_default_opener(
    proxy: Optional[str],
    resolver: Callable[[str], Iterable[str]],
    purpose: str = "web page",
    isolation: Optional[str] = None,
) -> Any:
    proxy_handler = (
        urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        if proxy is not None
        else urllib.request.ProxyHandler({})
    )
    return net_transport.build_opener(
        _SafeRedirectHandler(resolver),
        proxy_handler,
        purpose=purpose,
        isolation=isolation,
    )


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


def _decompress_limited(data: bytes, content_encoding: str, max_bytes: int, url: str = "") -> bytes:
    """Undo gzip/deflate Content-Encoding, never producing more than max_bytes (no decompression bomb)."""
    enc = (content_encoding or "").strip().lower()
    if enc in ("", "identity"):
        return data
    if enc in ("gzip", "x-gzip"):
        candidates = (zlib.MAX_WBITS | 16,)
    elif enc == "deflate":
        candidates = (zlib.MAX_WBITS, -zlib.MAX_WBITS)  # zlib-wrapped, or raw deflate from some servers
    else:
        shown = enc[:20]  # the server's header, cut short so it cannot carry page text into logs
        raise ModuleError(
            MODULE, "bad_encoding", f"unsupported Content-Encoding {shown!r} from {url}", {"url": url, "encoding": shown}
        )
    last: Optional[Exception] = None
    for wbits in candidates:
        d = zlib.decompressobj(wbits)
        try:
            out = d.decompress(data, max_bytes + 1)
        except zlib.error as exc:
            last = exc
            continue
        if len(out) > max_bytes or d.unconsumed_tail:
            raise ModuleError(
                MODULE,
                "too_large",
                f"response from {url} unpacks to more than {max_bytes} bytes",
                {"max_bytes": max_bytes, "url": url},
            )
        return out
    raise ModuleError(MODULE, "fetch_failed", f"could not unpack {enc} response from {url}: {last}", {"url": url})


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
    visibility_filter: bool = True,
    purpose: str = "web page",
    isolation: Optional[str] = None,
) -> Callable[[str], str]:
    """Return a single-GET URL fetcher that blocks local/private hosts and extracts visible text.

    isolation: in Tor mode, a credential from net.transport.fresh_isolation() for a circuit of its own.
    """
    if timeout <= 0 or max_bytes <= 0:
        raise ModuleError(MODULE, "bad_config", "timeout and max_bytes must be positive")
    if proxy is not None and net_transport.tor_active():
        raise ModuleError(
            MODULE,
            "proxy_unsupported",
            "an extra proxy cannot be combined with Tor (Settings > Network)",
        )
    checked_proxy = _validate_proxy(proxy) if proxy is not None else None
    resolve = resolver if resolver is not None else _auto_resolver
    transport = (
        opener
        if opener is not None
        else _build_default_opener(checked_proxy, resolve, purpose=purpose, isolation=isolation)
    )

    def fetch(url: str) -> str:
        deadline = time.monotonic() + timeout
        _validate_target(url, resolve)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ModuleError(MODULE, "timeout", f"timed out fetching {url}", {"url": url})
        req = urllib.request.Request(url, method="GET", headers=default_headers())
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
                raw_bytes = _decompress_limited(raw_bytes, _header_get(headers, "Content-Encoding"), max_bytes, url)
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
            if time.monotonic() >= deadline:
                raise ModuleError(MODULE, "timeout", f"timed out fetching {url}", {"url": url})
            if not visibility_filter:
                return plain_tag_strip(decoded)
            # Drop menus, headers, footers, sidebars and reference lists first (removal only), then
            # run the hidden-text visibility filter on what is left.
            res = visibility.html_visible_text(strip_boilerplate(decoded))
            if time.monotonic() >= deadline:
                raise ModuleError(MODULE, "timeout", f"timed out fetching {url}", {"url": url})
            return _HtmlVisibleText(
                res.text,
                hidden_count=res.hidden_count,
                unresolved_count=res.unresolved_count,
                flags=res.flags,
            )
        return non_html_visible_text(decoded)

    return fetch


def http_request(
    url: str,
    *,
    method: str = "GET",
    headers: Optional[dict[str, str]] = None,
    body: Optional[bytes] = None,
    proxy: Optional[str] = None,
    timeout: float = 15,
    max_bytes: int = 2_000_000,
    allow_loopback: bool = False,
    resolver: Optional[Callable[[str], Iterable[str]]] = None,
    opener: Any = None,
    purpose: str = "web search",
) -> str:
    """Perform a single HTTP(S) request with timeout, proxy, and size limits, returning decoded text."""
    if timeout <= 0 or max_bytes <= 0:
        raise ModuleError(MODULE, "bad_config", "timeout and max_bytes must be positive")
    if proxy is not None and net_transport.tor_active():
        raise ModuleError(
            MODULE,
            "proxy_unsupported",
            "an extra proxy cannot be combined with Tor (Settings > Network)",
        )
    checked_proxy = _validate_proxy(proxy) if proxy is not None else None
    resolve = resolver if resolver is not None else _auto_resolver
    transport = opener if opener is not None else _build_default_opener(checked_proxy, resolve, purpose=purpose)

    deadline = time.monotonic() + timeout
    if allow_loopback:
        _validate_url_syntax(url)
    else:
        _validate_target(url, resolve)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ModuleError(MODULE, "timeout", f"timed out fetching {url}", {"url": url})

    req_headers: dict[str, str] = default_headers()
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=body, method=method.upper(), headers=req_headers)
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
            resp_headers = getattr(resp, "headers", None) or (resp.info() if hasattr(resp, "info") else None)
            cl_raw = _header_get(resp_headers, "Content-Length")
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
            raw_bytes = _read_limited(resp, max_bytes, deadline=deadline, url=url)
            raw_bytes = _decompress_limited(raw_bytes, _header_get(resp_headers, "Content-Encoding"), max_bytes, url)
    except ModuleError:
        raise
    except urllib.error.HTTPError as e:
        raise ModuleError(MODULE, "http_error", f"HTTP {e.code} requesting {url}", {"status": e.code, "url": url}) from e
    except (TimeoutError, socket.timeout) as e:
        raise ModuleError(MODULE, "timeout", f"timed out requesting {url}", {"url": url}) from e
    except urllib.error.URLError as e:
        if isinstance(e.reason, (TimeoutError, socket.timeout)):
            raise ModuleError(MODULE, "timeout", f"timed out requesting {url}", {"url": url}) from e
        raise ModuleError(MODULE, "fetch_failed", f"failed requesting {url}: {e.reason}", {"url": url}) from e
    except OSError as e:
        raise ModuleError(MODULE, "fetch_failed", f"failed requesting {url}: {e}", {"url": url}) from e

    return raw_bytes.decode("utf-8", errors="replace")
