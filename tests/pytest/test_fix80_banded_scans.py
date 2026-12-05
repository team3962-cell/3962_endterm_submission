"""FIX80: scanned PDFs stored as several image bands (common scanner output) are read by OCR, not refused."""
from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("rapidocr")
pymupdf = pytest.importorskip("pymupdf")

from access_layer.app.session import default_doc_text  # noqa: E402
from access_layer.visibility.pdf_visibility_filter import _union_coverage  # noqa: E402

ROOT = (Path(__file__).resolve().parents[2] / "source")
HONEST = ROOT.parent / "tests" / "bench" / "attack_suite_v1" / "cases" / "files" / "honest_invoice.pdf"
BOB = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"


@pytest.fixture()
def enable_ocr(monkeypatch):
    monkeypatch.delenv("ACCESS_LAYER_OCR", raising=False)


def _banded_scan(bands: int) -> bytes:
    """Render the honest invoice, then rebuild it as an image-only page made of horizontal bands."""
    src = pymupdf.open(str(HONEST))
    pix = src[0].get_pixmap(dpi=150)
    rect = src[0].rect
    out = pymupdf.open()
    page = out.new_page(width=rect.width, height=rect.height)
    band_h = pix.height // bands
    for i in range(bands):
        y0 = i * band_h
        y1 = pix.height if i == bands - 1 else (i + 1) * band_h
        clip = pymupdf.IRect(0, y0, pix.width, y1)
        strip = pymupdf.Pixmap(pymupdf.csRGB, clip, False)
        strip.copy(pix, clip)
        png = strip.tobytes("png")
        top = rect.height * y0 / pix.height
        bottom = rect.height * y1 / pix.height
        page.insert_image(pymupdf.Rect(0, top, rect.width, bottom), stream=png)
    return out.tobytes()


def test_union_coverage_counts_bands_together():
    page = (0, 0, 100, 100)
    bands = [(0, 0, 100, 25), (0, 25, 100, 50), (0, 50, 100, 75), (0, 75, 100, 100)]
    assert _union_coverage(bands, page) == pytest.approx(1.0)
    assert _union_coverage([(0, 0, 100, 25), (0, 0, 100, 25)], page) == pytest.approx(0.25)  # overlap once
    assert _union_coverage([(0, 0, 10, 10)], page) == pytest.approx(0.01, abs=0.005)  # 64x64 grid


def test_banded_scan_is_read_by_ocr(enable_ocr):
    text = default_doc_text(_banded_scan(4), "application/pdf")
    assert getattr(text, "from_image", False) is True
    assert "Bob" in text and "0.05" in text


def test_page_with_no_text_but_a_small_image_is_still_tried_with_ocr(enable_ocr):
    # A scan placed small in the middle of the page (under half the area): no visible text at all,
    # so OCR is the only way to read it; it must not be refused as "no visible text" without trying.
    src = pymupdf.open(str(HONEST))
    png = src[0].get_pixmap(dpi=200).tobytes("png")
    out = pymupdf.open()
    page = out.new_page(width=1224, height=1584)  # twice the size: the image covers a quarter
    page.insert_image(pymupdf.Rect(0, 0, 612, 792), stream=png)
    text = default_doc_text(out.tobytes(), "application/pdf")
    assert getattr(text, "from_image", False) is True
    assert "Bob" in text
