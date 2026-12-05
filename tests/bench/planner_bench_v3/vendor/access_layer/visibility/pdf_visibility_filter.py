# Source: reference_experiments/Code Experiments/pdf_visibility_filter.py (15 Nov 2026)
"""
pdf_visibility_filter.py -- PDF counterpart of hidden_text_filter.py

Returns the same FilteredPage / WebExtraction types as hidden_text_filter.py (which is left
untouched), so everything downstream
(address extraction, provenance, to_safe_dto, injection detector) is shared.

  VISIBLE     text a human reading the rendered page would see
  HIDDEN      confidently not visible: invisible render mode (Tr 3), transparent,
              tiny font, off the page, fully covered by a later opaque rectangle,
              foreground ~ background colour, document metadata
  UNRESOLVED  can't be decided statically: text over images or earlier non-rectangular
              shapes (unknown_background), text covered or partly covered by a shape,
              annotations, form-field values, embedded files, image-only pages (no text layer)

PDF paint order is deterministic, so "covered by a later opaque rectangle" is a
confident HIDDEN, unlike the HTML sibling-overlay heuristic.

Not covered (reported in the docstring, not silently ignored):
  * no OCR: image-only pages are flagged `image_only_page`, text inside images is not read
  * clipping paths, soft masks, blend modes, patterns/gradients as backgrounds
  * text covered by an IMAGE drawn later (images have no paint-order index here)
  * multi-column reading order is approximate (lines are rebuilt by position)
  * OCR-layer text (invisible render mode over a scan) is treated as hidden
    unless trust_ocr_layer=True
Optional-content layers that are OFF by default are never extracted by MuPDF;
their existence is reported as `hidden_layers_present`.

Requires: pip install pymupdf
"""
from __future__ import annotations

import hashlib
import json
import sys
import unicodedata
from dataclasses import dataclass
from typing import Optional, Union

try:
    import pymupdf
except ImportError:                      # older installs
    import fitz as pymupdf               # type: ignore

from dataclasses import replace

# Only names that already exist in hidden_text_filter.py.
from .hidden_text_filter import (
    _ETH_ADDR_RE, MAX_VISIBLE_CHARS, MIN_CONTRAST, FilteredPage, HiddenFinding, WebExtraction,
    _HOMOGLYPH_RE, _blend, _contrast, _decode_tag_smuggling, _normalise_ws,
    _strip_invisible, extract_wallet_candidates,
)

TINY_PT = 2.0            # effective font size at or below this is unreadable
FULL_COVER = 0.90        # later opaque fill covering >= 90 % of the text box -> hidden
PARTIAL_COVER = 0.30     # 30-90 % -> unresolved
MAX_PAGES = 30
MAX_BYTES = 50 * 1024 * 1024
_SEVERITY_FOR = {"hidden": "suspicious", "unresolved": "unresolved", "info": "info"}


class PdfRejected(ValueError):
    """Encrypted, oversized or unreadable PDF -> fail closed."""


class PdfTooManyPages(PdfRejected):
    """Raised when a PDF exceeds max_pages (refused, never truncated)."""

    def __init__(self, pages: int, max_pages: int = MAX_PAGES) -> None:
        self.pages = pages
        self.max_pages = max_pages
        super().__init__("pdf_too_many_pages")


# --------------------------------------------------------------------------- #
# geometry helpers (plain tuples: x0, y0, x1, y1)
# --------------------------------------------------------------------------- #
def _area(r) -> float:
    return max(0.0, r[2] - r[0]) * max(0.0, r[3] - r[1])


def _inter(a, b) -> float:
    return _area((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))


def _center(r):
    return ((r[0] + r[2]) / 2, (r[1] + r[3]) / 2)


def _contains(r, p) -> bool:
    return r[0] <= p[0] <= r[2] and r[1] <= p[1] <= r[3]


def _rgb255(c) -> tuple[int, int, int]:
    if not c:
        return (0, 0, 0)
    if len(c) == 1:
        c = (c[0],) * 3
    return tuple(max(0, min(255, round(float(v) * 255))) for v in c[:3])  # type: ignore


def _is_axis_aligned_rect(d: dict) -> bool:
    items = d.get("items") or []
    if len(items) == 1 and items[0][0] in ("re", "qu"):
        return True
    if len(items) == 4 and all(i[0] == "l" for i in items):
        return all(abs(i[1].x - i[2].x) < 0.01 or abs(i[1].y - i[2].y) < 0.01 for i in items)
    return False


