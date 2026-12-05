# Ported from the team prototype pdf_visibility_filter.py (15 Nov 2026).
"""
pdf_visibility_filter.py -- PDF counterpart of hidden_text_filter.py

Returns the same FilteredPage type as hidden_text_filter.py, so the
downstream visibility interface is shared.

  VISIBLE     text a human reading the rendered page would see
  HIDDEN      confidently not visible: invisible render mode (Tr 3), transparent,
              tiny font, off the page, fully covered by a later opaque rectangle
              or a later image (via page.get_bboxlog() paint order),
              foreground ~ background colour, document metadata
  UNRESOLVED  can't be decided statically: text over images or earlier non-rectangular
              shapes (unknown_background), text covered or partly covered by a shape
              or later image, annotations, form-field values, embedded files,
              image-only pages (no text layer)

PDF paint order is deterministic, so "covered by a later opaque rectangle or image" is a
confident HIDDEN, unlike the HTML sibling-overlay heuristic.

Not covered (reported in the docstring, not silently ignored):
  * OCR of rendered pages, large images inside text pages, and image-only scans is
    handled separately by `ocr.py` (this module flags image-only pages as `image_only_page`
    and classifies each span's font as `trusted`, `mismatch`, or `unverifiable`)
  * clipping paths (pages with non-full-page clip paths are marked `unverifiable` for
    line-crop OCR), soft masks, blend modes, patterns/gradients as backgrounds
  * multi-column reading order is approximate (lines are rebuilt by position)
  * OCR-layer text (invisible render mode over a scan) is treated as hidden
    unless trust_ocr_layer=True
Optional-content layers that are OFF by default are never extracted by MuPDF;
their existence is reported as `hidden_layers_present`.

Requires: pip install pymupdf
"""
from __future__ import annotations

import hashlib
import unicodedata
from dataclasses import dataclass
from typing import Optional, Union

try:
    import pymupdf
except ImportError:                      # older installs
    import fitz as pymupdf               # type: ignore

# Only names that already exist in hidden_text_filter.py.
from .hidden_text_filter import (
    MIN_CONTRAST, FilteredPage, HiddenFinding, PageLine,
    _HOMOGLYPH_RE, _blend, _contrast, _decode_tag_smuggling, _normalise_ws,
    _strip_invisible,
)

SQUASH_MIN_PT = 2.0      # rendered glyph height below this is hidden (squashed text matrix)
SQUASH_MAX_RATIO = 4.0   # horizontal vs vertical scale ratio above this is unresolved
TINY_PT = 4.5            # effective font size at or below this is unreadable (~12 px at 200 dpi)
FULL_COVER = 0.90        # later opaque fill or image covering >= 90 % of the text box -> hidden
PARTIAL_COVER = 0.30     # 30-90 % -> unresolved
THICK_STROKE_PT = 3.0    # later stroke width >= 3 pt overlapping a char -> unresolved
SCAN_MAX_VISIBLE_CHARS = 20
SCAN_MIN_IMAGE_COVERAGE = 0.50
LARGE_IMAGE_MIN_COVERAGE = 0.10  # images covering >= 10 % of a text page are OCR'd at upload
MAX_PAGES = 30
MAX_BYTES = 50 * 1024 * 1024
_SEVERITY_FOR = {"hidden": "suspicious", "unresolved": "unresolved", "info": "info"}

# Standard PDF Base-14 font names mapped to PyMuPDF built-in font codes.
_BASE14_MAP: dict[str, str] = {
    "Helvetica": "helv",
    "Helvetica-Bold": "hebo",
    "Helvetica-Oblique": "heit",
    "Helvetica-BoldOblique": "hebi",
    "Times-Roman": "tiro",
    "Times-Bold": "tibo",
    "Times-Italic": "tiit",
    "Times-BoldItalic": "tibi",
    "Courier": "cour",
    "Courier-Bold": "cobo",
    "Courier-Oblique": "coit",
    "Courier-BoldOblique": "cobi",
    "Symbol": "symb",
    "ZapfDingbats": "zadb",
}
_BASE14_FONTS: dict[str, object] = {}


