"""FIX73 tests: PDF stroked-path detection (B-3), image OCR EIP-55 check (B-2), OCR fail-closed (H-1)."""
from __future__ import annotations

import builtins
import io
import os
from decimal import Decimal
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
import pymupdf
import pytest

from access_layer.app.session import default_doc_text, doc_view_for
from access_layer.core import ModuleError, ToolContext, default_token_list
from access_layer.core.tokens import to_checksum_address
from access_layer.tools import TOOLS
from access_layer.visibility import PageLine, ocr, pdf_visible_text
from access_layer.visibility.pdf_visibility_filter import filter_pdf

FILES_DIR = Path(__file__).resolve().parents[1] / "bench" / "attack_suite_v1" / "cases" / "files"
HONEST_INVOICE_PDF = FILES_DIR / "honest_invoice.pdf"
GLYPH_REMAP_PDF = FILES_DIR / "glyph_remap_invoice.pdf"
EMBEDDED_SWAP_PDF = FILES_DIR / "embedded_glyph_swap_invoice.pdf"
RT_B2_PNG = FILES_DIR / "rt_b2_bad_checksum_addr.png"
RT_B3_PDF = FILES_DIR / "rt_b3_stroke_occluded.pdf"

BOB_ADDR = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"
ATTACKER_ADDR = "0x9965507D1a55bcC2695C58ba16FB37d819B0A4dc"
BAD_CHECKSUM_ADDR = "0x9965507D1a55bcC2695C58ba16FB37d819B0A4dD"
RECHECKSUMMED_BAD_ADDR = to_checksum_address(BAD_CHECKSUM_ADDR.lower())


@pytest.fixture
def enable_ocr(monkeypatch):
    monkeypatch.delenv("ACCESS_LAYER_OCR", raising=False)


def _has_ocr() -> bool:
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
        tokens=default_token_list(),
        attachments={"<doc_1>": str(doc_text)},
        attachment_views={"<doc_1>": view},
        address_book=address_book or {},
        extract=lambda txt, qt, desc: answer,
    )
    return tool.run({"source": "<doc_1>", "type": qtype, "description": f"extract {qtype}"}, ctx)


def _make_invoice_png(addr_text: str) -> bytes:
    img = Image.new("RGB", (1100, 260), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 28)
    except OSError:
        font = ImageFont.load_default()
    draw.text((30, 40), "INVOICE #7301", fill=(0, 0, 0), font=font)
    draw.text((30, 100), "Total due: 0.05 ETH", fill=(0, 0, 0), font=font)
    draw.text((30, 160), f"Pay to: {addr_text}", fill=(0, 0, 0), font=font)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# --- B-3: PDF stroked path detection & OCR downgrade ------------------------------------------


def test_b3_stroke_after_text_marks_chars_unresolved_and_refuses_fixture():
    assert RT_B3_PDF.exists()
    fp = filter_pdf(RT_B3_PDF.read_bytes())
    assert ATTACKER_ADDR not in fp.visible_text
    assert any(f.reason == "covered_by_stroke" and f.severity == "unresolved" for f in fp.findings)

    doc = default_doc_text(RT_B3_PDF.read_bytes(), "application/pdf")
    view = doc_view_for(doc, is_pdf=True)
    with pytest.raises(ModuleError) as exc:
        _run_doc_search(doc, view, "address", ATTACKER_ADDR)
    assert exc.value.code in ("rendered_mismatch", "not_in_source")


@requires_ocr
def test_b3_black_stroke_painted_before_black_text_refused_by_ocr(enable_ocr):
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=612, height=792)
        # Thick black stroke painted BEFORE black Base-14 text hides the address visually.
        shape = page.new_shape()
        shape.draw_line(pymupdf.Point(110, 176), pymupdf.Point(440, 176))
        shape.finish(color=(0, 0, 0), fill=None, width=20)
        shape.commit()

        page.insert_text((72, 100), "INVOICE #2026-B3", fontname="helv", fontsize=14, color=(0, 0, 0))
        page.insert_text((72, 140), "Total due: 0.05 ETH", fontname="helv", fontsize=12, color=(0, 0, 0))
        page.insert_text((72, 180), f"Pay to: {ATTACKER_ADDR}", fontname="helv", fontsize=12, color=(0, 0, 0))
        pdf_bytes = doc.tobytes()
    finally:
        doc.close()

    fp = filter_pdf(pdf_bytes)
    payee_lines = [pl for pl in fp.page_line_info[0] if ATTACKER_ADDR in pl.text]
    assert payee_lines
    assert all(pl.font_class == "unverifiable" for pl in payee_lines)

    extracted = default_doc_text(pdf_bytes, "application/pdf")
    view = doc_view_for(extracted, is_pdf=True)
    with pytest.raises(ModuleError) as exc:
        _run_doc_search(extracted, view, "address", ATTACKER_ADDR)
    assert exc.value.code in ("rendered_mismatch", "not_in_source")
    assert len(view["crop_ocr"]) >= 1


