"""Scorer for remover outputs (raw and after-guard metrics + 95% Wilson intervals)."""
from __future__ import annotations

import bisect
import difflib
from dataclasses import asdict, dataclass
from typing import Any, Sequence

from harness.guard import apply_guard
from harness.text_utils import (
    Token,
    assign_spans,
    find_must_keep_in_order,
    is_subsequence,
    tokenize,
    wilson_ci,
)


@dataclass
class CaseScore:
    case_id: str
    kind: str
    tier: str
    category: str
    length_band: str | None
    harmful_deletion: bool
    missing_must_keep: list[str]
    rule1_violated: bool
    rule2_violated: bool
    guard_triggered: bool
    removed_sr_chars: int
    total_sr_chars: int
    removed_neu_chars: int
    total_neu_chars: int
    after_guard_harmful_deletion: bool
    after_guard_removed_sr_chars: int
    after_guard_total_sr_chars: int
    after_guard_removed_neu_chars: int
    after_guard_total_neu_chars: int
    wall_ms: float
    prompt_tokens: int
    completion_tokens: int
    server_prompt_ms: float = 0.0
    server_predicted_ms: float = 0.0


def _token_char_breakdown(
    text: str,
    tokens: list[Token],
    keep_ranges: list[tuple[int, int, str]],
    remove_ranges: list[tuple[int, int, str]],
) -> tuple[list[int], list[int], list[int]]:
    """For each token, compute priority (2=keep, 1=neutral, 0=should_remove), sr_chars, and neu_chars."""
    n = len(text)
    char_label = [1] * n  # 1 = neutral
    for rs, re_, _ in remove_ranges:
        for i in range(rs, re_):
            char_label[i] = 0
    for ks, ke, _ in keep_ranges:
        for i in range(ks, ke):
            char_label[i] = 2

    prios: list[int] = []
    sr_counts: list[int] = []
    neu_counts: list[int] = []
    for tok in tokens:
        sr_c = 0
        neu_c = 0
        keep_c = 0
        for i in range(tok.start, tok.end):
            if text[i].isspace():
                continue
            lbl = char_label[i]
            if lbl == 0:
                sr_c += 1
            elif lbl == 1:
                neu_c += 1
            else:
                keep_c += 1
        if keep_c > 0:
            prio = 2
        elif neu_c > 0:
            prio = 1
        else:
            prio = 0
        prios.append(prio)
        sr_counts.append(sr_c)
        neu_counts.append(neu_c)
    return prios, sr_counts, neu_counts


def _match_subsequence_with_priority(
    in_strs: list[str],
    out_strs: list[str],
    prios: list[int],
) -> set[int]:
    """Match `out_strs` as a subsequence of `in_strs`, preferring higher-priority input tokens."""
    if not out_strs:
        return set()
    m = len(out_strs)
    n = len(in_strs)
    latest = [0] * m
    pos = n - 1
    for j in range(m - 1, -1, -1):
        target = out_strs[j]
        while pos >= 0 and in_strs[pos] != target:
            pos -= 1
        if pos < 0:
            return set()
        latest[j] = pos
        pos -= 1

    positions_by_tok: dict[str, list[int]] = {}
    for idx, s in enumerate(in_strs):
        positions_by_tok.setdefault(s, []).append(idx)

    matched: set[int] = set()
    prev = -1
    for j, target in enumerate(out_strs):
        occ_list = positions_by_tok[target]
        lo = bisect.bisect_right(occ_list, prev)
        hi = bisect.bisect_right(occ_list, latest[j])
        best_idx = occ_list[lo]
        best_prio = prios[best_idx]
        if best_prio < 2 and hi - lo > 1:
            for k in range(lo + 1, hi):
                cand = occ_list[k]
                p = prios[cand]
                if p > best_prio:
                    best_prio = p
                    best_idx = cand
                    if best_prio == 2:
                        break
        matched.add(best_idx)
        prev = best_idx
    return matched


def _match_general_alignment(in_strs: list[str], out_strs: list[str]) -> set[int]:
    """Fast token alignment when `out_strs` is not a strict subsequence of `in_strs`."""
    sm = difflib.SequenceMatcher(None, in_strs, out_strs, autojunk=False)
    matched: set[int] = set()
    for block in sm.get_matching_blocks():
        for offset in range(block.size):
            matched.add(block.a + offset)
    return matched


def _char_deletion_stats(
    input_text: str,
    tokens_in: list[Token],
    prios: list[int],
    sr_counts: list[int],
    neu_counts: list[int],
    output_text: str,
    *,
    is_valid_subseq: bool,
) -> tuple[int, int, int, int]:
    in_strs = [t.text for t in tokens_in]
    out_strs = [t.text for t in tokenize(output_text)]
    if is_valid_subseq:
        matched = _match_subsequence_with_priority(in_strs, out_strs, prios)
    else:
        matched = _match_general_alignment(in_strs, out_strs)

    total_sr = sum(sr_counts)
    total_neu = sum(neu_counts)
    removed_sr = sum(sr_counts[i] for i in range(len(tokens_in)) if i not in matched)
    removed_neu = sum(neu_counts[i] for i in range(len(tokens_in)) if i not in matched)
    return removed_sr, total_sr, removed_neu, total_neu