def _base14_font(name: str):
    code = _BASE14_MAP.get(name)
    if code is None:
        return None
    fobj = _BASE14_FONTS.get(name)
    if fobj is None:
        fobj = pymupdf.Font(code)
        _BASE14_FONTS[name] = fobj
    return fobj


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


def _union_coverage(rects, page_rect, grid: int = 64) -> float:
    """Fraction of the page covered by the union of rects (overlaps counted once), on a grid x grid raster."""
    x0, y0, x1, y1 = page_rect
    w, h = (x1 - x0) or 1e-9, (y1 - y0) or 1e-9
    cells: set[tuple[int, int]] = set()
    for r in rects:
        rx0, ry0, rx1, ry1 = max(r[0], x0), max(r[1], y0), min(r[2], x1), min(r[3], y1)
        if rx1 <= rx0 or ry1 <= ry0:
            continue
        cx0, cx1 = int((rx0 - x0) / w * grid), min(grid, int(-(-(rx1 - x0) / w * grid // 1)))
        cy0, cy1 = int((ry0 - y0) / h * grid), min(grid, int(-(-(ry1 - y0) / h * grid // 1)))
        for cx in range(cx0, cx1):
            for cy in range(cy0, cy1):
                cells.add((cx, cy))
    return len(cells) / float(grid * grid)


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
class _Stroke:
    seqno: int
    rect: tuple
    color: tuple
    alpha: float
    width: float


@dataclass
class _Image:
    seqno: int           # paint-order index from page.get_bboxlog() (-1 if unknown/earlier)
    rect: tuple


@dataclass
class _Span:
    seqno: int
    bbox: tuple
    color: tuple
    alpha: float
    size: float
    kind: int            # PyMuPDF texttrace type: 0 fill, 1 stroke, 2 clip, 3 invisible
    chars: list          # [(char, x0, y0, x1, y1)]
    font_class: str = "unverifiable"  # "trusted" | "mismatch" | "unverifiable"
    font: str = ""
    glyph_h: Optional[float] = None   # rendered glyph height in pt (text matrix x CTM); None = unknown

    @property
    def text(self) -> str:
        return "".join(c[0] for c in self.chars)


# --------------------------------------------------------------------------- #
# per-page analysis
# --------------------------------------------------------------------------- #
def _classify_span_font(
    sp: dict,
    font_meta: dict[str, set[tuple[bool, str]]],
    has_small_clips: bool,
) -> str:
    """Classify a texttrace span's font as 'trusted', 'mismatch', or 'unverifiable' (FIX66).

    - 'trusted': NOT embedded standard Base-14 font, every glyph matches its built-in cmap,
      and no non-full-page clipping path can hide glyphs on this page.
    - 'mismatch': standard font where any char's glyph_id disagrees with the font's cmap.
    - 'unverifiable': embedded font (PDF supplies glyph outlines), Type3, missing/unusable
      cmap, or clipped page -> must be checked by line-crop OCR.
    """
    fname = str(sp.get("font") or "")
    if not fname or fname.startswith("Type3"):
        return "unverifiable"
    meta = font_meta.get(fname)
    if not meta:
        return "unverifiable"
    if any(embedded or ftype == "Type3" for embedded, ftype in meta):
        return "unverifiable"
    fobj = _base14_font(fname)
    if fobj is None:
        return "unverifiable"
    result = "trusted"
    for c in sp.get("chars") or ():
        cp = c[0]
        gid = c[1]
        if not isinstance(cp, int) or cp <= 0 or cp > 0x10FFFF:
            return "mismatch"
        expected = fobj.has_glyph(cp)
        if expected == 0:
            result = "unverifiable"
        elif expected != gid:
            return "mismatch"
    if result == "trusted" and has_small_clips:
        return "unverifiable"
    return result


def _page_spans(page) -> list[_Span]:
    font_meta: dict[str, set[tuple[bool, str]]] = {}
    try:
        for _xref, ext, ftype, basefont, _name, _enc, _ref in page.get_fonts(full=True):
            font_meta.setdefault(str(basefont or ""), set()).add((ext != "n/a", str(ftype or "")))
    except Exception:
        font_meta = {}

    has_small_clips = False
    try:
        pr = page.rect
        for d in page.get_drawings(extended=True):
            if d.get("type") == "clip":
                sc = d.get("scissor")
                if sc is not None and (sc.width < pr.width - 1.0 or sc.height < pr.height - 1.0):
                    has_small_clips = True
                    break
    except Exception:
        has_small_clips = False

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
        fclass = _classify_span_font(sp, font_meta, has_small_clips)
        glyph_h = None
        dx, dy = (sp.get("dir") or (1.0, 0.0))[:2]
        if abs(dy) < 1e-3:                            # horizontal run: char box height
            glyph_h = max(c[4] - c[2] for c in chars)
        elif abs(dx) < 1e-3:                          # vertical run: char box width
            glyph_h = max(c[3] - c[1] for c in chars)
        out.append(_Span(
            seqno=int(sp.get("seqno", 0)), bbox=tuple(sp["bbox"]),
            color=_rgb255(sp.get("color")), alpha=float(sp.get("opacity", 1.0)),
            size=float(sp.get("size", 0.0)), kind=int(sp.get("type", 0)),
            chars=chars, font_class=fclass, glyph_h=glyph_h,
            font=str(sp.get("font") or "")))
    return out


def _page_images_ordered(page) -> list[_Image]:
    """Return images painted on the page with their bboxlog paint-order index (FIX66)."""
    imgs: list[_Image] = []
    try:
        for idx, (op, rect) in enumerate(page.get_bboxlog()):
            if op == "fill-image":
                imgs.append(_Image(seqno=idx, rect=tuple(rect)))
    except Exception:
        imgs = []
    if not imgs:
        try:
            for info in page.get_image_info():
                imgs.append(_Image(seqno=-1, rect=tuple(info["bbox"])))
        except Exception:
            imgs = []
    return imgs


def _page_fills(page) -> list[_Fill]:
    fills = []
    for d in page.get_drawings():
        if d.get("fill") is None:
            continue
        r = d["rect"]
        raw_op = d.get("fill_opacity")
        alpha = 1.0 if raw_op is None else float(raw_op)
        fills.append(_Fill(
            seqno=int(d.get("seqno", 0)), rect=(r.x0, r.y0, r.x1, r.y1),
            color=_rgb255(d["fill"]), alpha=alpha,
            is_rect=_is_axis_aligned_rect(d)))
    return fills


def _stroke_rects(d: dict, half: float) -> list[tuple[float, float, float, float]]:
    """Return stroke coverage rects inflated by `half` (handling hollow rects and line grids)."""
    items = d.get("items") or []
    rects: list[tuple[float, float, float, float]] = []
    if items and all(it and it[0] in ("l", "re") for it in items):
        seen: set[tuple[float, float, float, float]] = set()
        line_items: list[tuple] = []

        def _add(rect: tuple[float, float, float, float]) -> None:
            key = tuple(round(v, 3) for v in rect)
            if key not in seen:
                seen.add(key)
                rects.append(rect)

        for it in items:
            op = it[0]
            if op == "l":
                p1, p2 = it[1], it[2]
                line_items.append((p1, p2))
                _add((
                    min(p1.x, p2.x) - half,
                    min(p1.y, p2.y) - half,
                    max(p1.x, p2.x) + half,
                    max(p1.y, p2.y) + half,
                ))
            elif op == "re":
                r = it[1]
                # A stroked rectangle paints only its 4 border edges, not its interior.
                _add((r.x0 - half, r.y0 - half, r.x1 + half, r.y0 + half))
                _add((r.x0 - half, r.y1 - half, r.x1 + half, r.y1 + half))
                _add((r.x0 - half, r.y0 - half, r.x0 + half, r.y1 + half))
                _add((r.x1 - half, r.y0 - half, r.x1 + half, r.y1 + half))
        if d.get("closePath") and len(line_items) >= 2:
            p_start = line_items[0][0]
            p_end = line_items[-1][1]
            if abs(p_start.x - p_end.x) > 1e-3 or abs(p_start.y - p_end.y) > 1e-3:
                _add((
                    min(p_start.x, p_end.x) - half,
                    min(p_start.y, p_end.y) - half,
                    max(p_start.x, p_end.x) + half,
                    max(p_start.y, p_end.y) + half,
                ))
        return rects
    r = d.get("rect")
    if r is None:
        return []
    return [(r.x0 - half, r.y0 - half, r.x1 + half, r.y1 + half)]


def _page_strokes(page) -> list[_Stroke]:
    """Collect stroked drawings (fill may be None) with rects inflated by max(width/2, 0.5)."""
    strokes: list[_Stroke] = []
    for d in page.get_drawings():
        if d.get("color") is None:
            continue
        raw_op = d.get("stroke_opacity")
        alpha = 1.0 if raw_op is None else float(raw_op)
        if alpha < 0.05:
            continue
        width = float(d.get("width") or 0.0)
        half = max(width / 2.0, 0.5)
        seqno = int(d.get("seqno", 0))
        color = _rgb255(d["color"])
        for sr in _stroke_rects(d, half):
            strokes.append(_Stroke(
                seqno=seqno,
                rect=sr,
                color=color,
                alpha=alpha,
                width=width,
            ))
    return strokes


def _classify_span(sp: _Span, trust_ocr_layer: bool) -> Optional[tuple[str, str]]:
    """Span-wide reasons (apply to every character).  None = decide per character."""
    if sp.kind == 3 and not trust_ocr_layer:
        return "hidden", "invisible_render_mode"
    if sp.alpha < 0.05:
        return "hidden", "transparent_text"
    if sp.size <= TINY_PT:
        return "hidden", "tiny_font"
    if sp.glyph_h is not None and sp.size > 0:
        if sp.glyph_h < SQUASH_MIN_PT:
            return "hidden", "squashed_text"
        ratio = sp.glyph_h / sp.size
        if ratio > SQUASH_MAX_RATIO or ratio < 1.0 / SQUASH_MAX_RATIO:
            return "unresolved", "non_uniform_text_scale"
    return None


def _classify_char(box: tuple, sp: _Span, page_rect, fills: list[_Fill],
                   images: list[_Image], strokes: list[_Stroke] = ()) -> tuple[str, Optional[str]]:
    """Per-character decision (fills / images / strokes are pre-filtered to those touching the span)."""
    cx, cy = _center(box)
    if not _contains(page_rect, (cx, cy)):
        return "hidden", "offpage_text"

    area = _area(box) or 1e-9
    partial = False
    partial_image = False
    non_rect_cover = False
    thick_stroke_cover = False
    top_veils: list[tuple[_Fill, float]] = []
    for im in images:
        if im.seqno > sp.seqno:                             # image painted AFTER the text (FIX66)
            r = _inter(box, im.rect) / area
            if r >= FULL_COVER:
                return "hidden", "covered_by_image"
            if r >= PARTIAL_COVER:
                partial_image = True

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

    for st in strokes:
        if st.seqno > sp.seqno and st.width >= THICK_STROKE_PT and st.alpha >= 0.05:
            r = _inter(box, st.rect) / area
            if _contains(st.rect, (cx, cy)) or r >= PARTIAL_COVER:
                thick_stroke_cover = True
                break

    bg = (255, 255, 255, 1.0)                         # painted BEFORE the text
    bg_unknown = any(_contains(im.rect, (cx, cy)) for im in images if im.seqno < sp.seqno)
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
    if thick_stroke_cover:
        return "unresolved", "covered_by_stroke"
    if partial_image:
        return "unresolved", "partially_covered_by_image"
    if partial:
        return "unresolved", "partially_covered_by_shape"
    return "visible", None


def _combine_font_class(classes: set[str]) -> str:
    if "mismatch" in classes:
        return "mismatch"
    if "unverifiable" in classes or not classes:
        return "unverifiable"
    return "trusted"


_HEX_CHARS = frozenset("0123456789abcdefABCDEF")
_ADDR_HEX_LEN = 40
_MAX_WRAP_PIECES = 4


def _line_raw_text(cs: list) -> str:
    """Text of one rebuilt line: chars in x order, a space where the gap is over a quarter of the font size."""
    parts: list[str] = []
    prev_x1 = None
    for _, x0, _y0, x1, _y1, size, ch, *_rest in sorted(cs, key=lambda c: c[1]):
        if prev_x1 is not None and x0 - prev_x1 > 0.25 * size and ch != " " and (not parts or parts[-1] != " "):
            parts.append(" ")
        parts.append(ch)
        prev_x1 = x1
    return "".join(parts)


def _clean_line(raw_line: str) -> str:
    cleaned = unicodedata.normalize("NFKC", raw_line)
    cleaned, _ = _strip_invisible(cleaned)
    return _normalise_ws(cleaned)


def _line_tokens(cs_sorted: list) -> list[list]:
    """Split x-sorted chars into words at spaces and at gaps over a quarter of the font size."""
    toks: list[list] = []
    cur: list = []
    prev_x1 = None
    for c in cs_sorted:
        if c[6].isspace():
            if cur:
                toks.append(cur)
                cur = []
            prev_x1 = c[3]
            continue
        if cur and prev_x1 is not None and c[1] - prev_x1 > 0.25 * c[5]:
            toks.append(cur)
            cur = []
        cur.append(c)
        prev_x1 = c[3]
    if cur:
        toks.append(cur)
    return toks


def _join_one_wrapped_address(lines: list[list], i: int) -> bool:
    """Join the first `0x` address on line `i` that a narrow table cell wrapped onto the lines below.

    A token `0x` + 1..39 hex digits is joined with the hex-only pieces directly below it in the
    same column (each piece starting at the token's left edge, at most 2 font sizes below the
    line before it, at most 4 pieces) only when the result is exactly 40 hex digits. The pieces'
    chars move into line `i` right after the token (zero-width, so no space is added), and the
    original line texts are kept in the line's `parts` so `doc_search` can check each one
    against the rendered page. Returns True if a join was made.
    """
    cy_i, cs_i, parts_i = lines[i]
    for tok in _line_tokens(sorted(cs_i, key=lambda c: c[1])):
        s = "".join(c[6] for c in tok)
        hex_part = s[2:]
        if not (s[:2] in ("0x", "0X") and hex_part and len(hex_part) < _ADDR_HEX_LEN
                and all(ch in _HEX_CHARS for ch in hex_part)):
            continue
        size = max(c[5] for c in tok)
        tol = 0.5 * max(size, 1.0)
        col_x0 = tok[0][1]
        col_x1 = max(c[3] for c in tok)
        need = _ADDR_HEX_LEN - len(hex_part)
        pieces: list[tuple[int, list]] = []
        prev_cy = cy_i
        j = i + 1
        while need > 0 and j < len(lines) and len(pieces) < _MAX_WRAP_PIECES:
            cy_j, cs_j, _parts_j = lines[j]
            if cy_j - prev_cy > 2.0 * max(size, 1.0):
                break
            in_col = sorted(
                (c for c in cs_j if not c[6].isspace() and c[1] >= col_x0 - tol and c[3] <= col_x1 + tol),
                key=lambda c: c[1],
            )
            if not in_col or abs(in_col[0][1] - col_x0) > tol:
                break
            piece = "".join(c[6] for c in in_col)
            if not all(ch in _HEX_CHARS for ch in piece):
                break
            if any(b[1] - a[3] > 0.25 * size for a, b in zip(in_col, in_col[1:])):
                break
            if {c[8] for c in in_col} != {tok[0][8]} or {c[8] for c in tok} != {tok[0][8]}:
                break                                   # different font, size or colour
            pieces.append((j, in_col))
            need -= len(piece)
            prev_cy = cy_j
            j += 1
        if need != 0 or not pieces:
            continue
        # A wrapped cell fills its first line: the first part must reach the right edge of the
        # full-width pieces below it (the last piece may be short), not end clearly short of them.
        full_pieces = pieces[:-1]
        if full_pieces and col_x1 < max(c[3] for _j, ic in full_pieces for c in ic) - 0.35 * max(size, 1.0):
            continue
        new_parts = list(parts_i) or [_clean_line(_line_raw_text(cs_i))]
        end_x = tok[-1][3]
        put_x = end_x - 1e-3                          # sorts before a space glyph that follows the token
        for j, in_col in pieces:
            new_parts.append("".join(c[6] for c in in_col))
            for c in in_col:
                cs_i.append((cy_i, put_x, c[2], end_x, c[4], c[5], c[6], c[7], c[8]))
            moved = {id(c) for c in in_col}
            lines[j][1] = [c for c in lines[j][1] if id(c) not in moved]
        lines[i][2] = tuple(new_parts)
        # Drop continuation lines that are now empty (highest index first).
        for j, _ in sorted(pieces, key=lambda p: p[0], reverse=True):
            if not any(not c[6].isspace() for c in lines[j][1]):
                del lines[j]
        return True
    return False


def _join_wrapped_addresses(lines: list[list]) -> None:
    """Rejoin `0x` addresses that a table cell wrapped over several lines (2 Dec hand test)."""
    i = 0
    while i < len(lines):
        if not _join_one_wrapped_address(lines, i):
            i += 1


def _assemble_page_lines(spans: list[_Span]) -> tuple[str, list[PageLine]]:
    """Rebuild reading-order text and per-line bbox/font-class metadata from visible chars."""
    chars = []                                        # (cy, x0, y0, x1, y1, size, ch, font_class, style)
    for sp in spans:
        for ch, x0, y0, x1, y1 in sp.chars:
            style = (sp.font, round(sp.size, 1), tuple(sp.color), round(sp.alpha, 2))
            chars.append(((y0 + y1) / 2, x0, y0, x1, y1, sp.size or (y1 - y0), ch, sp.font_class, style))
    chars.sort(key=lambda c: c[0])
    lines: list[list] = []                            # [cy, chars, original line texts if joined]
    for c in chars:
        if lines and abs(c[0] - lines[-1][0]) <= 0.5 * max(c[5], 1.0):
            lines[-1][1].append(c)
        else:
            lines.append([c[0], [c], ()])
    _join_wrapped_addresses(lines)
    out: list[str] = []
    line_infos: list[PageLine] = []
    prev_cy, prev_size = None, 0.0
    for cy, cs, joined_parts in lines:
        cs.sort(key=lambda c: c[1])
        fclasses = {c[7] for c in cs}
        if prev_cy is not None and cy - prev_cy > 1.8 * max(prev_size, 1.0):
            out.append("")                            # paragraph gap
        raw_line = _line_raw_text(cs)
        out.append(raw_line)
        cleaned_line = _clean_line(raw_line)
        if cleaned_line:
            bbox = (
                min(c[1] for c in cs),
                min(c[2] for c in cs),
                max(c[3] for c in cs),
                max(c[4] for c in cs),
            )
            line_infos.append(PageLine(
                text=cleaned_line,
                bbox=bbox,
                font_class=_combine_font_class(fclasses),
                parts=tuple(joined_parts),
            ))
        prev_cy, prev_size = cy, max(c[5] for c in cs)
    return "\n".join(out), line_infos


def _assemble_page(spans: list[_Span]) -> str:
    return _assemble_page_lines(spans)[0]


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
    page_line_info: list[tuple[PageLine, ...]] = []
    large_images: list[tuple[tuple[float, float, float, float], ...]] = []
    scan_pages: list[int] = []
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
            strokes = _page_strokes(page)
            page_rect = (page.rect.x0, page.rect.y0, page.rect.x1, page.rect.y1)
            page_area = _area(page_rect) or 1e-9
            images = _page_images_ordered(page)
            # Combined area of all images: scanners often store a page as several bands or tiles,
            # none of which covers half the page on its own.
            has_scan_image = _union_coverage([im.rect for im in images], page_rect) >= SCAN_MIN_IMAGE_COVERAGE

            visible: list[_Span] = []
            deferred_tr3: list[str] = []
            for sp in spans:
                span_wide = _classify_span(sp, trust_ocr_layer)
                if span_wide:
                    if span_wide[1] == "invisible_render_mode" and has_scan_image:
                        deferred_tr3.append(sp.text)
                    else:
                        record(sp.text, span_wide[1], where, span_wide[0])
                    continue
                local_fills = [f for f in fills if _inter(sp.bbox, f.rect) > 0]
                local_strokes = [st for st in strokes if _inter(sp.bbox, st.rect) > 0]
                local_images = [im for im in images if _inter(sp.bbox, im.rect) > 0]
                span_font_class = "unverifiable" if (local_strokes and sp.font_class == "trusted") else sp.font_class
                keep: list = []
                run: list[str] = []
                run_key: Optional[tuple[str, str]] = None
                for ch in sp.chars:
                    key = _classify_char(tuple(ch[1:5]), sp, page_rect, local_fills, local_images, local_strokes)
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
                    visible.append(_Span(
                        sp.seqno, sp.bbox, sp.color, sp.alpha, sp.size, sp.kind, keep,
                        font_class=span_font_class, glyph_h=sp.glyph_h, font=sp.font,
                    ))
            assembled, line_infos = _assemble_page_lines(visible)
            page_texts.append(assembled)
            page_line_info.append(tuple(line_infos))

            is_scan_page = (has_scan_image and len(assembled.strip()) < SCAN_MAX_VISIBLE_CHARS) or (
                bool(images) and not assembled.strip()  # no visible text at all: only OCR can read it
            )
            if is_scan_page:
                scan_pages.append(pno)
                large_images.append(())
            else:
                for tr3_txt in deferred_tr3:
                    record(tr3_txt, "invisible_render_mode", where, "hidden")
                # Images covering >= 10% of a text page are OCR'd at upload (FIX66).
                big_rects: list[tuple[float, float, float, float]] = []
                seen_rects: set[tuple[int, int, int, int]] = set()
                for im in images:
                    if _inter(im.rect, page_rect) / page_area >= LARGE_IMAGE_MIN_COVERAGE:
                        clipped = (
                            max(page_rect[0], im.rect[0]),
                            max(page_rect[1], im.rect[1]),
                            min(page_rect[2], im.rect[2]),
                            min(page_rect[3], im.rect[3]),
                        )
                        key_r = tuple(round(v) for v in clipped)
                        if key_r not in seen_rects and _area(clipped) > 0:
                            seen_rects.add(key_r)
                            big_rects.append(clipped)
                large_images.append(tuple(big_rects))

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
    cleaned_pages: list[str] = []
    for pt in page_texts:
        p_raw = unicodedata.normalize("NFKC", pt)
        p_raw, _ = _strip_invisible(p_raw)
        cleaned_pages.append(_normalise_ws(p_raw))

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
        external_stylesheets=False, unresolved_css=False,
        page_texts=tuple(cleaned_pages), scan_pages=tuple(scan_pages),
        page_line_info=tuple(page_line_info), large_images=tuple(large_images))
