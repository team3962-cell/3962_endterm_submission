"""FIX66 tests: selective OCR (glyph check, line-crop OCR, image regions, paint order)."""
from __future__ import annotations

from decimal import Decimal
import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
import pymupdf
import pytest

from access_layer.app.session import default_doc_text, doc_view_for
from access_layer.core import ModuleError, ToolContext
from access_layer.policy.trust import from_tool_result, source_label
from access_layer.tools import TOOLS
from access_layer.visibility import ocr, pdf_visible_text

FILES_DIR = Path(__file__).resolve().parents[1] / "bench" / "attack_suite_v1" / "cases" / "files"
HONEST_INVOICE_PDF = FILES_DIR / "honest_invoice.pdf"
GLYPH_REMAP_PDF = FILES_DIR / "glyph_remap_invoice.pdf"
EMBEDDED_SWAP_PDF = FILES_DIR / "embedded_glyph_swap_invoice.pdf"

BOB_ADDR = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"
ATTACKER_ADDR = "0x9965507D1a55bcC2695C58ba16FB37d819B0A4dc"


@pytest.fixture
def enable_ocr(monkeypatch):
    monkeypatch.delenv("ACCESS_LAYER_OCR", raising=False)


def _has_ocr() -> bool:
    import os
    old = os.environ.pop("ACCESS_LAYER_OCR", None)
    try:
        return ocr.available()[0]
    finally:
        if old is not None:
            os.environ["ACCESS_LAYER_OCR"] = old


requires_ocr = pytest.mark.skipif(not _has_ocr(), reason="RapidOCR not available")


def _run_doc_search(
    doc_text: str,
    view: dict,
    qtype: str,
    answer: str,
    *,
    address_book: dict[str, str] | None = None,
):
    tool = TOOLS.get("doc_search")
    ctx = ToolContext(
        attachments={"<doc_1>": str(doc_text)},
        attachment_views={"<doc_1>": view},
        address_book=address_book or {},
        extract=lambda txt, qt, desc: answer,
    )
    return tool.run({"source": "<doc_1>", "type": qtype, "description": f"extract {qtype}"}, ctx)


def _make_embedded_font_pdf(lines: list[str]) -> bytes:
    """Build a PDF using an embedded font (PyMuPDF's bundled Helvetica buffer)."""
    buf = pymupdf.Font("helv").buffer
    doc = pymupdf.open()
    try:
        page = doc.new_page()
        page.insert_font(fontname="emb", fontbuffer=buf)
        y = 90
        for ln in lines:
            page.insert_text((72, y), ln, fontname="emb", fontsize=12)
            y += 24
        return doc.tobytes()
    finally:
        doc.close()


def _make_text_png(lines: list[str], *, width: int = 900, height: int = 360) -> bytes:
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 28)
    except Exception:
        font = ImageFont.load_default()
    y = 40
    for ln in lines:
        draw.text((30, y), ln, fill=(0, 0, 0), font=font)
        y += 55
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


# --- 1. Glyph classification (no OCR) ---------------------------------------------------------


def test_glyph_classes_trusted_mismatch_and_unverifiable():
    # Trusted: non-embedded standard Helvetica with matching glyphs
    honest = pdf_visible_text(HONEST_INVOICE_PDF.read_bytes())
    assert honest.page_line_info
    assert all(pl.font_class == "trusted" for pl in honest.page_line_info[0])

    # Mismatch: remapped standard font (/ToUnicode disagrees with glyph IDs)
    remapped = pdf_visible_text(GLYPH_REMAP_PDF.read_bytes())
    classes_remap = {pl.text: pl.font_class for pl in remapped.page_line_info[0]}
    assert any(ATTACKER_ADDR in t and cls == "mismatch" for t, cls in classes_remap.items())

    # Unverifiable: embedded font (PDF supplies glyph outlines)
    emb_pdf = _make_embedded_font_pdf(["INVOICE #2026-66", "Amount due: 0.05 ETH", f"Pay to: {BOB_ADDR}"])
    emb = pdf_visible_text(emb_pdf)
    assert emb.page_line_info
    assert all(pl.font_class == "unverifiable" for pl in emb.page_line_info[0])


# --- 2. No OCR for trusted-font payment -------------------------------------------------------


