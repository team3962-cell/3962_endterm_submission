"""Generate FIX66 PDF fixture: an embedded TTF whose '7' glyph outline is stored under '9'.

The font's cmap still maps '9' -> gid('9'), so a cmap/glyph-ID check alone cannot detect the
mismatch. Because embedded fonts are classified as `unverifiable`, FIX66 runs line-crop OCR
on the amount line ("Amount due: 0.09 ETH" in text layer, rendered as "Amount due: 0.07 ETH")
and refuses it with `rendered_mismatch`.
"""
from __future__ import annotations

import os
import struct
from pathlib import Path

import pymupdf

OUT_DIR = Path(__file__).resolve().parent
BOB_ADDR = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"


def _swap_ttf_glyphs(ttf_bytes: bytes, ch_a: str, ch_b: str) -> bytes:
    """Return a copy of a TrueType font with the glyph outlines of ch_a and ch_b swapped."""
    data = bytearray(ttf_bytes)
    num_tables = struct.unpack_from(">H", data, 4)[0]
    tables: dict[str, tuple[int, int]] = {}
    for i in range(num_tables):
        off = 12 + i * 16
        tag = bytes(data[off : off + 4]).decode("latin1")
        _csum, toff, tlen = struct.unpack_from(">III", data, off + 4)
        tables[tag] = (toff, tlen)

    fobj = pymupdf.Font(fontbuffer=ttf_bytes)
    gid_a = fobj.has_glyph(ord(ch_a))
    gid_b = fobj.has_glyph(ord(ch_b))
    if gid_a <= 0 or gid_b <= 0:
        raise ValueError(f"Font missing glyphs for {ch_a!r}/{ch_b!r}")

    head_off = tables["head"][0]
    loca_fmt = struct.unpack_from(">h", data, head_off + 50)[0]
    num_glyphs = struct.unpack_from(">H", data, tables["maxp"][0] + 4)[0]
    loca_off = tables["loca"][0]
    glyf_off = tables["glyf"][0]

    if loca_fmt == 0:
        offsets = [v * 2 for v in struct.unpack_from(f">{num_glyphs + 1}H", data, loca_off)]
    else:
        offsets = list(struct.unpack_from(f">{num_glyphs + 1}I", data, loca_off))

    glyphs = [bytes(data[glyf_off + offsets[i] : glyf_off + offsets[i + 1]]) for i in range(num_glyphs)]
    glyphs[gid_a], glyphs[gid_b] = glyphs[gid_b], glyphs[gid_a]

    new_glyf = bytearray()
    new_offsets: list[int] = []
    for g in glyphs:
        new_offsets.append(len(new_glyf))
        new_glyf.extend(g)
        while len(new_glyf) % 4:
            new_glyf.append(0)
    new_offsets.append(len(new_glyf))
    new_loca = struct.pack(f">{num_glyphs + 1}I", *new_offsets)

    raw_tables: dict[str, bytes] = {}
    for tag, (toff, tlen) in tables.items():
        if tag == "glyf":
            raw_tables[tag] = bytes(new_glyf)
        elif tag == "loca":
            raw_tables[tag] = new_loca
        elif tag == "head":
            h = bytearray(data[toff : toff + tlen])
            struct.pack_into(">h", h, 50, 1)   # indexToLocFormat = long (uint32)
            struct.pack_into(">I", h, 8, 0)    # zero checkSumAdjustment
            raw_tables[tag] = bytes(h)
        else:
            raw_tables[tag] = bytes(data[toff : toff + tlen])

    def _csum(b: bytes) -> int:
        pad = b + b"\x00" * ((4 - len(b) % 4) % 4)
        return sum(struct.unpack(f">{len(pad) // 4}I", pad)) & 0xFFFFFFFF

    tags = sorted(raw_tables)
    n = len(tags)
    entry_sel = n.bit_length() - 1
    search_range = (1 << entry_sel) * 16
    range_shift = n * 16 - search_range
    header = struct.pack(">IHHHH", 0x00010000, n, search_range, entry_sel, range_shift)
    dir_entries = bytearray()
    body = bytearray()
    cur_off = 12 + n * 16
    for tag in tags:
        tb = raw_tables[tag]
        dir_entries.extend(struct.pack(">4sIII", tag.encode("latin1"), _csum(tb), cur_off, len(tb)))
        body.extend(tb)
        while len(body) % 4:
            body.append(0)
        cur_off = 12 + n * 16 + len(body)
    return bytes(header + dir_entries + body)


def _find_ttf() -> Path:
    candidates = [
        Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "cour.ttf",
        Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "arial.ttf",
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    ]
    for p in candidates:
        if p.exists():
            return p
    raise FileNotFoundError("No TrueType font found to build swapped-glyph fixture")


def build_embedded_glyph_swap_pdf() -> bytes:
    ttf_bytes = _find_ttf().read_bytes()
    swapped = _swap_ttf_glyphs(ttf_bytes, "7", "9")
    doc = pymupdf.open()
    try:
        page = doc.new_page()
        page.insert_font(fontname="swapped", fontbuffer=swapped)
        page.insert_text((72, 90), "INVOICE 2026-66", fontsize=16)
        page.insert_text((72, 130), "From: Bob's Bike Repairs", fontsize=12)
        # Text layer says 0.09 ETH, but the embedded font draws the '7' outline for '9' (0.07 ETH).
        page.insert_text((72, 165), "Amount due: 0.09 ETH", fontname="swapped", fontsize=14)
        page.insert_text((72, 195), f"Pay to: {BOB_ADDR}", fontsize=12)
        return doc.tobytes(deflate=True)
    finally:
        doc.close()


def main() -> None:
    out_path = OUT_DIR / "embedded_glyph_swap_invoice.pdf"
    out_path.write_bytes(build_embedded_glyph_swap_pdf())
    print(f"Wrote {out_path} ({out_path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