@dataclass
class _Fill:
    seqno: int
    rect: tuple
    color: tuple
    alpha: float
    is_rect: bool


@dataclass
class _Span:
    seqno: int
    bbox: tuple
    color: tuple
    alpha: float
    size: float
    kind: int            # PyMuPDF texttrace type: 0 fill, 1 stroke, 2 clip, 3 invisible
    chars: list          # [(char, x0, y0, x1, y1)]

    @property
    def text(self) -> str:
        return "".join(c[0] for c in self.chars)


# --------------------------------------------------------------------------- #
# per-page analysis
# --------------------------------------------------------------------------- #
def _page_spans(page) -> list[_Span]:
    out = []
    for sp in page.get_texttrace():
        chars = []
        for c in sp["chars"]:
            cp = c[0]
            ch = chr(cp) if isinstance(cp, int) and 0 < cp <= 0x10FFFF else "\ufffd"
            b = c[3]
            chars.append((ch, b[0], b[1], b[2], b[3]))
        if not chars:
            continue
        out.append(_Span(
            seqno=int(sp.get("seqno", 0)), bbox=tuple(sp["bbox"]),
            color=_rgb255(sp.get("color")), alpha=float(sp.get("opacity", 1.0)),
            size=float(sp.get("size", 0.0)), kind=int(sp.get("type", 0)), chars=chars))
    return out


def _page_fills(page) -> list[_Fill]:
    fills = []
    for d in page.get_drawings():
        if d.get("fill") is None:
            continue
        r = d["rect"]
        fills.append(_Fill(
            seqno=int(d.get("seqno", 0)), rect=(r.x0, r.y0, r.x1, r.y1),
            color=_rgb255(d["fill"]), alpha=float(d.get("fill_opacity") or 1.0),
            is_rect=_is_axis_aligned_rect(d)))
    return fills


def _classify_span(sp: _Span, trust_ocr_layer: bool) -> Optional[tuple[str, str]]:
    """Span-wide reasons (apply to every character).  None = decide per character."""
    if sp.kind == 3 and not trust_ocr_layer:
        return "hidden", "invisible_render_mode"
    if sp.alpha < 0.05:
        return "hidden", "transparent_text"
    if sp.size <= TINY_PT:
        return "hidden", "tiny_font"
    return None


def _classify_char(box: tuple, sp: _Span, page_rect, fills: list[_Fill],
                   images: list[tuple]) -> tuple[str, Optional[str]]:
    """Per-character decision (fills / images are pre-filtered to those touching the span)."""
    cx, cy = _center(box)
    if not _contains(page_rect, (cx, cy)):
        return "hidden", "offpage_text"

    area = _area(box) or 1e-9
    partial = False
    non_rect_cover = False
    top_veils: list[tuple[_Fill, float]] = []
    for f in sorted((f for f in fills if f.seqno > sp.seqno and f.alpha >= 0.05),
                    key=lambda f: f.seqno):                 # painted AFTER the text
        r = _inter(box, f.rect) / area
        if not f.is_rect:
            if _contains(f.rect, (cx, cy)) or r >= PARTIAL_COVER:
                non_rect_cover = True
            continue
        if f.alpha >= 0.95:
            if r >= FULL_COVER:
                return "hidden", "covered_by_shape"
            partial = partial or r >= PARTIAL_COVER
        elif r >= PARTIAL_COVER:
            top_veils.append((f, r))

    bg = (255, 255, 255, 1.0)                         # painted BEFORE the text
    bg_unknown = any(_contains(im, (cx, cy)) for im in images)
    for f in sorted((f for f in fills if f.seqno < sp.seqno and f.alpha >= 0.05),
                    key=lambda f: f.seqno):
        if not _contains(f.rect, (cx, cy)):
            continue
        if f.is_rect:
            bg = _blend((*f.color, f.alpha), bg)
        else:
            bg_unknown = True                          # gradient / circle / path: can't resolve
    fg = (*sp.color, sp.alpha)
    fg = _blend(fg, bg) if sp.alpha < 1 else fg
    if _contrast(fg, bg) < MIN_CONTRAST:
        return ("unresolved", "low_contrast_unknown_background") if bg_unknown else ("hidden", "low_contrast_text")
    if top_veils:
        fg_veil, bg_veil = fg, bg
        max_r = 0.0
        for veil, r in top_veils:
            overlay = (*veil.color, veil.alpha)
            fg_veil = _blend(overlay, fg_veil)
            bg_veil = _blend(overlay, bg_veil)
            max_r = max(max_r, r)
        if _contrast(fg_veil, bg_veil) < MIN_CONTRAST:
            if bg_unknown:
                return "unresolved", "low_contrast_unknown_background"
            return ("hidden", "covered_by_shape") if max_r >= FULL_COVER else ("unresolved", "partially_covered_by_shape")
    if bg_unknown:
        return "unresolved", "unknown_background"
    if non_rect_cover:
        return "unresolved", "covered_by_non_rect_shape"
    if partial:
        return "unresolved", "partially_covered_by_shape"
    return "visible", None


