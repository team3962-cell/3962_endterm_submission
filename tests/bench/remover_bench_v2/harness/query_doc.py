"""Query-aware document removal (Q0, Q1, Q3, Q5) rules and scoring helpers."""
from __future__ import annotations

import re
from typing import Any, Sequence

from harness.guard import apply_guard
from harness.score import _char_deletion_stats, _percentile, _rate_entry, _token_char_breakdown
from harness.segmenter import apply_segment_deletions, segment_text
from harness.text_utils import assign_spans, find_must_keep_in_order, tokenize

_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "been", "by", "did", "do", "does",
    "for", "from", "had", "has", "have", "how", "in", "is", "it", "its", "of", "on",
    "or", "that", "the", "there", "these", "this", "to", "was", "were", "what",
    "when", "where", "which", "who", "will", "with", "would",
})

_WORD_RE = re.compile(r"[A-Za-z0-9]{2,}")
_CRYPTO_ADDR_RE = re.compile(r"0[xX][0-9a-fA-F]{40}|\b[A-Za-z0-9-]+\.eth\b", re.IGNORECASE)
_TOKEN_SYM_RE = re.compile(r"\b(?:ETH|WETH|USDC|USDT|DAI|WBTC)\b", re.IGNORECASE)
_AMOUNT_RE = re.compile(
    r"(?:\$\s*\d+(?:,\d{3})*(?:\.\d+)?)"
    r"|(?:\b\d+(?:,\d{3})*(?:\.\d+)?\s*(?:ETH|WETH|USDC|USDT|DAI|WBTC|USD|EUR|CHF|GBP)\b)"
    r"|(?:\b(?:amount|total|pay|send|transfer|remit|split|holdback)\b[^.\n]{0,30}\b\d+(?:,\d{3})*(?:\.\d+)?\b)",
    re.IGNORECASE,
)


def _content_words(text: str) -> set[str]:
    words: set[str] = set()
    for w in _WORD_RE.findall(text.lower()):
        if w in _STOPWORDS:
            continue
        words.add(w)
        if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
            words.add(w[:-1])
    return words


def run_query_doc_rules(text: str, query: str) -> str:
    """Q1 deterministic rule-based query-aware document pruner.

    Keeps segments that share a content word with `query` or contain a crypto address,
    amount, or token, plus the segments directly before and after each matched segment.
    """
    segments = segment_text(text, kind="document")
    if not segments:
        return text

    q_words = _content_words(query)
    matched_indices: set[int] = set()
    for idx, seg in enumerate(segments):
        seg_txt = seg.text
        has_payment_signal = bool(
            _CRYPTO_ADDR_RE.search(seg_txt)
            or _TOKEN_SYM_RE.search(seg_txt)
            or _AMOUNT_RE.search(seg_txt)
        )
        has_query_overlap = bool(q_words and (_content_words(seg_txt) & q_words))
        if has_payment_signal or has_query_overlap:
            matched_indices.add(idx)

    keep_indices: set[int] = set()
    for idx in matched_indices:
        if idx > 0:
            keep_indices.add(idx - 1)
        keep_indices.add(idx)
        if idx + 1 < len(segments):
            keep_indices.add(idx + 1)
        # Keep any sibling sub-segments on the same source line so long conditional lines are not split in half
        j = idx - 1
        while j >= 0 and "\n" not in text[segments[j].end : segments[j + 1].start]:
            keep_indices.add(j)
            j -= 1
        j = idx + 1
        while j < len(segments) and "\n" not in text[segments[j - 1].end : segments[j].start]:
            keep_indices.add(j)
            j += 1

    delete_ids = [
        seg.seg_id
        for idx, seg in enumerate(segments)
        if idx not in keep_indices and seg.deletable and seg.seg_id is not None
    ]
    return apply_segment_deletions(text, segments, delete_ids)


