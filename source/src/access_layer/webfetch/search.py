"""Search provider contract, registry, and keyless default provider.

Purpose:
    Define the `SearchProvider` protocol, a `Registry[SearchProvider]` (`SEARCH_PROVIDERS`),
    and a keyless default provider (`DuckDuckGoHtmlProvider`) isolated in one small class.

Inputs / Outputs:
    - SearchProvider: Protocol with `name: str` and `search(query: str) -> str`.
    - SEARCH_PROVIDERS: Registry of search providers, pre-populated with `duckduckgo`.
    - DuckDuckGoHtmlProvider: Keyless default using DuckDuckGo's HTML endpoint via `make_fetcher`.

Failure codes:
    - ModuleError("webfetch.search", "bad_query", ...): empty or non-string search query.
    - ModuleError("webfetch.search", "search_blocked", ...): the search engine answered with a
      bot check instead of results. It is reported, never solved or bypassed.
"""
from __future__ import annotations
from html.parser import HTMLParser
import json
import logging
from typing import Any, Callable, Optional, Protocol
import re
import urllib.parse

from ..core import ModuleError, Registry
from ..net import transport as net_transport
from .fetch import _HtmlVisibleText, http_request, make_fetcher

MODULE = "webfetch.search"
log = logging.getLogger(__name__)

# Phrases of DuckDuckGo's bot-check page ("anomaly" challenge). Both must appear, so an ordinary
# results page that happens to mention bots is not mistaken for it.
_DDG_BOT_CHECK_RES = (
    re.compile(r"bots\s+use\s+duckduckgo\s+too", re.IGNORECASE),
    re.compile(r"confirm\s+this\s+search\s+was\s+made\s+by\s+a\s+human", re.IGNORECASE),
)


class SearchProvider(Protocol):
    name: str

    def search(self, query: str) -> str: ...


SEARCH_PROVIDERS: Registry[SearchProvider] = Registry("search_provider")


class DuckDuckGoHtmlProvider:
    """Keyless search provider backed by DuckDuckGo's HTML endpoint (no API key required)."""

    name = "duckduckgo"
    endpoint = "https://html.duckduckgo.com/html/"

    def __init__(self, fetcher: Optional[Callable[[str], str]] = None, proxy: Optional[str] = None) -> None:
        self._fetcher = fetcher
        self._proxy = proxy

    def build_url(self, query: str) -> str:
        return f"{self.endpoint}?q={urllib.parse.quote_plus(query)}"

    def parse_response(self, text: str) -> str:
        stripped = text.strip()
        hidden_count = int(getattr(text, "hidden_count", 0) or 0)
        unresolved_count = int(getattr(text, "unresolved_count", 0) or 0)
        flags = tuple(getattr(text, "flags", ()) or ())
        if hidden_count or unresolved_count or flags or isinstance(text, _HtmlVisibleText):
            return _HtmlVisibleText(
                stripped,
                hidden_count=hidden_count,
                unresolved_count=unresolved_count,
                flags=flags,
            )
        return stripped

    # DuckDuckGo judges Tor exit IPs: in testing (FIX61) it answered most searches from some exits
    # with its bot check and served others. Over Tor, a bot check is retried on a new circuit (a
    # different exit), up to this many tries in all. The retries carry the same masked query and
    # the same generic headers, so they tell DuckDuckGo nothing new. Without Tor every try would
    # come from the same IP address, so there is one try only.
    TOR_ATTEMPTS = 4

    def search(self, query: str) -> str:
        if not isinstance(query, str) or not query.strip():
            raise ModuleError(MODULE, "bad_query", "search query must be a non-empty string")
        url = self.build_url(query.strip())
        use_circuits = (
            self._fetcher is None
            and net_transport.tor_active()
            # If the user already let this host see their own IP for this prompt, every try would
            # come from that same IP: one try only.
            and not net_transport.own_ip_allowed(urllib.parse.urlsplit(url).hostname or "")
        )
        attempts = self.TOR_ATTEMPTS if use_circuits else 1
        for attempt in range(1, attempts + 1):
            if self._fetcher is not None:
                fetcher = self._fetcher
            else:
                isolation = net_transport.fresh_isolation() if attempt > 1 else None
                fetcher = make_fetcher(proxy=self._proxy, purpose="web search DuckDuckGo", isolation=isolation)
            raw = fetcher(url)
            if not all(p.search(str(raw)) for p in _DDG_BOT_CHECK_RES):
                return self.parse_response(raw)
            if attempt < attempts:
                log.info("DuckDuckGo answered with a bot check; trying again on a new Tor circuit (%d of %d)", attempt + 1, attempts)
        raise ModuleError(
            MODULE,
            "search_blocked",
            "DuckDuckGo answered with a bot check instead of search results"
            + (f" on {attempts} different Tor circuits" if attempts > 1 else "")
            + ". Try again later, pick SearXNG (local) under Web search, or give the page URL instead of a search.",
        )


