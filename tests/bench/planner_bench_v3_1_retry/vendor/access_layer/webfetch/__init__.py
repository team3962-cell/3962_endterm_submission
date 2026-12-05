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
from .fetch import make_fetcher
from .search import DuckDuckGoHtmlProvider, SEARCH_PROVIDERS, SearchProvider
from .validate import (
    clean_untrusted_text,
    strip_tags,
    validate_answer,
    validate_yes_no_with_quote,
)
from .visible_text import visible_text

__all__ = [
    "make_fetcher",
    "visible_text",
    "SearchProvider",
    "SEARCH_PROVIDERS",
    "DuckDuckGoHtmlProvider",
    "clean_untrusted_text",
    "strip_tags",
    "validate_answer",
    "validate_yes_no_with_quote",
]