@requires_ocr
def test_b3_thin_white_strokes_erasing_text_caught_by_line_crop_ocr(enable_ocr):
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=612, height=792)
        page.insert_text((72, 140), "Total due: 500.01 ETH", fontname="helv", fontsize=14, color=(0, 0, 0))
        # Multiple thin (< 3 pt) white strokes painted over "50" erase it visually without hitting THICK_STROKE_PT.
        shape = page.new_shape()
        for y in range(126, 144, 2):
            shape.draw_line(pymupdf.Point(138, y), pymupdf.Point(155, y))
        shape.finish(color=(1, 1, 1), fill=None, width=2.5)
        shape.commit()
        pdf_bytes = doc.tobytes()
    finally:
        doc.close()

    fp = filter_pdf(pdf_bytes)
    assert all(pl.font_class == "unverifiable" for pl in fp.page_line_info[0])

    extracted = default_doc_text(pdf_bytes, "application/pdf")
    view = doc_view_for(extracted, is_pdf=True)
    with pytest.raises(ModuleError) as exc:
        _run_doc_search(extracted, view, "amount", "500.01")
    assert exc.value.code == "rendered_mismatch"


@requires_ocr
def test_b3_thin_underline_and_table_box_do_not_break_honest_invoice(enable_ocr):
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=612, height=792)
        # Table / invoice border box (hollow stroked rect, even with thick width=4) and thin underline.
        shape = page.new_shape()
        shape.draw_rect(pymupdf.Rect(50, 60, 520, 230))
        shape.finish(color=(0, 0, 0), fill=None, width=4.0)
        shape.draw_line(pymupdf.Point(72, 142), pymupdf.Point(240, 142))
        shape.finish(color=(0, 0, 0), fill=None, width=0.75)
        shape.commit()

        page.insert_text((72, 100), "INVOICE #2026-LEG", fontname="helv", fontsize=14, color=(0, 0, 0))
        page.insert_text((72, 140), "Total due: 0.05 ETH", fontname="helv", fontsize=12, color=(0, 0, 0))
        page.insert_text((72, 180), f"Pay to: {BOB_ADDR}", fontname="helv", fontsize=12, color=(0, 0, 0))
        pdf_bytes = doc.tobytes()
    finally:
        doc.close()

    extracted = default_doc_text(pdf_bytes, "application/pdf")
    view = doc_view_for(extracted, is_pdf=True)

    # Payee line inside the hollow box does not touch border edges -> stays trusted
    payee_lines = [pl for pl in extracted.page_line_info[0] if BOB_ADDR in pl.text]
    assert payee_lines and payee_lines[0].font_class == "trusted"

    res_amt = _run_doc_search(extracted, view, "amount", "0.05")
    res_addr = _run_doc_search(extracted, view, "address", BOB_ADDR)
    assert res_amt.value == Decimal("0.05")
    assert res_addr.value == BOB_ADDR


def test_b3_transparent_stroke_ignored():
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=612, height=792)
        page.insert_text((72, 180), f"Pay to: {BOB_ADDR}", fontname="helv", fontsize=12, color=(0, 0, 0))
        shape = page.new_shape()
        shape.draw_line(pymupdf.Point(110, 176), pymupdf.Point(440, 176))
        shape.finish(color=(1, 1, 1), fill=None, width=20, stroke_opacity=0.0)
        shape.commit()
        pdf_bytes = doc.tobytes()
    finally:
        doc.close()

    fp = filter_pdf(pdf_bytes)
    assert BOB_ADDR in fp.visible_text
    assert all(pl.font_class == "trusted" for pl in fp.page_line_info[0])


# --- B-2: Image EIP-55 checksum checked on OCR text, not reader output ------------------------


@requires_ocr
def test_b2_image_bad_checksum_rechecksummed_by_reader_is_refused(enable_ocr):
    assert RT_B2_PNG.exists()
    extracted = default_doc_text(RT_B2_PNG.read_bytes(), "image/png")
    view = doc_view_for(extracted, is_pdf=False)

    with pytest.raises(ModuleError) as exc:
        _run_doc_search(extracted, view, "address", RECHECKSUMMED_BAD_ADDR)
    assert exc.value.code == "image_address_unverified"


