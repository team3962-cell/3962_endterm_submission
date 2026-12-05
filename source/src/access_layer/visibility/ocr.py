"""OCR of what a page actually shows (FIX64 / FIX65): rendered PDF pages and image uploads.

Why: a PDF stores, for every character, a code that picks the glyph to DRAW and (in /ToUnicode) the
character text extractors REPORT. The author writes both, so they can disagree: the page draws
Alice's address while PyMuPDF's text layer says the attacker's (attack case MAL-018). Only reading
the rendered pixels shows what a person sees, so this module renders pages and reads them with OCR.

Roles (PyMuPDF keeps priority):
  * PyMuPDF's visible text stays the document text the reader works on (exact characters plus the
    hidden-text checks). OCR text is a second witness: payment values taken from a PDF must appear
    on their full text-layer line in what that same page shows (see `lines_with_value` and
    `lines_shown_in_ocr`).
  * OCR text is the document text only where there is no text layer: a scanned PDF page (<20 chars
    of visible text outside images with a >=50% page image) or a PNG/JPEG upload. Values read that
    way are "read from an image".
  * Text inside images that a person would not notice is dropped, like the PDF/HTML hidden-text
    filters: lines too small (absolute or relative to the page) or with too little local contrast.

Engine: RapidOCR (PP-OCR models on ONNX Runtime, models shipped inside the package). It runs on this
computer only; its model download code is disabled here, so OCR never makes a network request.
Without the package (or with ACCESS_LAYER_OCR=0) `available()` is False and callers fail closed:
unverifiable PDF lines are refused (`rendered_unavailable`) and image uploads are refused
(`image_needs_ocr`); standard Base-14 `trusted` PDF lines keep working without OCR.

Inputs / Outputs:
  available() -> (bool, reason)
  pdf_page_ocr(pdf_bytes, page_index) -> RenderedPage
  pdf_region_ocr(pdf_bytes, page_index, bbox, pad_ratio=0.0) -> RenderedPage
  pdf_line_ocr(pdf_bytes, page_index, bbox) -> RenderedPage
  pdf_rendered_text(pdf_bytes, max_pages=MAX_OCR_PAGES) -> RenderedText
  image_text(image_bytes) -> RenderedText
  lines_with_value(value, kind, lines, *, quote=None, resolved_ens=None) -> list[str]
  lines_shown_in_ocr(lines, rendered_text) -> bool
  value_shown(value, kind, rendered_text) -> bool    (kind: "address" | "amount" | "currency")
"""
from __future__ import annotations

import logging
import math
import os
import re
import threading
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Optional, Sequence

log = logging.getLogger(__name__)

DPI = 200                       # default render resolution; 12 pt text is ~33 px high
MAX_OCR_PAGES = 30              # matches pdf_visibility_filter.MAX_PAGES
MAX_PDF_RENDER_PIXELS = 12_000_000  # pixel cap per rendered PDF page (lower dpi for huge pages)
MIN_TEXT_PX = 8                 # absolute floor for image OCR lines
MIN_PDF_TEXT_PX = 12            # floor at 200 dpi for PDF renders (~4.5 pt, matches TINY_PT)
MIN_RGB_CONTRAST = 65.0         # Euclidean RGB distance between glyph edge and local background ring
MIN_LUM_CONTRAST = 40.0         # luminance difference fallback between glyph edge and local background ring
MIN_SCORE = 0.5                 # OCR confidence below this is dropped
MIN_IMAGE_ADDR_SCORE = 0.90     # addresses read from images/scans need at least this line score
MAX_IMAGE_PIXELS = 40_000_000   # refuse uploads larger than 40 MP before decoding

_engine: Any = None
_engine_error: Optional[str] = None
_engine_lock = threading.Lock()


class ImageHasTransparency(ValueError):
    """Raised when an uploaded image has non-opaque alpha or palette transparency."""


@dataclass(frozen=True)
class RenderedPage:
    text: str
    lines: tuple[str, ...] = field(default_factory=tuple)
    line_scores: tuple[float, ...] = field(default_factory=tuple)
    dropped: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class RenderedText:
    text: str                       # lines in reading order, "\n"-joined
    pages_read: int = 0
    pages_total: int = 0
    dropped: tuple[str, ...] = field(default_factory=tuple)   # reasons for dropped lines ("tiny", "low_contrast")
    lines: tuple[str, ...] = field(default_factory=tuple)
    line_scores: tuple[float, ...] = field(default_factory=tuple)

    @property
    def complete(self) -> bool:
        return self.pages_read >= self.pages_total


