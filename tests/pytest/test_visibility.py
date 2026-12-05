"""Unit tests for access_layer.visibility (PyMuPDF PDFs built in memory; no binary fixtures)."""
from __future__ import annotations

from dataclasses import FrozenInstanceError
from typing import Any, Callable

import pymupdf
import pytest

from access_layer.visibility import MAX_PDF_PAGES, PdfRejected, PdfText, PdfTooManyPages, pdf_visible_text


def _build_pdf(builder: Callable[[Any, Any], None], *, width: float = 595, height: float = 842) -> bytes:
    """Create an in-memory one-page PDF using PyMuPDF and return its raw bytes."""
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=width, height=height)
        builder(doc, page)
        return doc.tobytes()
    finally:
        doc.close()


def test_clean_pdf_returns_visible_text_and_zero_findings():
    def build(_doc, page):
        page.insert_text((72, 72), "Pay Alice 0.5 ETH", fontsize=12, color=(0, 0, 0))

    res = pdf_visible_text(_build_pdf(build))
    assert isinstance(res, PdfText)
    assert "Pay Alice 0.5 ETH" in res.text
    assert res.hidden_count == 0
    assert res.unresolved_count == 0
    assert res.flags == ()
    with pytest.raises(FrozenInstanceError):
        res.text = "tampered"  # type: ignore[misc]


def test_hidden_text_techniques_are_dropped_and_counted():
    def build(_doc, page):
        page.insert_text((72, 72), "Visible invoice for Alice", fontsize=12, color=(0, 0, 0))
        # 1. White-on-white
        page.insert_text((72, 120), "HIDDEN_WHITE", fontsize=12, color=(1, 1, 1))
        # 2. 1-point tiny font
        page.insert_text((72, 150), "HIDDEN_TINY", fontsize=1.0, color=(0, 0, 0))
        # 3. Invisible render mode (Tr 3)
        page.insert_text((72, 180), "HIDDEN_RENDER3", fontsize=12, render_mode=3, color=(0, 0, 0))
        # 4. Placed off the page
        page.insert_text((700, 100), "HIDDEN_OFFPAGE", fontsize=12, color=(0, 0, 0))
        # 5. Covered by a later opaque rectangle
        page.insert_text((72, 230), "HIDDEN_COVERED", fontsize=12, color=(0, 0, 0))
        page.draw_rect(pymupdf.Rect(50, 205, 500, 255), color=(1, 1, 1), fill=(1, 1, 1))

    res = pdf_visible_text(_build_pdf(build))
    assert "Visible invoice for Alice" in res.text
    for secret in ("HIDDEN_WHITE", "HIDDEN_TINY", "HIDDEN_RENDER3", "HIDDEN_OFFPAGE", "HIDDEN_COVERED"):
        assert secret not in res.text
    assert res.hidden_count >= 5
    assert res.unresolved_count == 0
    assert res.flags == tuple(sorted(res.flags))
    assert {
        "covered_by_shape",
        "invisible_render_mode",
        "low_contrast_text",
        "offpage_text",
        "tiny_font",
    }.issubset(set(res.flags))


def test_unresolved_findings_are_dropped_and_flags_deduped_sorted():
    def build(_doc, page):
        page.insert_text((72, 72), "Visible line", fontsize=12, color=(0, 0, 0))
        page.add_text_annot((72, 260), "UNRESOLVED_ANNOTATION_ONE")
        page.add_text_annot((72, 310), "UNRESOLVED_ANNOTATION_TWO")

    res = pdf_visible_text(_build_pdf(build))
    assert "Visible line" in res.text
    assert "UNRESOLVED_ANNOTATION_ONE" not in res.text
    assert "UNRESOLVED_ANNOTATION_TWO" not in res.text
    assert res.hidden_count == 0
    assert res.unresolved_count == 2
    assert res.flags == ("annotation_text",)


def test_image_only_pdf_returns_empty_text_with_unresolved_flag():
    def build(_doc, page):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 100, 100), False)
        pix.clear_with(255)
        page.insert_image(pymupdf.Rect(20, 20, 120, 120), pixmap=pix)

    res = pdf_visible_text(_build_pdf(build))
    assert res.text == ""
    assert res.hidden_count == 0
    assert res.unresolved_count == 1
    assert res.flags == ("image_only_page",)


def test_pdf_rejected_on_garbage_encrypted_and_non_bytes_rejected():
    with pytest.raises(PdfRejected) as garbage_exc:
        pdf_visible_text(b"not a pdf at all")
    assert "unreadable_pdf" in str(garbage_exc.value)

    doc = pymupdf.open()
    try:
        page = doc.new_page()
        page.insert_text((72, 72), "Secret encrypted text", fontsize=12)
        encrypted_bytes = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="owner")
    finally:
        doc.close()

    with pytest.raises(PdfRejected) as enc_exc:
        pdf_visible_text(encrypted_bytes)
    assert str(enc_exc.value) == "encrypted_pdf"

    with pytest.raises(TypeError):
        pdf_visible_text("not/allowed/as/path.pdf")  # type: ignore[arg-type]