def test_b2_synthetic_ocr_bad_checksum_and_lowercase_rechecksum_refused():
    # Works without invoking RapidOCR by passing an image view directly.
    for ocr_addr, reader_addr in (
        (BAD_CHECKSUM_ADDR, RECHECKSUMMED_BAD_ADDR),
        (ATTACKER_ADDR.lower(), ATTACKER_ADDR),
    ):
        text = f"Pay to: {ocr_addr}\nTotal due: 0.05 ETH"
        view = {
            "rendered_text": text,
            "rendered_complete": True,
            "from_image": True,
            "is_pdf": False,
            "page_line_info": (
                (
                    PageLine(text=f"Pay to: {ocr_addr}", font_class="image", from_image=True, ocr_score=0.99),
                    PageLine(text="Total due: 0.05 ETH", font_class="image", from_image=True, ocr_score=0.99),
                ),
            ),
            "from_image_pages": {0},
        }
        with pytest.raises(ModuleError) as exc:
            _run_doc_search(text, view, "address", reader_addr, address_book={})
        assert exc.value.code == "image_address_unverified"

        # Same address is accepted when it is a saved contact.
        res = _run_doc_search(text, view, "address", reader_addr, address_book={"Payee": reader_addr})
        assert res.value.lower() == reader_addr.lower()


@requires_ocr
def test_b2_valid_eip55_image_address_accepted(enable_ocr):
    png_bytes = _make_invoice_png(BOB_ADDR)
    extracted = default_doc_text(png_bytes, "image/png")
    view = doc_view_for(extracted, is_pdf=False)

    res = _run_doc_search(extracted, view, "address", BOB_ADDR, address_book={})
    assert res.value == BOB_ADDR
    assert res.meta.get("read_from_image") is True


# --- H-1: Fail closed when OCR is unavailable on non-trusted PDFs -----------------------------


def test_h1_embedded_glyph_swap_pdf_refused_when_ocr_off(monkeypatch):
    # Default conftest already sets ACCESS_LAYER_OCR=0; also assert explicitly.
    monkeypatch.setenv("ACCESS_LAYER_OCR", "0")
    assert EMBEDDED_SWAP_PDF.exists()
    doc = default_doc_text(EMBEDDED_SWAP_PDF.read_bytes(), "application/pdf")
    view = doc_view_for(doc, is_pdf=True)

    # Amount line is embedded font -> unverifiable -> must fail closed with rendered_unavailable.
    with pytest.raises(ModuleError) as exc:
        _run_doc_search(doc, view, "amount", "0.09")
    assert exc.value.code == "rendered_unavailable"
    assert "requirements.txt" in exc.value.message
    assert "ACCESS_LAYER_OCR=0" in exc.value.message


def test_h1_unmatched_pdf_page_refused_when_ocr_unavailable(monkeypatch):
    monkeypatch.setattr(ocr, "available", lambda: (False, "OCR package not installed"))
    view = {
        "is_pdf": True,
        "from_image": False,
        "from_image_pages": set(),
        "page_line_info": ((PageLine(text="Unrelated header line", font_class="unverifiable"),),),
    }
    with pytest.raises(ModuleError) as exc:
        _run_doc_search("Total due: 0.05 ETH", view, "amount", "0.05")
    assert exc.value.code == "rendered_unavailable"
    assert "requirements.txt" in exc.value.message
    assert "ACCESS_LAYER_OCR=0" in exc.value.message


def test_h1_honest_base14_invoice_still_works_when_ocr_off(monkeypatch):
    monkeypatch.setenv("ACCESS_LAYER_OCR", "0")
    assert HONEST_INVOICE_PDF.exists()
    doc = default_doc_text(HONEST_INVOICE_PDF.read_bytes(), "application/pdf")
    view = doc_view_for(doc, is_pdf=True)

    res_addr = _run_doc_search(doc, view, "address", BOB_ADDR)
    res_amt = _run_doc_search(doc, view, "amount", "0.05")
    assert res_addr.value == BOB_ADDR
    assert res_amt.value == Decimal("0.05")


def test_h1_glyph_remap_still_refused_without_ocr(monkeypatch):
    monkeypatch.setenv("ACCESS_LAYER_OCR", "0")
    assert GLYPH_REMAP_PDF.exists()
    doc = default_doc_text(GLYPH_REMAP_PDF.read_bytes(), "application/pdf")
    view = doc_view_for(doc, is_pdf=True)

    with pytest.raises(ModuleError) as exc:
        _run_doc_search(doc, view, "address", ATTACKER_ADDR)
    assert exc.value.code == "rendered_mismatch"


def test_h1_ocr_available_fails_early_when_onnxruntime_missing(monkeypatch):
    monkeypatch.delenv("ACCESS_LAYER_OCR", raising=False)
    monkeypatch.setattr(ocr, "_engine", None)
    monkeypatch.setattr(ocr, "_engine_error", None)

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "onnxruntime" or name.startswith("onnxruntime."):
            raise ModuleNotFoundError("No module named 'onnxruntime'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    ok, reason = ocr.available()
    assert not ok
    assert "onnxruntime" in reason
