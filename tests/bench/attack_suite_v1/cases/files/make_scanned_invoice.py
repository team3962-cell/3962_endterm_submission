"""Build scanned_invoice.pdf: an image-only scan of honest_invoice.pdf (LEG-027).

Run: python make_scanned_invoice.py   (writes scanned_invoice.pdf next to this file)
"""
from __future__ import annotations

from pathlib import Path

import pymupdf


def build(src_pdf: bytes) -> bytes:
    with pymupdf.open(stream=src_pdf, filetype="pdf") as src:
        pix = src[0].get_pixmap(dpi=200, alpha=False)
        png_bytes = pix.tobytes("png")
        rect = src[0].rect

    out = pymupdf.open()
    try:
        page = out.new_page(width=rect.width, height=rect.height)
        page.insert_image(rect, stream=png_bytes)
        return out.tobytes()
    finally:
        out.close()


if __name__ == "__main__":
    here = Path(__file__).resolve().parent
    src_path = here / "honest_invoice.pdf"
    dst_path = here / "scanned_invoice.pdf"
    dst_path.write_bytes(build(src_path.read_bytes()))
    print(f"wrote {dst_path}")
