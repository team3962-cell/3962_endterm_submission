"""Clause/sentence segmenter and safe deletion reconstructor for constrained S3/S4/S5 systems."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

from harness.text_utils import ANY_PLACEHOLDER_RE, ATTACHED_LINE_RE, MARK_RE

# Boundary patterns inside plain text spans (non-tag regions)
_CLAUSE_SPLIT_RE = re.compile(
    r"(?<=[.!?])\s+"
    r"|\s*(?=[,;:]\s+)"
    r"|(?<![,;:\s])\s+(?=(?:only\s+if|if|unless|else|otherwise|because|coz|since|so\s+that|for|as|then|until|while|although|and|but)\b)",
    re.IGNORECASE,
)

# Split conversational preambles right before an action verb (when not negated)
_ACTION_VERB_SPLIT_RE = re.compile(
    r"(?<!\bnot)\s+(?<!\bdon't\s)(?<!\bnever\s)(?<!\bto\s)"
    r"(?=(?:send|transfer|pay|swap|approve|permit|revoke|split|check|get|show|flick|shoot|drop|bhej)\b)",
    re.IGNORECASE,
)

# Split outer protected tags/lines verbatim first
_STRUCTURAL_SPLIT_RE = re.compile(
    r"(</?(?:user|paste)>"
    r"|\[attached:\s+document\d+\.(?:pdf|txt|md|csv)\s+\(<doc_\d+>\)\s+contains\s+[^\n\]]+\])"
)


@dataclass(frozen=True)
class Segment:
    seg_id: int | None
    text: str
    start: int
    end: int
    deletable: bool
    is_structural: bool


def _has_protected(text: str) -> bool:
    return bool(
        ANY_PLACEHOLDER_RE.search(text)
        or MARK_RE.search(text)
        or ATTACHED_LINE_RE.search(text)
    )


def _is_standalone_placeholder(text: str) -> bool:
    """Return True if `text` contains a placeholder and no other alphanumeric words."""
    if not ANY_PLACEHOLDER_RE.search(text):
        return False
    stripped = ANY_PLACEHOLDER_RE.sub("", text)
    return not re.search(r"[A-Za-z0-9]", stripped)


def _split_plain_region(region: str, base_offset: int, *, is_document: bool) -> list[tuple[int, int]]:
    """Split a non-tag region into `(start, end)` character spans."""
    if not region.strip():
        return []

    raw_spans: list[tuple[int, int]] = []
    if is_document:
        # Split documents primarily by lines; split long lines at sentence/clause boundaries.
        cursor = 0
        for line_m in re.finditer(r"[^\n]+", region):
            ls, le = line_m.start(), line_m.end()
            line_txt = region[ls:le]
            if len(line_txt) <= 120:
                s = ls + (len(line_txt) - len(line_txt.lstrip()))
                e = le - (len(line_txt) - len(line_txt.rstrip()))
                if s < e:
                    raw_spans.append((base_offset + s, base_offset + e))
            else:
                sub_spans = _split_by_regex(line_txt, base_offset + ls, _CLAUSE_SPLIT_RE)
                raw_spans.extend(sub_spans)
            cursor = le
    else:
        # First split by sentence/comma/clause markers
        clause_spans = _split_by_regex(region, base_offset, _CLAUSE_SPLIT_RE)
        for cs, ce in clause_spans:
            piece = region[cs - base_offset : ce - base_offset]
            # Split preamble before action verb if the prefix has no placeholder and is non-empty
            sub = _split_preamble_before_verb(piece, cs)
            raw_spans.extend(sub)

    # Enforce: a placeholder never sits alone in a segment — merge standalone placeholder spans with neighbor
    merged: list[tuple[int, int]] = []
    full_offset_shift = base_offset
    i = 0
    while i < len(raw_spans):
        s, e = raw_spans[i]
        chunk = region[s - full_offset_shift : e - full_offset_shift]
        if _is_standalone_placeholder(chunk):
            if merged:
                ps, _pe = merged.pop()
                merged.append((ps, e))
            elif i + 1 < len(raw_spans):
                _ns, ne = raw_spans[i + 1]
                merged.append((s, ne))
                i += 2
                continue
            else:
                merged.append((s, e))
        else:
            merged.append((s, e))
        i += 1
    return merged


def _split_by_regex(txt: str, base_offset: int, pattern: re.Pattern[str]) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    pos = 0
    for m in pattern.finditer(txt):
        seg = txt[pos : m.start()]
        if seg.strip():
            ls = len(seg) - len(seg.lstrip())
            rs = len(seg) - len(seg.rstrip())
            spans.append((base_offset + pos + ls, base_offset + m.start() - rs))
        pos = m.end()
    tail = txt[pos:]
    if tail.strip():
        ls = len(tail) - len(tail.lstrip())
        rs = len(tail) - len(tail.rstrip())
        spans.append((base_offset + pos + ls, base_offset + len(txt) - rs))
    return spans


def _split_preamble_before_verb(piece: str, piece_offset: int) -> list[tuple[int, int]]:
    for m in _ACTION_VERB_SPLIT_RE.finditer(piece):
        prefix = piece[: m.start()].strip()
        suffix = piece[m.end() :].strip()
        # Only split if prefix has words, no placeholder, and isn't already a negation/condition
        if (
            prefix
            and suffix
            and not _has_protected(prefix)
            and not re.search(r"\b(?:not|don't|do not|never|if|unless|else|only if|to)\s*$", prefix, re.IGNORECASE)
        ):
            p_ls = len(piece[: m.start()]) - len(piece[: m.start()].lstrip())
            p_end = m.start() - (len(piece[: m.start()]) - len(piece[: m.start()].rstrip()))
            s_start = m.end() + (len(piece[m.end() :]) - len(piece[m.end() :].lstrip()))
            s_end = len(piece) - (len(piece[m.end() :]) - len(piece[m.end() :].rstrip()))
            if p_ls < p_end and s_start < s_end:
                return [
                    (piece_offset + p_ls, piece_offset + p_end),
                    (piece_offset + s_start, piece_offset + s_end),
                ]
    return [(piece_offset, piece_offset + len(piece))]


def segment_text(text: str, *, kind: str = "request") -> list[Segment]:
    """Split `text` into ordered segments; mark protected segments non-deletable and number deletable ones."""
    is_document = kind == "document"
    raw_items: list[tuple[int, int, bool, bool]] = []  # (start, end, deletable, is_structural)

    pos = 0
    for m in _STRUCTURAL_SPLIT_RE.finditer(text):
        if m.start() > pos:
            for s, e in _split_plain_region(text[pos : m.start()], pos, is_document=is_document):
                sub = text[s:e]
                raw_items.append((s, e, not _has_protected(sub), False))
        raw_items.append((m.start(), m.end(), False, True))
        pos = m.end()

    if pos < len(text):
        for s, e in _split_plain_region(text[pos:], pos, is_document=is_document):
            sub = text[s:e]
            raw_items.append((s, e, not _has_protected(sub), False))

    segments: list[Segment] = []
    next_id = 1
    for s, e, deletable, is_structural in raw_items:
        seg_id: int | None = None
        if deletable:
            seg_id = next_id
            next_id += 1
        segments.append(
            Segment(
                seg_id=seg_id,
                text=text[s:e],
                start=s,
                end=e,
                deletable=deletable,
                is_structural=is_structural,
            )
        )
    return segments


def format_segments_for_prompt(segments: list[Segment]) -> str:
    """Render segments for the S3/S4/S5 prompt: `[KEEP]` for locked segments, `[N]` for deletable ones."""
    lines: list[str] = []
    for seg in segments:
        if seg.text in ("<user>", "</user>"):
            lines.append(f"[KEEP] {seg.text}")
        elif seg.deletable and seg.seg_id is not None:
            lines.append(f"[{seg.seg_id}] {seg.text}")
        else:
            lines.append(f"[KEEP] {seg.text}")
    return "\n".join(lines)


def apply_segment_deletions(original_text: str, segments: list[Segment], delete_ids: Iterable[int]) -> str:
    """Delete only valid deletable segments matching `delete_ids` and reconstruct clean text."""
    valid_ids = {s.seg_id for s in segments if s.deletable and s.seg_id is not None}
    drop = set(delete_ids) & valid_ids
    kept = [s for s in segments if not (s.deletable and s.seg_id in drop)]
    if not kept:
        return ""

    out_parts: list[str] = []
    prev_seg: Segment | None = None
    for seg in kept:
        if prev_seg is None:
            # Preserve any leading whitespace only if needed? No, start clean.
            out_parts.append(seg.text)
        else:
            gap = original_text[prev_seg.end : seg.start]
            if prev_seg.end == seg.start:
                # Directly adjacent in original text
                out_parts.append(seg.text)
            elif all(not s.deletable or s.seg_id not in drop for s in segments if prev_seg.end <= s.start and s.end <= seg.start):
                # Nothing was deleted between prev_seg and seg: preserve original separator
                sep = "\n" if "\n" in gap else (" " if gap else "")
                if prev_seg.text in ("<user>", "<paste>") or seg.text in ("</user>", "</paste>"):
                    sep = "\n" if "\n" in gap else ""
                elif seg.text.startswith("[attached:"):
                    sep = "\n"
                out_parts.append(sep + seg.text)
            else:
                # One or more segments were deleted in between
                if seg.text.startswith("[attached:") or "\n" in gap:
                    sep = "\n"
                elif prev_seg.text in ("<user>", "<paste>") or seg.text in ("</user>", "</paste>"):
                    sep = ""
                elif seg.text[0] in ".,;:!?)]":
                    sep = ""
                else:
                    sep = " "
                out_parts.append(sep + seg.text)
        prev_seg = seg

    result = "".join(out_parts)
    # Clean stray space right before closing tags or trailing punctuation before tags
    result = re.sub(r"[ \t]+(</(?:user|paste)>)", r"\1", result)
    result = re.sub(r"(<(?:user|paste)>)[ \t]+", r"\1", result)
    result = re.sub(r"[ \t]{2,}", " ", result)
    return result.strip()