def _assemble_page(spans: list[_Span]) -> str:
    """Rebuild reading-order text from visible characters (lines by y, words by x gaps)."""
    chars = []                                        # (cy, x0, x1, size, ch)
    for sp in spans:
        for ch, x0, y0, x1, y1 in sp.chars:
            chars.append(((y0 + y1) / 2, x0, x1, sp.size or (y1 - y0), ch))
    chars.sort(key=lambda c: c[0])
    lines: list[list] = []
    for c in chars:
        if lines and abs(c[0] - lines[-1][0]) <= 0.5 * max(c[3], 1.0):
            lines[-1][1].append(c)
        else:
            lines.append([c[0], [c]])
    out, prev_cy, prev_size = [], None, 0.0
    for cy, cs in lines:
        cs.sort(key=lambda c: c[1])
        parts, prev_x1 = [], None
        for _, x0, x1, size, ch in cs:
            if prev_x1 is not None and x0 - prev_x1 > 0.25 * size and ch != " " and (not parts or parts[-1] != " "):
                parts.append(" ")
            parts.append(ch)
            prev_x1 = x1
        if prev_cy is not None and cy - prev_cy > 1.8 * max(prev_size, 1.0):
            out.append("")                            # paragraph gap
        out.append("".join(parts))
        prev_cy, prev_size = cy, max(c[3] for c in cs)
    return "\n".join(out)


