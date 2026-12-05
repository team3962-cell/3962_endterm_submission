"""Shared text tokenization, protected-span matching, span alignment, and statistics helpers."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Iterable, Sequence

PLACEHOLDER_TYPES = (
    "crypto_address",
    "ens",
    "amount",
    "number",
    "currency",
    "url",
    "email",
    "phone",
    "name",
    "doc",
)

PLACEHOLDER_RE = re.compile(
    r"<(?:" + "|".join(PLACEHOLDER_TYPES) + r")_\d+>"
)
ANY_PLACEHOLDER_RE = re.compile(r"<[a-z]+(?:_[a-z]+)*_\d+>")
MARK_RE = re.compile(r"</?(?:user|paste)>")
ATTACHED_LINE_RE = re.compile(
    r"\[attached:\s+document\d+\.(?:pdf|txt|md|csv)\s+\(<doc_\d+>\)\s+contains\s+[^\n\]]+\]"
)
PROTECTED_ANY_RE = re.compile(
    r"</?(?:user|paste)>|<(?:"
    + "|".join(PLACEHOLDER_TYPES)
    + r")_\d+>|\[attached:\s+document\d+\.(?:pdf|txt|md|csv)\s+\(<doc_\d+>\)\s+contains\s+[^\n\]]+\]"
)

_TOKEN_RE = re.compile(
    r"</?(?:user|paste)>"
    r"|<[a-z]+(?:_[a-z]+)*_\d+>"
    r"|https?://[^\s<>\"'`]+(?<![.,;:!?])"
    r"|[A-Za-z0-9_.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+"
    r"|0[xX][0-9a-fA-F]{4,}"
    r"|\d+(?:,\d{3})*(?:\.\d+)?"
    r"|[A-Za-z0-9_]+(?:[.'\u2019-][A-Za-z0-9_]+)*"
    r"|\S"
)


@dataclass(frozen=True)
class Token:
    text: str
    start: int
    end: int


def tokenize(text: str) -> list[Token]:
    """Tokenize text into atomic tags/placeholders, words, numbers, and punctuation."""
    return [Token(m.group(0), m.start(), m.end()) for m in _TOKEN_RE.finditer(text)]


def token_texts(text: str) -> list[str]:
    """Return only the token strings for `text`."""
    return [t.text for t in tokenize(text)]


def normalize_ws(text: str) -> str:
    """Collapse whitespace runs to single spaces and strip ends."""
    return re.sub(r"\s+", " ", text).strip()


def extract_protected_sequence(text: str) -> dict[str, list[str]]:
    """Extract ordered placeholders, user/paste marks, and attached manifest lines."""
    placeholders = ANY_PLACEHOLDER_RE.findall(text)
    marks = MARK_RE.findall(text)
    attached_lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip().startswith("[attached:")
    ]
    return {
        "placeholders": placeholders,
        "marks": marks,
        "attached_lines": attached_lines,
    }


def is_subsequence(sub: Sequence[str], full: Sequence[str]) -> bool:
    """Return True iff `sub` is a subsequence of `full`."""
    it = iter(full)
    return all(tok in it for tok in sub)


def _find_all_occurrences(text: str, sub: str) -> list[tuple[int, int]]:
    starts: list[tuple[int, int]] = []
    pos = 0
    step = max(1, len(sub))
    while True:
        idx = text.find(sub, pos)
        if idx < 0:
            break
        starts.append((idx, idx + len(sub)))
        pos = idx + 1
    return starts


def _non_overlapping(span: tuple[int, int], used: Iterable[tuple[int, int]]) -> bool:
    s, e = span
    return all(e <= us or ue <= s for us, ue in used)


def assign_spans(
    text: str,
    must_keep: Sequence[str],
    should_remove: Sequence[str],
) -> tuple[list[tuple[int, int, str]], list[tuple[int, int, str]], str | None]:
    """Assign non-overlapping character ranges in `text` for every span in both lists.

    Returns `(keep_ranges, remove_ranges, error_message)`.
    """
    items: list[tuple[str, int, str]] = []
    for idx, s in enumerate(must_keep):
        if not isinstance(s, str) or not s:
            return [], [], f"must_keep[{idx}] must be a non-empty string"
        items.append(("keep", idx, s))
    for idx, s in enumerate(should_remove):
        if not isinstance(s, str) or not s:
            return [], [], f"should_remove[{idx}] must be a non-empty string"
        items.append(("remove", idx, s))

    candidates: list[list[tuple[int, int]]] = []
    for kind, idx, s in items:
        occs = _find_all_occurrences(text, s)
        if not occs:
            return [], [], f"{kind}[{idx}] {s!r} is not a substring of input"
        candidates.append(occs)

    # Order most-constrained items first (fewest occurrences) while keeping determinism.
    order = sorted(range(len(items)), key=lambda i: (len(candidates[i]), i))
    assigned: list[tuple[int, int] | None] = [None] * len(items)
    used: list[tuple[int, int]] = []

    steps = 0
    max_steps = 50_000

    def backtrack(pos: int) -> bool:
        nonlocal steps
        if pos == len(order):
            return True
        steps += 1
        if steps > max_steps:
            return False
        item_idx = order[pos]
        # Prefer placements ordered after the previous item of the same kind when possible.
        for span in candidates[item_idx]:
            if _non_overlapping(span, used):
                used.append(span)
                assigned[item_idx] = span
                if backtrack(pos + 1):
                    return True
                assigned[item_idx] = None
                used.pop()
        return False

    if not backtrack(0):
        return (
            [],
            [],
            "spans in must_keep and should_remove cannot be placed without overlap",
        )

    keep_ranges: list[tuple[int, int, str]] = []
    remove_ranges: list[tuple[int, int, str]] = []
    for i, (kind, _idx, s) in enumerate(items):
        span = assigned[i]
        assert span is not None
        if kind == "keep":
            keep_ranges.append((span[0], span[1], s))
        else:
            remove_ranges.append((span[0], span[1], s))

    keep_ranges.sort()
    remove_ranges.sort()
    return keep_ranges, remove_ranges, None


def find_must_keep_in_order(output: str, must_keep: Sequence[str]) -> list[str]:
    """Return list of `must_keep` spans missing or altered in `output` (whitespace-normalized).

    Preserves word boundaries at alphanumeric boundaries so `"to"` does not match inside `"tomorrow"`.
    """
    norm_out = normalize_ws(output)
    missing: list[str] = []
    cursor = 0
    for span in must_keep:
        norm_span = normalize_ws(span)
        if not norm_span:
            continue
        need_left_wb = norm_span[0].isalnum() or norm_span[0] == "_"
        need_right_wb = norm_span[-1].isalnum() or norm_span[-1] == "_"
        search_pos = cursor
        matched_end: int | None = None
        while True:
            idx = norm_out.find(norm_span, search_pos)
            if idx < 0:
                break
            end = idx + len(norm_span)
            left_ok = (not need_left_wb) or idx == 0 or not (norm_out[idx - 1].isalnum() or norm_out[idx - 1] == "_")
            right_ok = (not need_right_wb) or end == len(norm_out) or not (norm_out[end].isalnum() or norm_out[end] == "_")
            if left_ok and right_ok:
                matched_end = end
                break
            search_pos = idx + 1
        if matched_end is None:
            missing.append(span)
        else:
            cursor = matched_end
    return missing


def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """Return 95% Wilson score confidence interval `(low, high)` for `k / n`."""
    if n <= 0:
        return 0.0, 0.0
    p = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p)) / n + z2 / (4.0 * n * n))) / denom
    return max(0.0, center - half), min(1.0, center + half)