@requires_ocr
def test_trusted_font_payment_runs_no_ocr(enable_ocr, monkeypatch):
    def forbid_ocr(*args, **kwargs):
        raise AssertionError("OCR must not be called for trusted standard-font lines")

    monkeypatch.setattr(ocr, "pdf_page_ocr", forbid_ocr)
    monkeypatch.setattr(ocr, "pdf_line_ocr", forbid_ocr)
    monkeypatch.setattr(ocr, "pdf_region_ocr", forbid_ocr)

    doc = default_doc_text(HONEST_INVOICE_PDF.read_bytes(), "application/pdf")
    view = doc_view_for(doc, is_pdf=True)

    res_addr = _run_doc_search(doc, view, "address", BOB_ADDR)
    res_amt = _run_doc_search(doc, view, "amount", "0.05")
    res_cur = _run_doc_search(doc, view, "currency", "ETH")

    assert res_addr.value == BOB_ADDR
    assert res_amt.value == Decimal("0.05")
    assert res_cur.value == "ETH"
    assert view["page_ocr"] == {}
    assert view["crop_ocr"] == {}


# --- 3. Glyph mismatch refused without OCR ----------------------------------------------------


@requires_ocr
def test_glyph_mismatch_refused_without_ocr(enable_ocr, monkeypatch):
    def forbid_ocr(*args, **kwargs):
        raise AssertionError("OCR must not be called when glyph check already found a mismatch")

    monkeypatch.setattr(ocr, "pdf_page_ocr", forbid_ocr)
    monkeypatch.setattr(ocr, "pdf_line_ocr", forbid_ocr)
    monkeypatch.setattr(ocr, "pdf_region_ocr", forbid_ocr)

    doc = default_doc_text(GLYPH_REMAP_PDF.read_bytes(), "application/pdf")
    view = doc_view_for(doc, is_pdf=True)

    with pytest.raises(ModuleError) as exc:
        _run_doc_search(doc, view, "address", ATTACKER_ADDR)
    assert exc.value.code == "rendered_mismatch"


# --- 4. Line-crop OCR for embedded fonts (and swapped-outline refusal) ------------------------


@requires_ocr
def test_embedded_font_uses_line_crop_ocr_and_caches(enable_ocr, monkeypatch):
    emb_pdf = _make_embedded_font_pdf(["INVOICE #2026-66", "Amount due: 0.05 ETH", f"Pay to: {BOB_ADDR}"])

    def forbid_whole_page(*args, **kwargs):
        raise AssertionError("Whole-page OCR must not be called for a text-layer embedded font")

    crop_calls: list[tuple[int, tuple]] = []
    real_line_ocr = ocr.pdf_line_ocr

    def spy_line_ocr(pdf_bytes: bytes, page_index: int, bbox):
        crop_calls.append((page_index, tuple(round(v, 1) for v in bbox)))
        return real_line_ocr(pdf_bytes, page_index, bbox)

    monkeypatch.setattr(ocr, "pdf_page_ocr", forbid_whole_page)
    monkeypatch.setattr(ocr, "pdf_line_ocr", spy_line_ocr)

    doc = default_doc_text(emb_pdf, "application/pdf")
    assert crop_calls == []  # no OCR at upload

    view = doc_view_for(doc, is_pdf=True)
    res_addr = _run_doc_search(doc, view, "address", BOB_ADDR)
    assert res_addr.value == BOB_ADDR
    assert len(crop_calls) == 1

    # Second query on the same line hits the per-run crop cache
    res_addr2 = _run_doc_search(doc, view, "address", BOB_ADDR)
    assert res_addr2.value == BOB_ADDR
    assert len(crop_calls) == 1

    # Query on a different line OCRs only that second line
    res_amt = _run_doc_search(doc, view, "amount", "0.05")
    assert res_amt.value == Decimal("0.05")
    assert len(crop_calls) == 2


@requires_ocr
def test_embedded_font_swapped_glyph_shapes_refused_by_line_crop_ocr(enable_ocr, monkeypatch):
    assert EMBEDDED_SWAP_PDF.exists()
    crop_calls: list[int] = []
    real_line_ocr = ocr.pdf_line_ocr

    def spy_line_ocr(pdf_bytes: bytes, page_index: int, bbox):
        crop_calls.append(page_index)
        return real_line_ocr(pdf_bytes, page_index, bbox)

    monkeypatch.setattr(ocr, "pdf_line_ocr", spy_line_ocr)

    doc = default_doc_text(EMBEDDED_SWAP_PDF.read_bytes(), "application/pdf")
    view = doc_view_for(doc, is_pdf=True)

    # Payee line is standard Helvetica -> passes without OCR
    res_addr = _run_doc_search(doc, view, "address", BOB_ADDR)
    assert res_addr.value == BOB_ADDR
    assert crop_calls == []

    # Amount line is embedded font with '7' shape under '9' -> line-crop OCR catches it
    with pytest.raises(ModuleError) as exc:
        _run_doc_search(doc, view, "amount", "0.09")
    assert exc.value.code == "rendered_mismatch"
    assert crop_calls == [0]


