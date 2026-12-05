"""Visibility filters for untrusted document and HTML content.

Public API:
    MAX_PDF_PAGES = 30
    pdf_visible_text(data: bytes) -> PdfText
    PdfText(text: str, hidden_count: int, unresolved_count: int, flags: tuple[str, ...])
    PdfRejected
    PdfTooManyPages
    html_visible_text(html: str) -> HtmlText
    HtmlText(text: str, hidden_count: int, unresolved_count: int, flags: tuple[str, ...])

Only visible text is returned; hidden and unresolved text are counted and
flagged by reason code without exposing their contents.
"""
from __future__ import annotations

from dataclasses import dataclass

from .hidden_text_filter import filter_html
from .pdf_visibility_filter import (
    MAX_PAGES as MAX_PDF_PAGES,
    PdfRejected,
    PdfTooManyPages,
    filter_pdf,
)


@dataclass(frozen=True)
class PdfText:
    """Result of PDF visibility filtering; never carries hidden or unresolved text."""

    text: str
    hidden_count: int
    unresolved_count: int
    flags: tuple[str, ...]


def pdf_visible_text(data: bytes) -> PdfText:
    """Extract only visible text from raw PDF bytes and report finding counts/flags."""
    page = filter_pdf(data, max_pages=MAX_PDF_PAGES)
    hidden_count = sum(1 for f in page.findings if f.severity == "suspicious")
    unresolved_count = sum(1 for f in page.findings if f.severity == "unresolved")
    flags = tuple(
        sorted({f.reason for f in page.findings if f.severity in ("suspicious", "unresolved")})
    )
    return PdfText(
        text=page.visible_text,
        hidden_count=hidden_count,
        unresolved_count=unresolved_count,
        flags=flags,
    )


@dataclass(frozen=True)
class HtmlText:
    """Result of HTML visibility filtering; never carries hidden or unresolved text."""

    text: str
    hidden_count: int
    unresolved_count: int
    flags: tuple[str, ...]


def html_visible_text(html: str) -> HtmlText:
    """Extract only visible text from raw HTML and report finding counts/flags."""
    if not isinstance(html, str):
        raise TypeError("HTML payload must be a string")
    page = filter_html(html)
    hidden_count = sum(1 for f in page.findings if f.severity == "suspicious")
    unresolved_count = sum(1 for f in page.findings if f.severity == "unresolved")
    flags = tuple(
        sorted({f.reason for f in page.findings if f.severity in ("suspicious", "unresolved")})
    )
    return HtmlText(
        text=page.visible_text,
        hidden_count=hidden_count,
        unresolved_count=unresolved_count,
        flags=flags,
    )


__all__ = [
    "HtmlText",
    "MAX_PDF_PAGES",
    "PdfRejected",
    "PdfText",
    "PdfTooManyPages",
    "html_visible_text",
    "pdf_visible_text",
]