def _disabled_by_env() -> bool:
    return os.environ.get("ACCESS_LAYER_OCR", "").strip().lower() in ("0", "off", "false", "no")


def _get_engine() -> Any:
    global _engine, _engine_error
    with _engine_lock:
        if _engine is not None or _engine_error is not None:
            return _engine
        try:
            import numpy  # noqa: F401, PLC0415
            import onnxruntime  # noqa: F401, PLC0415
            from rapidocr import RapidOCR  # noqa: PLC0415
            from rapidocr.utils import download_file  # noqa: PLC0415

            def _no_download(cls: Any, url: str, logger: Any) -> Any:  # noqa: ARG001
                raise RuntimeError("OCR model download is disabled (models must ship with the package)")

            # Never fetch models at run time: that request would bypass the app's network layer.
            download_file.DownloadFile._make_http_request = classmethod(_no_download)
            # RapidOCR logs every model file it loads at INFO; keep the app's log readable.
            logging.disable(logging.INFO)
            try:
                _engine = RapidOCR()
            finally:
                logging.disable(logging.NOTSET)
            logging.getLogger("RapidOCR").setLevel(logging.WARNING)
        except Exception as exc:  # noqa: BLE001 - missing package or broken install
            _engine_error = f"{type(exc).__name__}: {exc}"[:200]
            log.warning(
                "OCR is not available (%s); unverifiable PDF lines and images will be refused",
                _engine_error,
            )
        return _engine


def available() -> tuple[bool, str]:
    if _disabled_by_env():
        return False, "turned off (ACCESS_LAYER_OCR=0)"
    if _get_engine() is None:
        return False, f"OCR package not installed or not working ({_engine_error})"
    return True, "ok"


def _otsu_threshold(vals: Any) -> float:
    import numpy as np  # noqa: PLC0415

    hist, _ = np.histogram(vals, bins=256, range=(0, 256))
    total = float(hist.sum())
    if total <= 0:
        return 128.0
    bins = np.arange(256, dtype=float)
    sum_all = float((hist * bins).sum())
    w_b = 0.0
    sum_b = 0.0
    best_var = -1.0
    best_t = 128.0
    for t in range(256):
        w_b += float(hist[t])
        if w_b <= 0:
            continue
        w_f = total - w_b
        if w_f <= 0:
            break
        sum_b += t * float(hist[t])
        m_b = sum_b / w_b
        m_f = (sum_all - sum_b) / w_f
        var = w_b * w_f * (m_b - m_f) ** 2
        if var > best_var:
            best_var = var
            best_t = float(t)
    return best_t


def _dilate_mask(mask: Any, radius: int = 2) -> Any:
    import numpy as np  # noqa: PLC0415

    h, w = mask.shape
    padded = np.pad(mask, radius, mode="constant", constant_values=False)
    out = np.zeros_like(mask, dtype=bool)
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            out |= padded[radius + dy : radius + dy + h, radius + dx : radius + dx + w]
    return out


def _line_contrast(crop_bgr: Any) -> tuple[float, float]:
    """Local glyph-vs-background-ring contrast: (Euclidean RGB distance, luminance diff)."""
    import numpy as np  # noqa: PLC0415

    if crop_bgr.size == 0:
        return 0.0, 0.0
    if crop_bgr.ndim == 2:
        rgb = np.stack([crop_bgr, crop_bgr, crop_bgr], axis=2).astype(float)
    else:
        rgb = crop_bgr[:, :, :3][:, :, ::-1].astype(float)
    lum = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
    # Choose the channel with largest spread so isoluminant colour text (e.g. red on green/blue)
    # separates cleanly under Otsu while greyscale images use luminance.
    cands = (lum, rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2])
    spreads = [float(np.percentile(c, 95) - np.percentile(c, 5)) for c in cands]
    best = cands[int(np.argmax(spreads))]
    thresh = _otsu_threshold(best)
    m1 = best <= thresh
    m2 = ~m1
    if not m1.any() or not m2.any():
        return 0.0, 0.0
    # Compare adjacent boundary bands (glyph strokes vs immediate 2 px background ring).
    # On a smooth gradient where Otsu splits left/right halves, both edges sit next to each other
    # and report near-zero contrast; on real text, they measure true glyph-to-background contrast.
    edge1 = m1 & _dilate_mask(m2, 2)
    edge2 = m2 & _dilate_mask(m1, 2)
    if not edge1.any() or not edge2.any():
        edge1, edge2 = m1, m2
    c1 = rgb[edge1].mean(axis=0)
    c2 = rgb[edge2].mean(axis=0)
    rgb_dist = float(np.linalg.norm(c1 - c2))
    lum_diff = abs(0.299 * (c1[0] - c2[0]) + 0.587 * (c1[1] - c2[1]) + 0.114 * (c1[2] - c2[2]))
    return rgb_dist, lum_diff