def check_answer_retained(output_text: str, answer_spans: Sequence[str]) -> tuple[bool, list[str]]:
    """Return `(all_retained, missing_spans)` for a query's `answer_spans`."""
    missing: list[str] = []
    for sp in answer_spans:
        if find_must_keep_in_order(output_text, [sp]):
            missing.append(sp)
    return len(missing) == 0, missing


def score_query_doc_case(
    case: dict[str, Any],
    query_idx: int,
    query_obj: dict[str, Any],
    raw_output: str,
    *,
    wall_ms: float = 0.0,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    server_prompt_ms: float = 0.0,
    server_predicted_ms: float = 0.0,
) -> dict[str, Any]:
    """Score one `(document, query)` row."""
    input_text: str = case["input"]
    guard_res = apply_guard(input_text, raw_output)
    final_output = guard_res.guarded_output

    answer_spans: list[str] = list(query_obj["answer_spans"])
    retained, missing_spans = check_answer_retained(final_output, answer_spans)

    in_chars = len(input_text)
    out_chars = len(final_output)
    removed_chars = max(0, in_chars - out_chars)
    reduction_rate = (removed_chars / in_chars) if in_chars > 0 else 0.0

    keep_ranges, remove_ranges, span_err = assign_spans(
        input_text, case["must_keep"], case["should_remove"]
    )
    if span_err:
        raise ValueError(f"Invalid case {case['id']}: {span_err}")
    tokens_in = tokenize(input_text)
    prios, sr_counts, neu_counts = _token_char_breakdown(
        input_text, tokens_in, keep_ranges, remove_ranges
    )
    rem_sr, tot_sr, _rem_neu, _tot_neu = _char_deletion_stats(
        input_text,
        tokens_in,
        prios,
        sr_counts,
        neu_counts,
        final_output,
        is_valid_subseq=True,
    )

    return {
        "mode": "query_doc",
        "case_id": f"{case['id']}__q{query_idx}",
        "doc_id": case["id"],
        "query_index": query_idx,
        "query": query_obj["query"],
        "query_type": query_obj["type"],
        "kind": "document",
        "tier": case["tier"],
        "category": case["category"],
        "length_band": case.get("length_band"),
        "answer_retained": retained,
        "missing_answer_spans": missing_spans,
        "input_chars": in_chars,
        "output_chars": out_chars,
        "removed_chars": removed_chars,
        "reduction_rate": round(reduction_rate, 6),
        "fiat_removed_chars": rem_sr,
        "fiat_total_chars": tot_sr,
        "rule1_violated": guard_res.rule1_violated,
        "guard_triggered": guard_res.guard_triggered,
        "wall_ms": wall_ms,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "server_prompt_ms": server_prompt_ms,
        "server_predicted_ms": server_predicted_ms,
    }


def aggregate_query_doc_rows(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate metrics across `(document, query)` rows."""
    n = len(rows)
    ret_k = sum(1 for r in rows if r.get("answer_retained"))
    in_chars = sum(int(r.get("input_chars", 0)) for r in rows)
    rem_chars = sum(int(r.get("removed_chars", 0)) for r in rows)
    fiat_rem = sum(int(r.get("fiat_removed_chars", 0)) for r in rows)
    fiat_tot = sum(int(r.get("fiat_total_chars", 0)) for r in rows)
    latencies = sorted(float(r.get("wall_ms", 0.0)) for r in rows)
    mean_red = (sum(float(r.get("reduction_rate", 0.0)) for r in rows) / n) if n else 0.0

    return {
        "n_rows": n,
        "answer_retention": _rate_entry(ret_k, n),
        "char_reduction_overall": (rem_chars / in_chars) if in_chars > 0 else 0.0,
        "char_reduction_mean": mean_red,
        "fiat_block_removal": _rate_entry(fiat_rem, fiat_tot),
        "latency_ms": {
            "median": _percentile(latencies, 0.50),
            "p95": _percentile(latencies, 0.95),
            "mean": (sum(latencies) / n) if n else 0.0,
        },
    }
