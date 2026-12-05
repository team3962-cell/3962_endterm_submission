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

try:
    import pymupdf
except ImportError:  # pragma: no cover - older installs
    import fitz as pymupdf  # type: ignore[no-redef]

from .hidden_text_filter import filter_html
from .pdf_visibility_filter import MAX_BYTES, PdfRejected, filter_pdf

# Team decision of 15 Nov 2026 (measured on 60 documents): extraction accuracy
# was ~80-90% under 50 pages and fell to ~70% above 50 pages; cap at 30 pages.
MAX_PDF_PAGES = 30


class PdfTooManyPages(PdfRejected):
    """Raised when a PDF exceeds MAX_PDF_PAGES (refused, never truncated)."""

    def __init__(self, pages: int, max_pages: int = MAX_PDF_PAGES) -> None:
        self.pages = pages
        self.max_pages = max_pages
        super().__init__("pdf_too_many_pages")


@dataclass(frozen=True)
class PdfText:
    """Result of PDF visibility filtering; never carries hidden or unresolved text."""

    text: str
    hidden_count: int
    unresolved_count: int
    flags: tuple[str, ...]


def pdf_visible_text(data: bytes) -> PdfText:
    """Extract only visible text from raw PDF bytes and report finding counts/flags."""
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("PDF payload must be bytes")
    raw = bytes(data)
    if len(raw) > MAX_BYTES:
        raise PdfRejected("pdf_too_large")
    try:
        doc = pymupdf.open(stream=raw, filetype="pdf")
    except Exception as exc:  # corrupt / not a PDF
        raise PdfRejected(f"unreadable_pdf:{type(exc).__name__}") from exc
    try:
        if doc.needs_pass or doc.is_encrypted:
            raise PdfRejected("encrypted_pdf")
        page_count = doc.page_count
    finally:
        doc.close()
    if page_count > MAX_PDF_PAGES:
        raise PdfTooManyPages(page_count, MAX_PDF_PAGES)

    page = filter_pdf(raw, max_pages=MAX_PDF_PAGES)
    if any(f.reason == "page_limit_exceeded" for f in page.findings):
        raise PdfTooManyPages(page_count, MAX_PDF_PAGES)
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