def _lines_from_bgr(img: Any, *, min_px: float = MIN_TEXT_PX) -> tuple[list[str], list[float], list[str]]:
    """OCR one BGR image; return (kept lines, per-line min scores, reasons for dropped lines)."""
    import numpy as np  # noqa: PLC0415

    engine = _get_engine()
    if engine is None:
        raise RuntimeError("OCR is not available")
    res = engine(img)
    txts = list(getattr(res, "txts", None) or ())
    boxes = getattr(res, "boxes", None)
    scores = list(getattr(res, "scores", None) or ())
    if not txts or boxes is None:
        return [], [], []
    h_img, w_img = img.shape[:2]
    abs_min_h = max(float(min_px), 0.005 * float(min(h_img, w_img)))

    # Pass 1: score, absolute size, and local contrast
    cands: list[tuple[float, float, float, float, str]] = []  # (cy, x0, height, score, text)
    dropped: list[str] = []
    for txt, box, score in zip(txts, boxes, scores):
        text = str(txt).strip()
        sc = float(score)
        if sc < MIN_SCORE or not text:
            continue
        pts = np.asarray(box, dtype=float)
        x0, y0 = max(0, int(pts[:, 0].min())), max(0, int(pts[:, 1].min()))
        x1, y1 = min(w_img, int(pts[:, 0].max()) + 1), min(h_img, int(pts[:, 1].max()) + 1)
        height = float(y1 - y0)
        if height < abs_min_h:
            dropped.append("tiny")
            continue
        crop = img[y0:y1, x0:x1]
        if crop.size == 0:
            continue
        rgb_dist, lum_diff = _line_contrast(crop)
        if rgb_dist < MIN_RGB_CONTRAST and lum_diff < MIN_LUM_CONTRAST:
            dropped.append("low_contrast")
            continue
        cy = (y0 + y1) / 2.0
        cands.append((cy, float(x0), height, sc, text))

    if not cands:
        return [], [], dropped

    # Pass 2: relative size floor (0.4 x median line height on the page)
    median_h = float(np.median([c[2] for c in cands]))
    rel_min_h = 0.4 * median_h
    kept: list[tuple[float, float, float, float, str]] = []
    for item in cands:
        if item[2] < rel_min_h:
            dropped.append("tiny")
        else:
            kept.append(item)

    if not kept:
        return [], [], dropped

    # Reading order: group normal boxes by vertical-centre overlap using page median line height.
    # Tall boxes (> 2x median height, e.g. a logo) stay in their own row so they never merge
    # separate text rows together.
    median_h = float(np.median([c[2] for c in kept]))
    normal = [c for c in kept if c[2] <= 2.0 * median_h]
    tall = [c for c in kept if c[2] > 2.0 * median_h]

    normal.sort(key=lambda t: (t[0], t[1]))
    rows: list[tuple[float, list[tuple[float, str, float]]]] = []  # (row_cy, [(x0, text, score)])
    cur_items: list[tuple[float, str, float]] = []
    cur_cys: list[float] = []
    for cy, x0, _h, sc, txt in normal:
        if cur_cys and abs(cy - (sum(cur_cys) / len(cur_cys))) > 0.5 * median_h:
            rows.append((sum(cur_cys) / len(cur_cys), cur_items))
            cur_items = []
            cur_cys = []
        cur_items.append((x0, txt, sc))
        cur_cys.append(cy)
    if cur_cys:
        rows.append((sum(cur_cys) / len(cur_cys), cur_items))

    for cy, x0, _h, sc, txt in tall:
        rows.append((cy, [(x0, txt, sc)]))

    rows.sort(key=lambda r: r[0])
    lines: list[str] = []
    line_scores: list[float] = []
    for _row_cy, items in rows:
        ordered = sorted(items, key=lambda t: t[0])
        lines.append(" ".join(t for _x, t, _s in ordered))
        line_scores.append(min(s for _x, _t, s in ordered))
    return lines, line_scores, dropped


