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

from .hidden_text_filter import PageLine, filter_html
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
    page_texts: tuple[str, ...] = ()
    page_lines: tuple[tuple[str, ...], ...] = ()
    scan_pages: tuple[int, ...] = ()
    page_line_info: tuple[tuple[PageLine, ...], ...] = ()
    large_images: tuple[tuple[tuple[float, float, float, float], ...], ...] = ()


def pdf_visible_text(data: bytes) -> PdfText:
    """Extract only visible text from raw PDF bytes and report finding counts/flags."""
    page = filter_pdf(data, max_pages=MAX_PDF_PAGES)
    hidden_count = sum(1 for f in page.findings if f.severity == "suspicious")
    unresolved_count = sum(1 for f in page.findings if f.severity == "unresolved")
    flags = tuple(
        sorted({f.reason for f in page.findings if f.severity in ("suspicious", "unresolved")})
    )
    page_lines = tuple(
        tuple(ln for ln in pt.splitlines() if ln.strip()) for pt in page.page_texts
    )
    return PdfText(
        text=page.visible_text,
        hidden_count=hidden_count,
        unresolved_count=unresolved_count,
        flags=flags,
        page_texts=page.page_texts,
        page_lines=page_lines,
        scan_pages=page.scan_pages,
        page_line_info=page.page_line_info,
        large_images=page.large_images,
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
    flag_set = {f.reason for f in page.findings if f.severity in ("suspicious", "unresolved")}
    if page.unresolved_css:
        flag_set.add("unresolved_css")
        if unresolved_count == 0:
            unresolved_count = 1
    flags = tuple(sorted(flag_set))
    return HtmlText(
        text=page.visible_text,
        hidden_count=hidden_count,
        unresolved_count=unresolved_count,
        flags=flags,
    )


__all__ = [
    "HtmlText",
    "MAX_PDF_PAGES",
    "PageLine",
    "PdfRejected",
    "PdfText",
    "PdfTooManyPages",
    "html_visible_text",
    "pdf_visible_text",
]