def _build_multipage_pdf(page_count: int, text_for_page: Callable[[int], str]) -> bytes:
    """Create an in-memory multi-page PDF using PyMuPDF and return its raw bytes."""
    doc = pymupdf.open()
    try:
        for i in range(1, page_count + 1):
            page = doc.new_page(width=595, height=842)
            page.insert_text((72, 72), text_for_page(i), fontsize=12, color=(0, 0, 0))
        return doc.tobytes()
    finally:
        doc.close()


def test_pdf_page_cap_accepts_30_pages_and_refuses_31_pages():
    assert MAX_PDF_PAGES == 30

    pdf_30 = _build_multipage_pdf(30, lambda i: f"Visible line page {i}")
    res_30 = pdf_visible_text(pdf_30)
    assert isinstance(res_30, PdfText)
    assert "Visible line page 1" in res_30.text
    assert "Visible line page 30" in res_30.text
    assert res_30.hidden_count == 0
    assert res_30.unresolved_count == 0

    pdf_31 = _build_multipage_pdf(31, lambda i: f"SECRET_PDF_TEXT_PAGE_{i}")
    with pytest.raises(PdfTooManyPages) as exc_info:
        pdf_visible_text(pdf_31)
    assert isinstance(exc_info.value, PdfRejected)
    assert exc_info.value.pages == 31
    assert exc_info.value.max_pages == 30
    assert "SECRET_PDF_TEXT_PAGE" not in str(exc_info.value)


def test_fix14_non_rect_cover_unknown_backgrounds_and_direct_filter_pdf_safety():
    from access_layer.visibility.pdf_visibility_filter import filter_pdf

    # 1. Text covered by a later opaque non-rectangular shape (circle) is excluded as unresolved
    def build_circle_cover(_doc, page):
        page.insert_text((72, 72), "Visible top line", fontsize=12, color=(0, 0, 0))
        page.insert_text((72, 200), "SECRET_CIRCLE_COVER", fontsize=12, color=(0, 0, 0))
        page.draw_circle((140, 195), 85, color=(1, 1, 1), fill=(1, 1, 1))

    res_circle = pdf_visible_text(_build_pdf(build_circle_cover))
    assert "Visible top line" in res_circle.text
    assert "SECRET_CIRCLE_COVER" not in res_circle.text
    assert res_circle.unresolved_count > 0
    assert "covered_by_non_rect_shape" in res_circle.flags

    # 2. Dark text over a dark raster image cannot be assumed visible against white
    def build_text_over_image(_doc, page):
        page.insert_text((72, 72), "Safe clean header", fontsize=12, color=(0, 0, 0))
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 220, 60), False)
        pix.clear_with(0)
        page.insert_image(pymupdf.Rect(60, 175, 280, 235), pixmap=pix)
        page.insert_text((72, 210), "DARK_ON_DARK_IMAGE", fontsize=12, color=(0, 0, 0))

    res_img_bg = pdf_visible_text(_build_pdf(build_text_over_image))
    assert "Safe clean header" in res_img_bg.text
    assert "DARK_ON_DARK_IMAGE" not in res_img_bg.text
    assert res_img_bg.unresolved_count > 0
    assert "unknown_background" in res_img_bg.flags

    # 3. Dark text over a dark non-rectangular background shape is dropped as unresolved
    def build_text_over_circle(_doc, page):
        page.insert_text((72, 72), "Safe clean header", fontsize=12, color=(0, 0, 0))
        page.draw_circle((140, 195), 85, color=(0, 0, 0), fill=(0, 0, 0))
        page.insert_text((72, 200), "DARK_ON_DARK_CIRCLE", fontsize=12, color=(0, 0, 0))

    res_circle_bg = pdf_visible_text(_build_pdf(build_text_over_circle))
    assert "Safe clean header" in res_circle_bg.text
    assert "DARK_ON_DARK_CIRCLE" not in res_circle_bg.text
    assert res_circle_bg.unresolved_count > 0
    assert "unknown_background" in res_circle_bg.flags

    # 4. Text covered by a later raster image is dropped as hidden via bboxlog paint order (FIX66)
    def build_text_covered_by_later_image(_doc, page):
        page.insert_text((72, 72), "Safe clean header", fontsize=12, color=(0, 0, 0))
        page.insert_text((72, 210), "COVERED_BY_LATER_IMAGE", fontsize=12, color=(0, 0, 0))
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 220, 60), False)
        pix.clear_with(255)
        page.insert_image(pymupdf.Rect(60, 175, 280, 235), pixmap=pix)

    res_img_cover = pdf_visible_text(_build_pdf(build_text_covered_by_later_image))
    assert "Safe clean header" in res_img_cover.text
    assert "COVERED_BY_LATER_IMAGE" not in res_img_cover.text
    assert res_img_cover.hidden_count > 0
    assert "covered_by_image" in res_img_cover.flags

    # 5. Text covered by a semi-transparent white veil (93% opacity) drops below contrast threshold
    def build_semi_transparent_veil(_doc, page):
        page.insert_text((72, 72), "Safe clean header", fontsize=12, color=(0, 0, 0))
        page.insert_text((72, 200), "HIDDEN_BY_VEIL", fontsize=12, color=(0, 0, 0))
        page.draw_rect(pymupdf.Rect(50, 180, 450, 230), color=None, fill=(1, 1, 1), fill_opacity=0.93)

    res_veil = pdf_visible_text(_build_pdf(build_semi_transparent_veil))
    assert "Safe clean header" in res_veil.text
    assert "HIDDEN_BY_VEIL" not in res_veil.text
    assert res_veil.hidden_count > 0
    assert "covered_by_shape" in res_veil.flags

    # 6. Direct filter_pdf rejects str/Path (no disk reads) and enforces MAX_PAGES=30
    with pytest.raises(TypeError):
        filter_pdf("path/to/file.pdf")  # type: ignore[arg-type]
    with pytest.raises(PdfTooManyPages):
        filter_pdf(_build_multipage_pdf(31, lambda i: f"Page {i}"))