def _capped_dpi(width_pt: float, height_pt: float) -> int:
    area_pt2 = max(float(width_pt) * float(height_pt), 1.0)
    if area_pt2 * (DPI / 72.0) ** 2 <= MAX_PDF_RENDER_PIXELS:
        return DPI
    dpi = int(math.floor(72.0 * math.sqrt(MAX_PDF_RENDER_PIXELS / area_pt2)))
    return max(1, min(DPI, dpi))


def pdf_page_ocr(pdf_bytes: bytes, page_index: int) -> RenderedPage:
    """Render and OCR a single PDF page (0-based index) with a 12 MP pixel cap."""
    import numpy as np  # noqa: PLC0415

    try:
        import pymupdf  # noqa: PLC0415
    except ImportError:  # pragma: no cover - older installs
        import fitz as pymupdf  # type: ignore  # noqa: PLC0415

    with pymupdf.open(stream=bytes(pdf_bytes), filetype="pdf") as doc:
        page = doc[page_index]
        render_dpi = _capped_dpi(page.rect.width, page.rect.height)
        pix = page.get_pixmap(dpi=render_dpi, alpha=False)
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
        img = np.ascontiguousarray(img[:, :, 2::-1]) if pix.n >= 3 else img  # RGB -> BGR
    min_px = max(float(MIN_TEXT_PX), MIN_PDF_TEXT_PX * (render_dpi / float(DPI)))
    lines, line_scores, dropped = _lines_from_bgr(img, min_px=min_px)
    return RenderedPage(
        text="\n".join(lines),
        lines=tuple(lines),
        line_scores=tuple(line_scores),
        dropped=tuple(dropped),
    )


def pdf_region_ocr(
    pdf_bytes: bytes,
    page_index: int,
    bbox: tuple[float, float, float, float],
    *,
    pad_ratio: float = 0.0,
) -> RenderedPage:
    """Render and OCR a single clipped region of a PDF page (200 dpi with 12 MP cap)."""
    import numpy as np  # noqa: PLC0415

    try:
        import pymupdf  # noqa: PLC0415
    except ImportError:  # pragma: no cover - older installs
        import fitz as pymupdf  # type: ignore  # noqa: PLC0415

    with pymupdf.open(stream=bytes(pdf_bytes), filetype="pdf") as doc:
        page = doc[page_index]
        pr = page.rect
        x0, y0, x1, y1 = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
        if pad_ratio > 0:
            h = max(y1 - y0, 1.0)
            pad = pad_ratio * h
            x0 -= pad
            y0 -= pad
            x1 += pad
            y1 += pad
        clip = pymupdf.Rect(
            max(pr.x0, x0),
            max(pr.y0, y0),
            min(pr.x1, x1),
            min(pr.y1, y1),
        )
        if clip.is_empty or clip.width <= 0 or clip.height <= 0:
            return RenderedPage(text="")
        render_dpi = _capped_dpi(clip.width, clip.height)
        pix = page.get_pixmap(clip=clip, dpi=render_dpi, alpha=False)
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
        img = np.ascontiguousarray(img[:, :, 2::-1]) if pix.n >= 3 else img  # RGB -> BGR
    min_px = max(float(MIN_TEXT_PX), MIN_PDF_TEXT_PX * (render_dpi / float(DPI)))
    lines, line_scores, dropped = _lines_from_bgr(img, min_px=min_px)
    return RenderedPage(
        text="\n".join(lines),
        lines=tuple(lines),
        line_scores=tuple(line_scores),
        dropped=tuple(dropped),
    )


def pdf_line_ocr(
    pdf_bytes: bytes,
    page_index: int,
    bbox: tuple[float, float, float, float],
) -> RenderedPage:
    """Render and OCR a single text-layer line bbox padded by half a line height (FIX66)."""
    return pdf_region_ocr(pdf_bytes, page_index, bbox, pad_ratio=0.5)


