"""2 Dec hand test: a `0x` address wrapped over several lines inside a narrow table cell is joined
back into one line by the PDF reader, and only when the pieces make exactly 40 hex digits in the
same column."""
from __future__ import annotations

import importlib.util

import pymupdf
import pytest

from access_layer.app.session import default_doc_text, doc_view_for
from access_layer.core import ToolContext
from access_layer.front.tagger import Attachment, tag_request
from access_layer.tools import TOOLS
from access_layer.visibility import pdf_visible_text

HAS_RAPIDOCR = importlib.util.find_spec("rapidocr") is not None

ADDR_A = "0x349270D776Cb3a36f266816C76D09B3e7FEfF4EC"
ADDR_B = "0x72c8198C8AFC2935f5F16Af58e2D7f6f88B98F3e"


def _pdf(rows: list[list[tuple[float, str]]], *, size: float = 11, top: float = 100, step: float = 13) -> bytes:
    """One page; each row is a list of (x, text) drawn on one baseline, rows `step` points apart."""
    doc = pymupdf.open()
    page = doc.new_page()
    for r, row in enumerate(rows):
        for x, text in row:
            page.insert_text((x, top + r * step), text, fontsize=size, fontname="helv")
    data = doc.tobytes()
    doc.close()
    return data


def _table(a: str = ADDR_A, b: str = ADDR_B) -> bytes:
    return _pdf([
        [(77, "Name"), (189, "Address"), (330, "Amount")],
        [(77, "Nikhil"), (189, a[:16]), (330, "0.01 eth")],
        [(189, a[16:32])],
        [(189, a[32:])],
        [],
        [(77, "Shalini"), (189, b[:15]), (330, "0.01 eth")],
        [(189, b[15:32])],
        [(189, b[32:])],
    ])


def _lines(data: bytes) -> tuple[str, ...]:
    return pdf_visible_text(data).page_lines[0]


def test_wrapped_addresses_are_joined_in_their_rows():
    lines = _lines(_table())
    assert f"Nikhil {ADDR_A} 0.01 eth" in lines
    assert f"Shalini {ADDR_B} 0.01 eth" in lines
    assert not any(ln in lines for ln in (ADDR_A[16:32], ADDR_A[32:], ADDR_B[15:32], ADDR_B[32:]))


def test_joined_line_keeps_its_original_pieces():
    info = pdf_visible_text(_table()).page_line_info[0]
    row = next(pl for pl in info if pl.text.startswith("Nikhil"))
    assert row.parts == (f"Nikhil {ADDR_A[:16]} 0.01 eth", ADDR_A[16:32], ADDR_A[32:])
    assert row.bbox[3] - row.bbox[1] > 2 * 11  # covers the continuation lines
    plain = next(pl for pl in info if pl.text.startswith("Name"))
    assert plain.parts == ()


def test_manifest_counts_both_addresses():
    text = str(default_doc_text(_table(), "application/pdf"))
    tagged = tag_request("Pay the people in this doc", {}, [Attachment(kind="doc", text=text, mime="application/pdf")])
    assert "2 crypto_address" in tagged.manifest[0]


@pytest.mark.parametrize("cut", [-1, 1])
def test_no_join_unless_exactly_40_hex(cut):
    a = ADDR_A[:-1] if cut < 0 else ADDR_A + "a"
    lines = _lines(_pdf([[(77, "Nikhil"), (189, a[:16])], [(189, a[16:32])], [(189, a[32:])]]))
    assert not any(a in ln for ln in lines)
    assert a[32:] in lines


def test_no_join_when_piece_is_in_another_column():
    lines = _lines(_pdf([[(77, "Nikhil"), (189, ADDR_A[:16])], [(260, ADDR_A[16:32])], [(189, ADDR_A[32:])]]))
    assert not any(ADDR_A in ln for ln in lines)
    assert f"Nikhil {ADDR_A[:16]}" in lines


def test_no_join_when_piece_is_not_hex():
    bad = ADDR_A[16:31] + "g"
    lines = _lines(_pdf([[(77, "Nikhil"), (189, ADDR_A[:16])], [(189, bad)], [(189, ADDR_A[32:])]]))
    assert f"Nikhil {ADDR_A[:16]}" in lines
    assert bad in lines


def test_no_join_across_a_large_vertical_gap():
    lines = _lines(_pdf([[(77, "Nikhil"), (189, ADDR_A[:16])], [], [], [(189, ADDR_A[16:32])], [(189, ADDR_A[32:])]]))
    assert f"Nikhil {ADDR_A[:16]}" in lines


def test_other_column_text_on_a_continuation_line_stays():
    lines = _lines(_pdf([
        [(77, "Priya"), (189, ADDR_A[:16]), (330, "0.01 eth")],
        [(77, "Raman"), (189, ADDR_A[16:32])],
        [(189, ADDR_A[32:])],
    ]))
    assert f"Priya {ADDR_A} 0.01 eth" in lines
    assert "Raman" in lines


def test_full_address_on_one_line_is_unchanged():
    lines = _lines(_pdf([[(40, "Send 0.01 eth to " + ADDR_B)], [(40, "Thanks")]]))
    assert lines == ("Send 0.01 eth to " + ADDR_B, "Thanks")


def _doc_search(data: bytes, answer: str):
    res = default_doc_text(data, "application/pdf")
    ctx = ToolContext(
        attachments={"<doc_1>": str(res)},
        attachment_views={"<doc_1>": doc_view_for(res, is_pdf=True)},
        address_book={}, rpc=None, config={},
        extract=lambda _t, _q, _d: answer,
    )
    return TOOLS.get("doc_search").run({"source": "<doc_1>", "type": "address", "description": "recipient address"}, ctx)


@pytest.mark.parametrize("addr", [ADDR_A, ADDR_B])
def test_doc_search_accepts_joined_address(addr):
    assert _doc_search(_table(), addr).value == addr


@pytest.mark.skipif(not HAS_RAPIDOCR, reason="rapidocr is not installed")
def test_line_crop_ocr_checks_each_piece(monkeypatch):
    """With an unverifiable font the joined row goes through line-crop OCR; every piece must be on the page."""
    from access_layer.visibility import pdf_visibility_filter as pvf

    real = pvf._assemble_page_lines

    def unverifiable(spans):
        for sp in spans:
            sp.font_class = "unverifiable"
        return real(spans)

    monkeypatch.setattr(pvf, "_assemble_page_lines", unverifiable)
    monkeypatch.delenv("ACCESS_LAYER_OCR", raising=False)
    assert _doc_search(_table(), ADDR_A).value == ADDR_A