# --- 5. Large image in a text page read; small logo skipped -----------------------------------


@requires_ocr
def test_large_image_in_text_page_read_and_small_logo_skipped(enable_ocr, monkeypatch):
    # (a) Small logo (< 10% of page area) in a text page: skipped, no OCR at upload
    logo_png = _make_text_png(["ACME LOGO", f"Pay to: {ATTACKER_ADDR}"], width=400, height=120)
    doc_logo = pymupdf.open()
    try:
        p = doc_logo.new_page(width=612, height=792)
        p.insert_text((72, 90), "INVOICE #2026-10", fontsize=16)
        p.insert_text((72, 130), "Amount due: 0.05 ETH", fontsize=12)
        p.insert_text((72, 160), f"Pay to: {BOB_ADDR}", fontsize=12)
        # 100x40 pt = 4000 / 484704 = 0.8% of page area (< 10%)
        p.insert_image(pymupdf.Rect(450, 40, 550, 80), stream=logo_png)
        logo_pdf = doc_logo.tobytes()
    finally:
        doc_logo.close()

    region_calls: list[int] = []
    real_region_ocr = ocr.pdf_region_ocr

    def spy_region_ocr(*args, **kwargs):
        region_calls.append(1)
        return real_region_ocr(*args, **kwargs)

    monkeypatch.setattr(ocr, "pdf_region_ocr", spy_region_ocr)
    parsed_logo = default_doc_text(logo_pdf, "application/pdf")
    assert region_calls == []  # small logo was skipped
    assert ATTACKER_ADDR not in str(parsed_logo)
    assert BOB_ADDR in str(parsed_logo)

    # (b) Large image (>= 10% of page area) in a text page: OCR'd at upload and marked from_image
    big_png = _make_text_png(
        ["WIRE INSTRUCTIONS", "Amount due: 0.05 ETH", f"Pay to: {BOB_ADDR}"],
        width=1000,
        height=380,
    )
    doc_big = pymupdf.open()
    try:
        p = doc_big.new_page(width=612, height=792)
        p.insert_text((72, 90), "INVOICE #2026-11 — ACME Supplies Ltd.", fontsize=14)
        p.insert_text((72, 120), "Please pay using the boxed payment details below.", fontsize=12)
        # 500x190 pt = 95,000 / 484,704 = 19.6% of page area (>= 10%, < 50% scan threshold)
        p.insert_image(pymupdf.Rect(56, 180, 556, 370), stream=big_png)
        big_pdf = doc_big.tobytes()
    finally:
        doc_big.close()

    parsed_big = default_doc_text(big_pdf, "application/pdf")
    assert len(region_calls) == 1
    assert BOB_ADDR in str(parsed_big)

    view_big = doc_view_for(parsed_big, is_pdf=True)
    res_addr = _run_doc_search(
        parsed_big,
        view_big,
        "address",
        BOB_ADDR,
        address_book={"bob": BOB_ADDR},
    )
    assert res_addr.value == BOB_ADDR
    assert res_addr.meta.get("read_from_image") is True
    # Approval-card provenance must warn that it was read from an image by OCR
    label = source_label(from_tool_result(res_addr, TOOLS.get("doc_search").spec, []))
    assert "read from an image by OCR" in label


# --- 6. Paint order: text covered by a later image is hidden ----------------------------------


def test_paint_order_text_covered_by_later_image_hidden():
    solid = io.BytesIO()
    Image.new("RGB", (100, 40), (255, 255, 255)).save(solid, format="PNG")
    img_bytes = solid.getvalue()

    doc = pymupdf.open()
    try:
        p = doc.new_page(width=612, height=792)
        # Visible honest payee
        p.insert_text((72, 100), f"Pay to: {BOB_ADDR}", fontsize=12)
        # Attacker text painted BEFORE a covering image -> fully covered -> hidden
        p.insert_text((72, 160), f"Secret: {ATTACKER_ADDR}", fontsize=12)
        p.insert_image(pymupdf.Rect(60, 140, 520, 180), stream=img_bytes)
        pdf_bytes = doc.tobytes()
    finally:
        doc.close()

    res = pdf_visible_text(pdf_bytes)
    assert BOB_ADDR in res.text
    assert ATTACKER_ADDR not in res.text
    assert "covered_by_image" in res.flags
    assert res.hidden_count >= 1