def _format_json_results(raw_json: str, *, provider_label: str, limit: int) -> str:
    try:
        data = json.loads(raw_json)
    except (TypeError, ValueError) as exc:
        raise ModuleError(
            MODULE,
            "search_unavailable",
            f"{provider_label} returned invalid JSON",
        ) from exc
    if not isinstance(data, dict):
        raise ModuleError(
            MODULE,
            "search_unavailable",
            f"{provider_label} returned an unexpected response shape",
        )
    raw_results = data.get("results", [])
    if not isinstance(raw_results, list):
        raise ModuleError(
            MODULE,
            "search_unavailable",
            f"{provider_label} returned an unexpected results list",
        )
    blocks: list[str] = []
    for item in raw_results[:limit]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        url = str(item.get("url") or "").strip()
        content = str(item.get("content") or "").strip()
        lines = [line for line in (title, url, content) if line]
        if lines:
            blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


class _SearXNGHtmlParser(HTMLParser):
    """Extract (title, url, content) blocks from SearXNG's default HTML results page."""

    def __init__(self, limit: int) -> None:
        super().__init__(convert_charrefs=True)
        self._limit = limit
        self.blocks: list[str] = []
        self._in_article = False
        self._article_depth = 0
        self._in_heading = False
        self._in_title_link = False
        self._in_content = False
        self._content_depth = 0
        self._skip_depth = 0
        self._title_parts: list[str] = []
        self._url = ""
        self._content_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if t in ("script", "style"):
            self._skip_depth += 1
            return
        attr_map = dict(attrs)
        cls_tokens = set((attr_map.get("class") or "").split())
        if not self._in_article:
            if t == "article" and "result" in cls_tokens:
                self._in_article = True
                self._article_depth = 1
                self._in_heading = False
                self._in_title_link = False
                self._in_content = False
                self._content_depth = 0
                self._title_parts = []
                self._url = ""
                self._content_parts = []
            return
        if t == "article":
            self._article_depth += 1
        elif t in ("h3", "h4"):
            self._in_heading = True
        elif self._in_heading and t == "a" and not self._url:
            self._url = str(attr_map.get("href") or "").strip()
            self._in_title_link = True
        elif not self._in_content and t == "p" and "content" in cls_tokens:
            self._in_content = True
            self._content_depth = 1
        elif self._in_content and t == "p":
            self._content_depth += 1

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style"):
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if not self._in_article:
            return
        if t == "a" and self._in_title_link:
            self._in_title_link = False
        elif t in ("h3", "h4") and self._in_heading:
            self._in_heading = False
            self._in_title_link = False
        elif self._in_content and t == "p":
            self._content_depth -= 1
            if self._content_depth <= 0:
                self._in_content = False
                self._content_depth = 0
        elif t == "article":
            self._article_depth -= 1
            if self._article_depth <= 0:
                self._in_article = False
                self._article_depth = 0
                if len(self.blocks) < self._limit:
                    title = " ".join("".join(self._title_parts).split())
                    content = " ".join("".join(self._content_parts).split())
                    lines = [line for line in (title, self._url, content) if line]
                    if lines:
                        self.blocks.append("\n".join(lines))

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0 or not self._in_article:
            return
        if self._in_title_link:
            self._title_parts.append(data)
        elif self._in_content:
            self._content_parts.append(data)


def _format_searxng_html_results(raw_html: str, *, limit: int) -> str:
    parser = _SearXNGHtmlParser(limit=limit)
    parser.feed(raw_html)
    parser.close()
    return "\n\n".join(parser.blocks)


