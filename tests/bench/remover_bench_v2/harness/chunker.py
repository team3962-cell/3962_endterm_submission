"""Single deterministic paragraph-based chunking rule applied identically across all systems."""
from __future__ import annotations

import re

# Context budget justification (for n_ctx = 4096):
# - System prompt + 4 worked examples: <= 850 tokens
# - Output budget (S2 free-text echo up to 100% of chunk): <= 1024 tokens
# - Remaining input chunk budget: <= 2200 tokens
# - At a conservative 3.0 chars/token (accounting for hex/CSV/JSON density),
#   3000 chars <= ~1000 tokens, leaving >1200 tokens of headroom in n_ctx=4096.
MAX_CHUNK_CHARS = 3000


def _split_oversized_block(block: str, max_chars: int) -> list[str]:
    """Split a single paragraph exceeding `max_chars` at line, sentence, or whitespace boundaries."""
    if len(block) <= max_chars:
        return [block]

    # First try splitting by single newlines
    lines = block.split("\n")
    pieces: list[str] = []
    buf: list[str] = []
    buf_len = 0

    def flush_buf() -> None:
        nonlocal buf, buf_len
        if buf:
            pieces.append("\n".join(buf))
            buf = []
            buf_len = 0

    for line in lines:
        if len(line) > max_chars:
            flush_buf()
            # Split long line by sentence boundaries or whitespace
            pos = 0
            while pos < len(line):
                if len(line) - pos <= max_chars:
                    pieces.append(line[pos:])
                    break
                window = line[pos : pos + max_chars]
                cut = -1
                for sep in (". ", "; ", ", ", " "):
                    idx = window.rfind(sep)
                    if idx > max_chars // 3:
                        cut = idx + len(sep)
                        break
                if cut <= 0:
                    cut = max_chars
                pieces.append(line[pos : pos + cut].rstrip())
                pos += cut
                while pos < len(line) and line[pos] == " ":
                    pos += 1
        else:
            added = len(line) + (1 if buf else 0)
            if buf and buf_len + added > max_chars:
                flush_buf()
            buf.append(line)
            buf_len += len(line) + (1 if len(buf) > 1 else 0)

    flush_buf()
    return [p for p in pieces if p]


def chunk_text(text: str, kind: str, max_chunk_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    """Split long documents by paragraph under `max_chunk_chars`; keep single requests unchunked."""
    if kind == "request" and len(text) <= 4000:
        return [text]
    if len(text) <= max_chunk_chars:
        return [text]

    raw_paragraphs = re.split(r"\n{2,}", text)
    atomic_blocks: list[str] = []
    for para in raw_paragraphs:
        if not para.strip():
            continue
        atomic_blocks.extend(_split_oversized_block(para, max_chunk_chars))

    chunks: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for blk in atomic_blocks:
        added = len(blk) + (2 if cur else 0)
        if cur and cur_len + added > max_chunk_chars:
            chunks.append("\n\n".join(cur))
            cur = [blk]
            cur_len = len(blk)
        else:
            cur.append(blk)
            cur_len += added
    if cur:
        chunks.append("\n\n".join(cur))
    return chunks if chunks else [text]


def join_chunks(cleaned_chunks: list[str]) -> str:
    """Rejoin cleaned chunks with paragraph breaks, omitting empty chunks."""
    non_empty = [c.strip() for c in cleaned_chunks if c and c.strip()]
    return "\n\n".join(non_empty)