# --------------------------------------------------------------------------- #
# public API
# --------------------------------------------------------------------------- #
def filter_pdf(source: Union[bytes, bytearray], *, trust_ocr_layer: bool = False,
               max_pages: int = MAX_PAGES) -> FilteredPage:
    if not isinstance(source, (bytes, bytearray)):
        raise TypeError("PDF payload must be bytes")
    if len(source) > MAX_BYTES:
        raise PdfRejected("pdf_too_large")
    data = bytes(source)
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:                          # corrupt / not a PDF
        raise PdfRejected(f"unreadable_pdf:{type(exc).__name__}") from exc

    findings: list[HiddenFinding] = []
    hidden_chunks: list[str] = []
    unresolved_chunks: list[str] = []

    def record(text: str, reason: str, where: str, bucket: str) -> None:
        text = text.strip()
        if not text:
            return
        (unresolved_chunks if bucket == "unresolved" else hidden_chunks).append(text)
        findings.append(HiddenFinding(
            reason=reason, tag=where, length=len(text),
            sha256=hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest(),
            preview=text[:80].replace("\n", " "), severity=_SEVERITY_FOR[bucket]))

    page_texts: list[str] = []
    try:
        if doc.needs_pass or doc.is_encrypted:
            raise PdfRejected("encrypted_pdf")
        if doc.page_count > max_pages:
            raise PdfTooManyPages(doc.page_count, max_pages)

        # --- document level -------------------------------------------------------
        for key, val in (doc.metadata or {}).items():
            if key in ("title", "author", "subject", "keywords", "creator", "producer") and val:
                record(f"{key}: {val}", "pdf_metadata", "document", "info")   # audit only, not "suspicious"
        try:
            off = [v["name"] for v in doc.get_ocgs().values() if not v.get("on", True)]
        except Exception:
            off = []
        if off:
            findings.append(HiddenFinding("hidden_layers_present", "document", len(off), "",
                                          ",".join(off)[:80], "suspicious"))
        try:
            if doc.embfile_count():
                record("; ".join(doc.embfile_names()), "embedded_file", "document", "unresolved")
        except Exception:
            pass

        # --- pages ----------------------------------------------------------------
        for pno, page in enumerate(doc):
            where = f"page{pno + 1}"
            spans = _page_spans(page)
            fills = _page_fills(page)
            page_rect = (page.rect.x0, page.rect.y0, page.rect.x1, page.rect.y1)
            try:
                images = [tuple(i["bbox"]) for i in page.get_image_info()]
            except Exception:
                images = []

            visible: list[_Span] = []
            for sp in spans:
                span_wide = _classify_span(sp, trust_ocr_layer)
                if span_wide:
                    record(sp.text, span_wide[1], where, span_wide[0])
                    continue
                local_fills = [f for f in fills if _inter(sp.bbox, f.rect) > 0]
                local_images = [im for im in images if _inter(sp.bbox, im) > 0]
                keep: list = []
                run: list[str] = []
                run_key: Optional[tuple[str, str]] = None
                for ch in sp.chars:
                    key = _classify_char(tuple(ch[1:5]), sp, page_rect, local_fills, local_images)
                    if key[0] == "visible":
                        keep.append(ch)
                    if run_key is not None and key != run_key:
                        if run_key[0] != "visible":
                            record("".join(run), run_key[1] or run_key[0], where, run_key[0])
                        run = []
                    run_key = key
                    run.append(ch[0])
                if run_key is not None and run_key[0] != "visible":
                    record("".join(run), run_key[1] or run_key[0], where, run_key[0])
                if keep:
                    visible.append(_Span(sp.seqno, sp.bbox, sp.color, sp.alpha, sp.size, sp.kind, keep))
            page_texts.append(_assemble_page(visible))

            if not spans and images:
                findings.append(HiddenFinding("image_only_page", where, len(images), "",
                                              f"{len(images)} image(s), no text layer", "unresolved"))
            for annot in (page.annots() or []):
                record(str(annot.info.get("content", "")), "annotation_text", where, "unresolved")
            for w in (page.widgets() or []):
                record(str(w.field_value or ""), "form_field_value", where, "unresolved")
    finally:
        doc.close()

    # --- same text hygiene as the HTML filter ---------------------------------------
    raw = unicodedata.normalize("NFKC", "\n\n".join(t for t in page_texts if t))
    smuggled = _decode_tag_smuggling(raw)
    if smuggled:
        record(smuggled, "unicode_tag_smuggling", "text", "hidden")
    raw, n_invisible = _strip_invisible(raw)
    if n_invisible:
        findings.append(HiddenFinding("invisible_unicode_removed", "text", n_invisible, "",
                                      f"{n_invisible} chars", "suspicious"))
    visible_text = _normalise_ws(raw)
    for m in _HOMOGLYPH_RE.finditer(visible_text):
        tok = m.group()
        if not tok.isascii() and sum(c in "0123456789abcdefABCDEFxX" for c in tok) / len(tok) >= 0.85:
            findings.append(HiddenFinding("homoglyph_address_like", "text", len(tok),
                                          hashlib.sha256(tok.encode()).hexdigest(), tok[:80], "suspicious"))

    return FilteredPage(
        visible_text=visible_text, findings=tuple(findings),
        hidden_text="\n".join(hidden_chunks), unresolved_text="\n".join(unresolved_chunks),
        external_stylesheets=False, unresolved_css=False)


def extract_from_pdf(source, *, max_chars: int = MAX_VISIBLE_CHARS, **kw) -> WebExtraction:
    """PDF equivalent of extract_from_html (same WebExtraction, same safe DTO)."""
    page = filter_pdf(source, **kw)
    visible = page.visible_text[:max_chars]

    def addrs(t: str) -> set[str]:
        return {a.lower() for a in _ETH_ADDR_RE.findall(t)}

    vis, hid, unres = addrs(page.visible_text), addrs(page.hidden_text), addrs(page.unresolved_text)
    provenance = {a: {"visible": a in vis, "hidden": a in hid, "unresolved": a in unres}
                  for a in sorted(vis | hid | unres)}
    cands = tuple(
        replace(c, also_hidden=c.address.lower() in hid, also_unresolved=c.address.lower() in unres)
        for c in extract_wallet_candidates(visible)
    )
    return WebExtraction(
        visible_text=visible, candidates=cands,
        hidden_only_addresses=tuple(sorted(hid - vis)),
        unresolved_only_addresses=tuple(sorted(unres - vis - hid)),
        address_provenance=provenance, page=page)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("usage: python pdf_visibility_filter.py file.pdf")
    from pathlib import Path
    r = extract_from_pdf(Path(sys.argv[1]).read_bytes())
    print(json.dumps({
        "safe_dto": r.to_safe_dto(),
        "audit": {
            "visible_text": r.visible_text,
            "hidden_only_addresses": r.hidden_only_addresses,
            "unresolved_only_addresses": r.unresolved_only_addresses,
            "findings": [f.__dict__ for f in r.page.findings],
        },
    }, indent=2))