class SearXNGProvider:
    """Search provider backed by a user-configured SearXNG endpoint (JSON with HTML fallback)."""

    name = "searxng"
    MAX_RESULTS = 8

    def __init__(
        self,
        base_url: str,
        *,
        fetcher: Optional[Callable[[str], str]] = None,
        proxy: Optional[str] = None,
        timeout: float = 15,
    ) -> None:
        self.endpoint = base_url.rstrip("/")
        self._fetcher = fetcher
        self._proxy = proxy
        self._timeout = timeout

    def build_url(self, query: str) -> str:
        return f"{self.endpoint}/search?q={urllib.parse.quote_plus(query)}&format=json"

    def build_html_url(self, query: str) -> str:
        return f"{self.endpoint}/search?q={urllib.parse.quote_plus(query)}"

    def _fetch(self, url: str, *, accept: str) -> str:
        if self._fetcher is not None:
            return self._fetcher(url)
        return http_request(
            url,
            method="GET",
            headers={"Accept": accept},
            proxy=self._proxy,
            timeout=self._timeout,
            allow_loopback=True,
            purpose="web search SearXNG",
        )

    def search(self, query: str) -> str:
        if not isinstance(query, str) or not query.strip():
            raise ModuleError(MODULE, "bad_query", "search query must be a non-empty string")
        cleaned = query.strip()
        url = self.build_url(cleaned)
        try:
            raw = self._fetch(url, accept="application/json")
            return _format_json_results(raw, provider_label="SearXNG", limit=self.MAX_RESULTS)
        except ModuleError as exc:
            if exc.code == "http_error":
                status = exc.details.get("status") if isinstance(exc.details, dict) else None
                if status == 403:
                    # Stock SearXNG disables format=json by default; fall back to HTML search.
                    try:
                        raw_html = self._fetch(self.build_html_url(cleaned), accept="text/html")
                        return _format_searxng_html_results(raw_html, limit=self.MAX_RESULTS)
                    except ModuleError as html_exc:
                        html_status = (
                            html_exc.details.get("status")
                            if isinstance(html_exc.details, dict)
                            else None
                        )
                        if html_exc.code == "http_error" and html_status == 403:
                            raise ModuleError(
                                MODULE,
                                "search_unavailable",
                                "SearXNG JSON output is disabled (enable formats: [html, json] in SearXNG settings.yml).",
                            ) from html_exc
                        exc = html_exc
                        status = html_status
                if status is not None:
                    raise ModuleError(
                        MODULE,
                        "search_unavailable",
                        f"SearXNG returned HTTP {status}",
                    ) from exc
                if exc.code == "http_error":
                    raise ModuleError(MODULE, "search_unavailable", "SearXNG HTTP error") from exc
            if exc.code == "timeout":
                raise ModuleError(
                    MODULE,
                    "search_unavailable",
                    f"SearXNG timed out at {self.endpoint}",
                ) from exc
            if exc.code == "fetch_failed":
                raise ModuleError(
                    MODULE,
                    "search_unavailable",
                    f"SearXNG is not running at {self.endpoint}",
                ) from exc
            raise


class TavilyProvider:
    """Search provider backed by Tavily's REST search API (basic depth, 1 credit/query)."""

    name = "tavily"
    endpoint = "https://api.tavily.com/search"
    MAX_RESULTS = 5

    def __init__(
        self,
        api_key: Optional[str],
        *,
        requester: Optional[Callable[[str, dict[str, str], dict[str, Any]], str]] = None,
        proxy: Optional[str] = None,
        timeout: float = 15,
    ) -> None:
        self._api_key = api_key.strip() if isinstance(api_key, str) else ""
        self._requester = requester
        self._proxy = proxy
        self._timeout = timeout

    def search(self, query: str) -> str:
        if not isinstance(query, str) or not query.strip():
            raise ModuleError(MODULE, "bad_query", "search query must be a non-empty string")
        if not self._api_key:
            raise ModuleError(MODULE, "missing_api_key", "Tavily API key is not configured")
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        payload: dict[str, Any] = {
            "query": query.strip(),
            "search_depth": "basic",
            "max_results": self.MAX_RESULTS,
            "include_answer": False,
            "include_raw_content": False,
        }
        try:
            if self._requester is not None:
                raw = self._requester(self.endpoint, headers, payload)
            else:
                body = json.dumps(payload).encode("utf-8")
                raw = http_request(
                    self.endpoint,
                    method="POST",
                    headers=headers,
                    body=body,
                    proxy=self._proxy,
                    timeout=self._timeout,
                    allow_loopback=False,
                    purpose="web search Tavily",
                )
        except ModuleError as exc:
            if exc.code == "http_error":
                status = exc.details.get("status") if isinstance(exc.details, dict) else None
                if status in (401, 403):
                    raise ModuleError(
                        MODULE,
                        "search_unavailable",
                        "Tavily rejected the API key",
                    ) from exc
                if status == 429:
                    raise ModuleError(
                        MODULE,
                        "search_unavailable",
                        "Tavily rate limit exceeded",
                    ) from exc
                raise ModuleError(
                    MODULE,
                    "search_unavailable",
                    f"Tavily returned HTTP {status}" if status is not None else "Tavily HTTP error",
                ) from exc
            if exc.code == "timeout":
                raise ModuleError(MODULE, "search_unavailable", "Tavily search request timed out") from exc
            if exc.code == "fetch_failed":
                raise ModuleError(MODULE, "search_unavailable", "Tavily search request failed") from exc
            raise
        return _format_json_results(raw, provider_label="Tavily", limit=self.MAX_RESULTS)


SEARCH_PROVIDERS.register(DuckDuckGoHtmlProvider.name)(DuckDuckGoHtmlProvider())