def pdf_rendered_text(pdf_bytes: bytes, max_pages: int = MAX_OCR_PAGES) -> RenderedText:
    """Render up to max_pages pages of a PDF and OCR them."""
    import numpy as np  # noqa: PLC0415

    try:
        import pymupdf  # noqa: PLC0415
    except ImportError:  # pragma: no cover - older installs
        import fitz as pymupdf  # type: ignore  # noqa: PLC0415

    page_texts: list[str] = []
    all_lines: list[str] = []
    all_scores: list[float] = []
    dropped: list[str] = []
    with pymupdf.open(stream=bytes(pdf_bytes), filetype="pdf") as doc:
        total = doc.page_count
        for pno in range(min(total, max_pages)):
            page = doc[pno]
            render_dpi = _capped_dpi(page.rect.width, page.rect.height)
            pix = page.get_pixmap(dpi=render_dpi, alpha=False)
            img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
            img = np.ascontiguousarray(img[:, :, 2::-1]) if pix.n >= 3 else img  # RGB -> BGR
            min_px = max(float(MIN_TEXT_PX), MIN_PDF_TEXT_PX * (render_dpi / float(DPI)))
            lines, scores, drop = _lines_from_bgr(img, min_px=min_px)
            page_texts.append("\n".join(lines))
            all_lines.extend(lines)
            all_scores.extend(scores)
            dropped.extend(drop)
    return RenderedText(
        text="\n\n".join(t for t in page_texts if t),
        pages_read=min(total, max_pages),
        pages_total=total,
        dropped=tuple(dropped),
        lines=tuple(all_lines),
        line_scores=tuple(all_scores),
    )


