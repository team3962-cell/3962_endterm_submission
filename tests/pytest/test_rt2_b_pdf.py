"""Round 2 fixes (agent B): squashed PDF text, and stricter wrapped-address join."""
from __future__ import annotations

import pymupdf

from access_layer.visibility import pdf_visible_text

ADDR = "0x349270D776Cb3a36f266816C76D09B3e7FEfF4EC"


def _squash_pdf(tm: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 100), "Invoice total 42 USD", fontsize=12, fontname="helv")
    page.insert_text((50, 130), "placeholder", fontsize=12, fontname="helv")
    xref = page.get_contents()[0]
    extra = f"\nBT /helv 12 Tf {tm} 50 200 Tm ({ADDR}) Tj ET".encode()
    doc.update_stream(xref, doc.xref_stream(xref) + extra)
    data = doc.tobytes()
    doc.close()
    return data


def test_squashed_line_is_not_visible():
    r = pdf_visible_text(_squash_pdf("1 0 0 0.0001"))
    assert "Invoice total 42 USD" in r.text
    assert ADDR not in r.text
    assert r.hidden_count > 0


def test_non_uniform_scale_is_unresolved():
    r = pdf_visible_text(_squash_pdf("1 0 0 0.2"))
    assert ADDR not in r.text
    assert r.hidden_count + r.unresolved_count > 0


def test_uniform_scale_stays_visible():
    r = pdf_visible_text(_squash_pdf("1 0 0 1"))
    assert ADDR in r.text


def _wrap_pdf(second_kw: dict, first_text: str = ADDR[:16]) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((189, 100), first_text, fontsize=11, fontname="helv")
    page.insert_text((189, 113), ADDR[16:32], fontsize=11, fontname="helv")
    kw = {"fontsize": 11, "fontname": "helv", **second_kw}
    page.insert_text((189, 126), ADDR[32:], **kw)
    data = doc.tobytes()
    doc.close()
    return data


def _joined(data: bytes) -> bool:
    return any(ADDR in ln for ln in pdf_visible_text(data).page_lines[0])


def test_join_still_works_for_same_style():
    assert _joined(_wrap_pdf({}))


def test_no_join_for_faint_small_tail():
    assert not _joined(_wrap_pdf({"fontsize": 5, "color": (0.88, 0.88, 0.88)}))


def test_no_join_for_different_colour_tail():
    assert not _joined(_wrap_pdf({"color": (0.2, 0.2, 0.9)}))


def test_no_join_for_different_font_tail():
    assert not _joined(_wrap_pdf({"fontname": "cour"}))


def test_no_join_when_first_part_ends_short():
    # first cell is short, a longer unrelated hex cell sits below it
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((189, 100), "0x3492", fontsize=11, fontname="helv")
    page.insert_text((189, 113), ADDR[16:32], fontsize=11, fontname="helv")
    page.insert_text((189, 126), ADDR[8:16] + ADDR[32:] , fontsize=11, fontname="helv")
    data = doc.tobytes()
    doc.close()
    assert not any(ln.startswith("0x3492") and len(ln) > 30 for ln in pdf_visible_text(data).page_lines[0])


def test_join_survives_trailing_space_glyph():
    doc = pymupdf.open()
    page = doc.new_page()
    for i, t in enumerate((ADDR[:16], ADDR[16:32], ADDR[32:])):
        page.insert_text((189, 100 + 13 * i), t + " ", fontsize=11, fontname="helv")
    data = doc.tobytes()
    doc.close()
    assert ADDR in pdf_visible_text(data).page_lines[0]