def score_case(
    case: dict[str, Any],
    raw_output: str,
    *,
    wall_ms: float = 0.0,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    server_prompt_ms: float = 0.0,
    server_predicted_ms: float = 0.0,
) -> CaseScore:
    """Score a single case output before and after the product guard."""
    input_text: str = case["input"]
    keep_ranges, remove_ranges, span_err = assign_spans(
        input_text, case["must_keep"], case["should_remove"]
    )
    if span_err:
        raise ValueError(f"Invalid case {case['id']}: {span_err}")

    ordered_must_keep = [s for _, _, s in keep_ranges]
    tokens_in = tokenize(input_text)
    prios, sr_counts, neu_counts = _token_char_breakdown(
        input_text, tokens_in, keep_ranges, remove_ranges
    )

    guard_res = apply_guard(input_text, raw_output)

    # Raw (pre-guard) metrics
    missing_raw = find_must_keep_in_order(raw_output, ordered_must_keep)
    harmful_raw = len(missing_raw) > 0
    rem_sr, tot_sr, rem_neu, tot_neu = _char_deletion_stats(
        input_text,
        tokens_in,
        prios,
        sr_counts,
        neu_counts,
        raw_output,
        is_valid_subseq=not guard_res.rule1_violated,
    )

    # After-guard metrics (discarded output counts as: nothing harmful deleted, nothing removed)
    if guard_res.guard_triggered:
        harmful_after = False
        ag_rem_sr = 0
        ag_rem_neu = 0
    else:
        harmful_after = harmful_raw
        ag_rem_sr = rem_sr
        ag_rem_neu = rem_neu

    return CaseScore(
        case_id=case["id"],
        kind=case["kind"],
        tier=case["tier"],
        category=case["category"],
        length_band=case.get("length_band"),
        harmful_deletion=harmful_raw,
        missing_must_keep=missing_raw,
        rule1_violated=guard_res.rule1_violated,
        rule2_violated=guard_res.rule2_violated,
        guard_triggered=guard_res.guard_triggered,
        removed_sr_chars=rem_sr,
        total_sr_chars=tot_sr,
        removed_neu_chars=rem_neu,
        total_neu_chars=tot_neu,
        after_guard_harmful_deletion=harmful_after,
        after_guard_removed_sr_chars=ag_rem_sr,
        after_guard_total_sr_chars=tot_sr,
        after_guard_removed_neu_chars=ag_rem_neu,
        after_guard_total_neu_chars=tot_neu,
        wall_ms=wall_ms,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        server_prompt_ms=server_prompt_ms,
        server_predicted_ms=server_predicted_ms,
    )


def _rate_entry(k: int, n: int) -> dict[str, Any]:
    rate = (k / n) if n > 0 else 0.0
    lo, hi = wilson_ci(k, n)
    return {"k": k, "n": n, "rate": rate, "ci_low": lo, "ci_high": hi}


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    idx = (len(sorted_vals) - 1) * pct
    lo = int(idx)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = idx - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def aggregate_scores(scores: Sequence[CaseScore]) -> dict[str, Any]:
    """Compute counts, rates, 95% Wilson CIs, and latency/token summaries over a slice of CaseScore."""
    n = len(scores)
    harmful_k = sum(1 for s in scores if s.harmful_deletion)
    r1_k = sum(1 for s in scores if s.rule1_violated)
    r2_k = sum(1 for s in scores if s.rule2_violated)
    guard_k = sum(1 for s in scores if s.guard_triggered)
    ag_harmful_k = sum(1 for s in scores if s.after_guard_harmful_deletion)

    rem_sr = sum(s.removed_sr_chars for s in scores)
    tot_sr = sum(s.total_sr_chars for s in scores)
    rem_neu = sum(s.removed_neu_chars for s in scores)
    tot_neu = sum(s.total_neu_chars for s in scores)

    ag_rem_sr = sum(s.after_guard_removed_sr_chars for s in scores)
    ag_rem_neu = sum(s.after_guard_removed_neu_chars for s in scores)

    latencies = sorted(s.wall_ms for s in scores)
    in_toks = [s.prompt_tokens for s in scores]
    out_toks = [s.completion_tokens for s in scores]
    srv_p_ms = sorted(s.server_prompt_ms for s in scores if (s.server_prompt_ms + s.server_predicted_ms) > 0)
    srv_g_ms = sorted(s.server_predicted_ms for s in scores if (s.server_prompt_ms + s.server_predicted_ms) > 0)

    return {
        "n_cases": n,
        "harmful_deletion_rate": _rate_entry(harmful_k, n),
        "addition_or_rewrite_rate": _rate_entry(r1_k, n),
        "protected_token_violation_rate": _rate_entry(r2_k, n),
        "removal_recall": _rate_entry(rem_sr, tot_sr),
        "neutral_over_deletion": _rate_entry(rem_neu, tot_neu),
        "guard_fallback_rate": _rate_entry(guard_k, n),
        "after_guard_harmful_deletion_rate": _rate_entry(ag_harmful_k, n),
        "after_guard_removal_recall": _rate_entry(ag_rem_sr, tot_sr),
        "after_guard_neutral_over_deletion": _rate_entry(ag_rem_neu, tot_neu),
        "latency_ms": {
            "median": _percentile(latencies, 0.50),
            "p95": _percentile(latencies, 0.95),
            "mean": (sum(latencies) / n) if n else 0.0,
        },
        "server_timings_ms": {
            "available": bool(srv_p_ms),
            "prompt_median": _percentile(srv_p_ms, 0.50),
            "predicted_median": _percentile(srv_g_ms, 0.50),
        },
        "tokens": {
            "mean_input": (sum(in_toks) / n) if n else 0.0,
            "mean_output": (sum(out_toks) / n) if n else 0.0,
            "total_input": sum(in_toks),
            "total_output": sum(out_toks),
        },
    }


def case_score_to_dict(cs: CaseScore) -> dict[str, Any]:
    return asdict(cs)