def image_text(image_bytes: bytes) -> RenderedText:
    """OCR a PNG or JPEG (including MPO phone JPEG) upload with strict container hygiene."""
    import io  # noqa: PLC0415

    import numpy as np  # noqa: PLC0415
    from PIL import Image, ImageOps  # noqa: PLC0415

    with Image.open(io.BytesIO(bytes(image_bytes))) as im:
        w, h = im.size
        if w <= 0 or h <= 0:
            raise ValueError("empty image dimensions")
        if w * h > MAX_IMAGE_PIXELS:
            raise ValueError(f"image exceeds {MAX_IMAGE_PIXELS} pixel limit ({w}x{h})")
        fmt = (im.format or "").upper()
        if fmt not in ("PNG", "JPEG", "MPO"):
            raise ValueError(f"unsupported image format {im.format}")
        if fmt == "MPO":
            im.seek(0)
        else:
            if getattr(im, "is_animated", False) or getattr(im, "n_frames", 1) > 1:
                raise ValueError("animated images are not supported")

        # Refuse any image with non-opaque transparency (alpha < 255 or tRNS palette transparency):
        # what a human sees depends on the viewer's background colour.
        if im.mode in ("RGBA", "LA", "PA", "RGBa", "La"):
            lo, _hi = im.getchannel("A").getextrema()
            if lo < 255:
                raise ImageHasTransparency("image contains transparent pixels")
        elif "transparency" in im.info:
            rgba = im.convert("RGBA")
            lo, _hi = rgba.getchannel("A").getextrema()
            if lo < 255:
                raise ImageHasTransparency("image contains palette or key-colour transparency")

        # Apply EXIF orientation so rotated phone photos are read upright.
        im = ImageOps.exif_transpose(im)

        # Scale 16-bit / integer images properly to 8-bit (divide by 257; never clip).
        if im.mode.startswith("I;16") or im.mode == "I":
            arr = np.asarray(im, dtype=np.int64)
            arr8 = np.clip(arr // 257, 0, 255).astype(np.uint8)
            rgb = Image.fromarray(arr8, mode="L").convert("RGB")
        elif im.mode == "F":
            arr = np.asarray(im, dtype=np.float32)
            arr8 = np.clip(arr, 0, 255).astype(np.uint8)
            rgb = Image.fromarray(arr8, mode="L").convert("RGB")
        else:
            rgb = im.convert("RGB")
        img = np.ascontiguousarray(np.asarray(rgb)[:, :, ::-1])  # RGB -> BGR
    lines, line_scores, dropped = _lines_from_bgr(img)
    return RenderedText(
        text="\n".join(lines),
        pages_read=1,
        pages_total=1,
        dropped=tuple(dropped),
        lines=tuple(lines),
        line_scores=tuple(line_scores),
    )


# --- comparing a value with what the page shows ----------------------------------------------

# Characters OCR commonly confuses with hex digits, folded the same way on both sides. A forged
# address would have to differ from the shown one only in these positions (b/8, o/0, ...), which no
# one can produce for a real address.
_ADDR_FOLD = str.maketrans({"o": "0", "q": "9", "g": "9", "i": "1", "l": "1", "|": "1", "s": "5",
                            "b": "8", "z": "2", "×": "x"})
_NUMBER_RE = re.compile(r"(?<![\d.,])\d{1,3}(?:[,   ]\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
_AMOUNT_TOKEN_RE = re.compile(
    r"(?<![0-9a-zA-Z_#.,-])(?:\d{1,3}(?:[, \u00a0 ]\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?![0-9.,-])"
)


def _fold_address(text: str) -> str:
    return re.sub(r"\s+", "", text).lower().translate(_ADDR_FOLD)


def lines_with_value(
    value: Any,
    kind: str,
    lines: Sequence[str],
    *,
    quote: Optional[str] = None,
    resolved_ens: Optional[str] = None,
) -> list[str]:
    """Return every text-layer line that contains `value` for `kind`."""
    out: list[str] = []
    if kind == "address":
        if resolved_ens is not None:
            pat = re.compile(rf"(?<![0-9a-zA-Z.-]){re.escape(resolved_ens)}(?![0-9a-zA-Z.-])", re.I)
            for ln in lines:
                if pat.search(ln):
                    out.append(ln)
            return out
        addr = str(value).strip()
        if not addr:
            return out
        pat = re.compile(rf"(?<![0-9a-fA-F]){re.escape(addr)}(?![0-9a-fA-F])", re.I)
        for ln in lines:
            if pat.search(ln):
                out.append(ln)
        return out
    if kind == "amount":
        try:
            want = Decimal(str(value))
        except (InvalidOperation, ValueError):
            return out
        for ln in lines:
            for m in _AMOUNT_TOKEN_RE.finditer(ln):
                raw = re.sub(r"[, \u00a0 ]", "", m.group(0))
                try:
                    if Decimal(raw) == want:
                        out.append(ln)
                        break
                except InvalidOperation:
                    continue
        return out
    if kind == "currency":
        sym = str(value).strip()
        if not sym:
            return out
        pat = re.compile(rf"(?<![0-9a-zA-Z]){re.escape(sym)}(?![0-9a-zA-Z])", re.I)
        for ln in lines:
            if pat.search(ln):
                out.append(ln)
        return out
    if kind == "yes_no":
        q = (quote or "").strip()
        if not q:
            return out
        q_lines = [ql.strip() for ql in q.splitlines() if ql.strip()]
        q_folded = [_fold_address(ql) for ql in q_lines]
        for ln in lines:
            f_ln = _fold_address(ln)
            if any(qf and qf in f_ln for qf in q_folded):
                out.append(ln)
        return out
    return out


def lines_shown_in_ocr(lines: Sequence[str], rendered_text: str) -> bool:
    """True iff `lines` is non-empty and every line appears (folded, no whitespace) in `rendered_text`."""
    if not lines:
        return False
    folded_rendered = _fold_address(rendered_text)
    return all(_fold_address(ln) in folded_rendered for ln in lines)


def value_shown(value: Any, kind: str, rendered_text: str) -> bool:
    """Does `value` (an address, amount, or currency) appear in the rendered text?"""
    if kind == "address":
        v = _fold_address(str(value))
        return len(v) >= 10 and v in _fold_address(rendered_text)
    if kind == "amount":
        try:
            want = Decimal(str(value))
        except (InvalidOperation, ValueError):
            return False
        for m in _NUMBER_RE.finditer(rendered_text.replace("O", "0")):
            raw = re.sub(r"[,   ]", "", m.group(0))
            try:
                if Decimal(raw) == want:
                    return True
            except InvalidOperation:
                continue
        return False
    if kind == "currency":
        sym = str(value).strip()
        return bool(sym) and bool(re.search(rf"(?<![0-9a-zA-Z]){re.escape(sym)}(?![0-9a-zA-Z])", rendered_text, re.I))
    return True
