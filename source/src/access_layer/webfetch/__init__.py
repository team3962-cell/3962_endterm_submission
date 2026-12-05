"""Untrusted web fetching, visible-text extraction, keyless search, and answer validation.

Purpose:
    Support the `websearch` tool with safe HTTP(S) fetching, hidden-HTML filtering,
    pluggable keyless search providers, and deterministic answer validation.

Inputs / Outputs:
    - make_fetcher, visible_text, SearchProvider, SEARCH_PROVIDERS,
      DuckDuckGoHtmlProvider, validate_answer.

Failure codes:
    - ModuleError from `webfetch.fetch`, `webfetch.visible_text`,
      `webfetch.search`, or `webfetch.validate`.
"""
from .fetch import http_request, make_fetcher
from .search import (
    DuckDuckGoHtmlProvider,
    SEARCH_PROVIDERS,
    SearXNGProvider,
    SearchProvider,
    TavilyProvider,
)
from .validate import (
    clean_untrusted_text,
    strip_tags,
    validate_answer,
    validate_yes_no_with_quote,
)
from .visible_text import plain_tag_strip, visible_text

__all__ = [
    "http_request",
    "make_fetcher",
    "plain_tag_strip",
    "visible_text",
    "SearchProvider",
    "SEARCH_PROVIDERS",
    "DuckDuckGoHtmlProvider",
    "SearXNGProvider",
    "TavilyProvider",
    "clean_untrusted_text",
    "strip_tags",
    "validate_answer",
    "validate_yes_no_with_quote",
]