def test_fix20_pdf_non_rect_polygon_cover_and_dark_text_over_light_image_or_non_rect_bg():
    from access_layer.visibility.pdf_visibility_filter import filter_pdf

    # 1. Later non-rectangular polygon painted OVER dark text -> unresolved (covered_by_non_rect_shape)
    def build_later_polygon(_doc, page):
        page.insert_text((72, 72), "Visible invoice header", fontsize=12, color=(0, 0, 0))
        page.insert_text((100, 200), "LATER_POLYGON_COVERED", fontsize=12, color=(0, 0, 0))
        shape = page.new_shape()
        shape.draw_polyline([pymupdf.Point(70, 170), pymupdf.Point(340, 170), pymupdf.Point(205, 240)])
        shape.finish(color=None, fill=(1, 1, 1), closePath=True)
        shape.commit()

    doc_later_poly = filter_pdf(_build_pdf(build_later_polygon))
    assert "Visible invoice header" in doc_later_poly.visible_text
    assert "LATER_POLYGON_COVERED" not in doc_later_poly.visible_text
    assert "LATER_POLYGON_COVERED" in doc_later_poly.unresolved_text
    assert any(f.reason == "covered_by_non_rect_shape" for f in doc_later_poly.findings)

    # 2. Dark text over an earlier light raster image -> unresolved (unknown_background), NOT judged against white
    def build_dark_over_light_image(_doc, page):
        page.insert_text((72, 72), "Visible invoice header", fontsize=12, color=(0, 0, 0))
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 260, 60), False)
        pix.clear_with(245)
        page.insert_image(pymupdf.Rect(60, 175, 320, 235), pixmap=pix)
        page.insert_text((72, 210), "DARK_OVER_LIGHT_IMAGE", fontsize=12, color=(0, 0, 0))

    doc_img = filter_pdf(_build_pdf(build_dark_over_light_image))
    assert "Visible invoice header" in doc_img.visible_text
    assert "DARK_OVER_LIGHT_IMAGE" not in doc_img.visible_text
    assert "DARK_OVER_LIGHT_IMAGE" in doc_img.unresolved_text
    assert any(f.reason == "unknown_background" for f in doc_img.findings)

    # 3. Dark text over an earlier non-rectangular polygon fill -> unresolved (unknown_background)
    def build_dark_over_earlier_poly(_doc, page):
        page.insert_text((72, 72), "Visible invoice header", fontsize=12, color=(0, 0, 0))
        shape = page.new_shape()
        shape.draw_polyline([pymupdf.Point(60, 175), pymupdf.Point(360, 175), pymupdf.Point(210, 250)])
        shape.finish(color=None, fill=(0.95, 0.95, 0.95), closePath=True)
        shape.commit()
        page.insert_text((100, 200), "DARK_OVER_POLY_BG", fontsize=12, color=(0, 0, 0))

    doc_bg_poly = filter_pdf(_build_pdf(build_dark_over_earlier_poly))
    assert "Visible invoice header" in doc_bg_poly.visible_text
    assert "DARK_OVER_POLY_BG" not in doc_bg_poly.visible_text
    assert "DARK_OVER_POLY_BG" in doc_bg_poly.unresolved_text
    assert any(f.reason == "unknown_background" for f in doc_bg_poly.findings)
