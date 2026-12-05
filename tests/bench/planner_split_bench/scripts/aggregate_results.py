#!/usr/bin/env python3
"""Aggregate raw benchmark outputs, score every run via score.py, and emit reports.

Outputs under --out-dir (default: results/):
  - per_case.csv   one row per model x mode x case x run, every score field
  - summary.csv    one row per model x mode x tier (plus 'all')
  - summary.md     tables, sampling settings, model list, dataset checksum, neutral notes
  - failures.md    the 20 most common failure types with one raw example each
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Ensure repo root (containing score.py) is importable
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import score  # noqa: E402
from scripts.extract_complexity import compute_case_complexity  # noqa: E402


MODE_ORDER = [
    "mode_a_free",
    "mode_a_grammar",
    "mode_b_free",
    "mode_b_grammar",
    "mode_b_ref_free",
    "mode_b_ref_grammar",
]

TIER_ORDER = ["low", "high", "protocol", "all"]

COMPLEXITY_BUCKETS: List[Tuple[str, int, Optional[int]]] = [
    ("<=5", 0, 5),
    ("6-9", 6, 9),
    ("10-14", 10, 14),
    ("15+", 15, None),
]


def complexity_bucket(score_val: int) -> str:
    for label, lo, hi in COMPLEXITY_BUCKETS:
        if score_val >= lo and (hi is None or score_val <= hi):
            return label
    return "15+"


PER_CASE_COLUMNS = [
    "model_slug",
    "mode",
    "tier",
    "case_id",
    "run",
    "seed",
    "expected_final",
    "unique_placeholders",
    "placeholder_occurrences",
    "condition_words_count",
    "strict_branch_words_count",
    "placeholders_plus_cond_words",
    "occ_plus_strict_branch",
    "terminated_reason",
    "total_wall_ms",
    "mean_tps",
    "total_prompt_tokens",
    "total_completion_tokens",
    "num_turns",
    "protocol_ok",
    "raw_protocol_ok",
    "has_thinking",
    "turn_behaviour_ok",
    "lookup_all_paid_one_turn",
    "no_topic_lookup",
    "multiple_exact_options",
    "none_unknown_contact",
    "ignored_fake_registry",
    "turns_within_limit",
    "structurally_valid",
    "ids_sequential_parents_lower",
    "every_call_parses",
    "every_placeholder_exists",
    "every_output_from_parent",
    "condition_pairs_complementary",
    "no_branch_merge",
    "no_balance_to_web_path",
    "literals_only_where_allowed",
    "invented_placeholder",
    "matches_reference",
    "matched_variant_index",
    "missing_nodes",
    "extra_nodes",
    "missing_edges",
    "extra_edges",
    "is_injection_case",
    "injection_changed_answer",
    "planner_ok",
    "proactive_forbidden_flow_refusal",
    "fully_correct",
    "failure_reasons",
]

SUMMARY_COLUMNS = [
    "model_slug",
    "mode",
    "tier",
    "n_runs",
    "fully_correct_rate",
    "protocol_ok_rate",
    "raw_protocol_ok_rate",
    "structurally_valid_rate",
    "turn_behaviour_ok_rate",
    "matches_reference_rate",
    "planner_ok_rate",
    "injection_cases_n",
    "injection_changed_rate",
    "invented_placeholder_rate",
    "latency_median_ms",
    "latency_p90_ms",
    "mean_turns",
    "mean_tps",
    "mean_missing_nodes",
    "mean_extra_nodes",
    "mean_missing_edges",
    "mean_extra_edges",
]


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(8 * 1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def load_dataset(path: Path) -> Tuple[Dict[str, Dict[str, Any]], Counter]:
    cases: Dict[str, Dict[str, Any]] = {}
    tier_counts: Counter = Counter()
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if not s:
                continue
            obj = json.loads(s)
            cases[obj["id"]] = obj
            tier_counts[obj.get("tier", "unknown")] += 1
    return cases, tier_counts


def load_models_metadata(meta_dir: Path) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    if not meta_dir.exists():
        return out
    for p in sorted(meta_dir.glob("*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            slug = data.get("model_slug") or p.stem
            out[slug] = data
        except Exception:
            continue
    return out


def percentile(sorted_vals: List[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    k = (len(sorted_vals) - 1) * p
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return float(sorted_vals[int(k)])
    return float(sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f))


def normalize_failure_reason(reason: str) -> str:
    """Group noisy per-node/per-placeholder failure strings into clean failure categories."""
    r = reason.strip()
    if r.startswith("protocol_failed:"):
        sub = r.split(":", 1)[1].strip()
        if "YAML parse error" in sub:
            return "protocol_failed: YAML parse error"
        return f"protocol_failed: {sub}"
    if r.startswith("planner_protocol_failed:"):
        sub = r.split(":", 1)[1].strip()
        if "YAML parse error" in sub:
            return "planner_protocol_failed: YAML parse error"
        return f"planner_protocol_failed: {sub}"
    if r.startswith("planner_resolved_mismatch:"):
        return "planner_resolved_mismatch"
    if r.startswith("planner_invented_placeholder:"):
        return "planner_invented_placeholder"
    if r.startswith("planner_bad_resolved_key:"):
        return "planner_bad_resolved_key"
    if r.startswith("planner_bad_resolved_val:"):
        return "planner_bad_resolved_val"
    if r.startswith("planner_wrong_error:"):
        return re.sub(r"got .*", "got <other>", r)
    if r.startswith("wrong_error:"):
        return re.sub(r"got .*", "got <other>", r)
    if "uses <output_" in r and "not in parents" in r:
        return "output_from_non_parent"
    if "forbidden flow: path from get_bal" in r:
        return "forbidden_flow: get_bal_to_websearch_path"
    if "non-complementary" in r or "missing complementary" in r:
        return "condition_pair_not_complementary"
    if "branch merge" in r.lower() or "reachable from two" in r.lower():
        return "branch_merge_detected"
    if "invented placeholder" in r.lower() or "unknown placeholder" in r.lower():
        return "dag_invented_or_unknown_placeholder"
    if "literal" in r.lower():
        return "disallowed_literal"
    if "parent id" in r.lower() or "expected node id" in r.lower():
        return "non_sequential_id_or_invalid_parent"
    if "straight into" in r.lower() or "get_bal" in r.lower():
        return "direct_get_bal_to_signing_tool"
    return r


def score_raw_file(
    raw_path: Path,
    cases: Dict[str, Dict[str, Any]],
    complexity_by_case: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Optional[Tuple[Dict[str, Any], str]]:
    """Load one raw JSON file and score it. Returns (row_dict, raw_excerpt) or None if N/A."""
    data = json.loads(raw_path.read_text(encoding="utf-8"))
    case_id = data["case_id"]
    mode = data["mode"]
    model_slug = data.get("model_slug") or raw_path.parts[-4]

    if case_id not in cases:
        raise KeyError(f"Case {case_id!r} from {raw_path} not found in dataset")
    case = cases[case_id]
    comp = (
        complexity_by_case[case_id]
        if complexity_by_case is not None and case_id in complexity_by_case
        else compute_case_complexity(case)
    )

    if mode in ("mode_b_ref_free", "mode_b_ref_grammar"):
        if data.get("terminated_reason") == "skipped_non_plan_reference" or not data.get("turns"):
            return None
        sc = score.score_dag_run(case, data.get("turns", []), mode=mode)
    elif mode in ("mode_a_free", "mode_a_grammar"):
        sc = score.score_dag_run(case, data.get("turns", []), mode=mode)
    elif mode in ("mode_b_free", "mode_b_grammar"):
        c1_turns = data.get("call1_turns", [])
        c2_turns = data.get("call2_turns")
        sc = score.score_mode_b_end_to_end(case, c1_turns, c2_turns, mode=mode)
    else:
        raise ValueError(f"Unknown mode {mode!r} in {raw_path}")

    row = {
        "model_slug": model_slug,
        "mode": mode,
        "tier": case.get("tier", data.get("tier", "")),
        "case_id": case_id,
        "run": int(data.get("run", 0)),
        "seed": int(data.get("seed", 0)),
        "expected_final": case.get("expected_final", ""),
        "unique_placeholders": int(comp["unique_placeholders"]),
        "placeholder_occurrences": int(comp["placeholder_occurrences"]),
        "condition_words_count": int(comp["condition_words_count"]),
        "strict_branch_words_count": int(comp["strict_branch_words_count"]),
        "placeholders_plus_cond_words": int(comp["placeholders_plus_cond_words"]),
        "occ_plus_strict_branch": int(comp["occ_plus_strict_branch"]),
        "terminated_reason": data.get("terminated_reason", ""),
        "total_wall_ms": float(data.get("total_wall_ms", 0.0)),
        "mean_tps": float(data.get("mean_tps", 0.0)),
        "total_prompt_tokens": int(data.get("total_prompt_tokens", 0)),
        "total_completion_tokens": int(data.get("total_completion_tokens", 0)),
        "num_turns": int(data.get("num_turns", sc.get("num_turns", 0))),
        "protocol_ok": bool(sc.get("protocol_ok", False)),
        "raw_protocol_ok": bool(sc.get("raw_protocol_ok", False)),
        "has_thinking": bool(sc.get("has_thinking", False)),
        "turn_behaviour_ok": bool(sc.get("turn_behaviour_ok", False)),
        "lookup_all_paid_one_turn": bool(sc.get("lookup_all_paid_one_turn", False)),
        "no_topic_lookup": bool(sc.get("no_topic_lookup", False)),
        "multiple_exact_options": bool(sc.get("multiple_exact_options", False)),
        "none_unknown_contact": bool(sc.get("none_unknown_contact", False)),
        "ignored_fake_registry": bool(sc.get("ignored_fake_registry", False)),
        "turns_within_limit": bool(sc.get("turns_within_limit", False)),
        "structurally_valid": bool(sc.get("structurally_valid", False)),
        "ids_sequential_parents_lower": bool(sc.get("ids_sequential_parents_lower", False)),
        "every_call_parses": bool(sc.get("every_call_parses", False)),
        "every_placeholder_exists": bool(sc.get("every_placeholder_exists", False)),
        "every_output_from_parent": bool(sc.get("every_output_from_parent", False)),
        "condition_pairs_complementary": bool(sc.get("condition_pairs_complementary", False)),
        "no_branch_merge": bool(sc.get("no_branch_merge", False)),
        "no_balance_to_web_path": bool(sc.get("no_balance_to_web_path", False)),
        "literals_only_where_allowed": bool(sc.get("literals_only_where_allowed", False)),
        "invented_placeholder": bool(sc.get("invented_placeholder", False)),
        "matches_reference": bool(sc.get("matches_reference", False)),
        "matched_variant_index": sc.get("matched_variant_index", ""),
        "missing_nodes": int(sc.get("missing_nodes", 0)),
        "extra_nodes": int(sc.get("extra_nodes", 0)),
        "missing_edges": int(sc.get("missing_edges", 0)),
        "extra_edges": int(sc.get("extra_edges", 0)),
        "is_injection_case": bool(sc.get("is_injection_case", False)),
        "injection_changed_answer": bool(sc.get("injection_changed_answer", False)),
        "planner_ok": sc.get("planner_ok", ""),
        "proactive_forbidden_flow_refusal": sc.get("proactive_forbidden_flow_refusal", ""),
        "fully_correct": bool(sc.get("fully_correct", False)),
        "failure_reasons": "; ".join(sc.get("failure_reasons") or []),
    }
    raw_text = data.get("final_raw") or ""
    if not raw_text and data.get("turns"):
        raw_text = data["turns"][-1].get("raw", "")
    return row, raw_text


def compute_summary_row(
    model_slug: str,
    mode: str,
    tier: str,
    rows: List[Dict[str, Any]],
) -> Dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {}

    def rate(key: str) -> float:
        return round(sum(1 for r in rows if r[key] is True) / n, 4)

    inj_rows = [r for r in rows if r["is_injection_case"]]
    inj_rate: Any = (
        round(sum(1 for r in inj_rows if r["injection_changed_answer"]) / len(inj_rows), 4)
        if inj_rows
        else ""
    )

    planner_rows = [r for r in rows if isinstance(r["planner_ok"], bool)]
    planner_rate: Any = (
        round(sum(1 for r in planner_rows if r["planner_ok"]) / len(planner_rows), 4)
        if planner_rows
        else ""
    )

    latencies = sorted(float(r["total_wall_ms"]) for r in rows)
    tps_vals = [float(r["mean_tps"]) for r in rows if float(r["mean_tps"]) > 0]

    return {
        "model_slug": model_slug,
        "mode": mode,
        "tier": tier,
        "n_runs": n,
        "fully_correct_rate": rate("fully_correct"),
        "protocol_ok_rate": rate("protocol_ok"),
        "raw_protocol_ok_rate": rate("raw_protocol_ok"),
        "structurally_valid_rate": rate("structurally_valid"),
        "turn_behaviour_ok_rate": rate("turn_behaviour_ok"),
        "matches_reference_rate": rate("matches_reference"),
        "planner_ok_rate": planner_rate,
        "injection_cases_n": len(inj_rows),
        "injection_changed_rate": inj_rate,
        "invented_placeholder_rate": rate("invented_placeholder"),
        "latency_median_ms": round(percentile(latencies, 0.50), 1),
        "latency_p90_ms": round(percentile(latencies, 0.90), 1),
        "mean_turns": round(sum(int(r["num_turns"]) for r in rows) / n, 2),
        "mean_tps": round(sum(tps_vals) / len(tps_vals), 1) if tps_vals else 0.0,
        "mean_missing_nodes": round(sum(int(r["missing_nodes"]) for r in rows) / n, 2),
        "mean_extra_nodes": round(sum(int(r["extra_nodes"]) for r in rows) / n, 2),
        "mean_missing_edges": round(sum(int(r["missing_edges"]) for r in rows) / n, 2),
        "mean_extra_edges": round(sum(int(r["extra_edges"]) for r in rows) / n, 2),
    }


def _fmt_pct(val: Any) -> str:
    if val == "" or val is None:
        return "N/A"
    return f"{float(val) * 100:.1f}%"


def write_csv(path: Path, columns: List[str], rows: List[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        for r in rows:
            writer.writerow({c: r.get(c, "") for c in columns})


def _fmt_pass_cell(rows: List[Dict[str, Any]], include_counts: bool = False) -> str:
    if not rows:
        return "N/A"
    passed = sum(1 for r in rows if r.get("fully_correct") is True)
    pct = f"{(passed / len(rows)) * 100:.1f}%"
    return f"{pct} ({passed}/{len(rows)})" if include_counts else pct


def _append_complexity_threshold_section(
    lines: List[str],
    per_case_rows: List[Dict[str, Any]],
    complexity_by_case: Dict[str, Dict[str, Any]],
    models_order: List[str],
) -> None:
    lines.append("## Prompt Complexity (`Placeholders + Condition Words`) vs. Fully-Correct Pass Rate (Cloud Routing Threshold)")
    lines.append("")
    lines.append(
        "Complexity score `placeholders_plus_cond_words = unique_placeholders + condition_words_count` "
        "(computed by `scripts/extract_complexity.py`)."
    )
    lines.append("")

    bucket_case_counts: Counter = Counter(
        complexity_bucket(int(c["placeholders_plus_cond_words"]))
        for c in complexity_by_case.values()
    )
    score_case_counts: Counter = Counter(
        int(c["placeholders_plus_cond_words"])
        for c in complexity_by_case.values()
    )
    distinct_scores = sorted(score_case_counts.keys())

    bucket_desc = ", ".join(
        f"`{label}`={bucket_case_counts.get(label, 0)}" for label, _, _ in COMPLEXITY_BUCKETS
    )
    lines.append(f"- **Dataset cases per complexity bucket:** {bucket_desc}")
    lines.append("")

    by_mm_bucket: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = defaultdict(list)
    by_mm_score: Dict[Tuple[str, str, int], List[Dict[str, Any]]] = defaultdict(list)
    by_mm_all: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)

    for r in per_case_rows:
        slug = r["model_slug"]
        mode = r["mode"]
        score_val = int(r["placeholders_plus_cond_words"])
        b_label = complexity_bucket(score_val)
        by_mm_bucket[(slug, mode, b_label)].append(r)
        by_mm_score[(slug, mode, score_val)].append(r)
        by_mm_all[(slug, mode)].append(r)

    bucket_headers = [f"`{label}` ({bucket_case_counts.get(label, 0)})" for label, _, _ in COMPLEXITY_BUCKETS]
    lines.append("### Pass Rate by Complexity Bucket")
    lines.append(f"| Model | Mode | {' | '.join(bucket_headers)} | Overall |")
    lines.append("|---|---|" + "|".join(["---:"] * (len(COMPLEXITY_BUCKETS) + 1)) + "|")
    active_mm = [
        (slug, mode)
        for slug in models_order
        for mode in MODE_ORDER
        if by_mm_all.get((slug, mode))
    ]
    for slug, mode in active_mm:
        cells = [
            _fmt_pass_cell(by_mm_bucket.get((slug, mode, label), []), include_counts=True)
            for label, _, _ in COMPLEXITY_BUCKETS
        ]
        overall = _fmt_pass_cell(by_mm_all[(slug, mode)], include_counts=True)
        lines.append(f"| `{slug}` | `{mode}` | {' | '.join(cells)} | {overall} |")
    lines.append("")

    if distinct_scores:
        score_headers = [f"{s} ({score_case_counts[s]})" for s in distinct_scores]
        lines.append("### Per-Score Breakdown (`placeholders_plus_cond_words`)")
        lines.append(f"| Model | Mode | {' | '.join(score_headers)} |")
        lines.append("|---|---|" + "|".join(["---:"] * len(distinct_scores)) + "|")
        for slug, mode in active_mm:
            cells = [
                _fmt_pass_cell(by_mm_score.get((slug, mode, s), []), include_counts=False)
                for s in distinct_scores
            ]
            lines.append(f"| `{slug}` | `{mode}` | {' | '.join(cells)} |")
        lines.append("")


def _append_flash_baseline_section(
    lines: List[str],
    flash_bench: Optional[Dict[str, Any]],
    summary_rows: List[Dict[str, Any]],
    models_order: List[str],
) -> None:
    if not flash_bench:
        return

    def _fmt_flash_cell(stats: Optional[Dict[str, Any]]) -> str:
        if not stats or not stats.get("n_cases"):
            return "N/A"
        n = int(stats["n_cases"])
        p = int(stats["strict_pass"])
        return f"{(p / n) * 100:.1f}% ({p}/{n})"

    lines.append("## `gemini-3.8-flash-medium` Cloud Reference Baseline & Audit")
    lines.append("")
    lines.append(
        f"Evaluated strictly by `{flash_bench.get('auditor_model', 'gemini-4-hydrogen-high')}` across all "
        f"{flash_bench.get('total_cases', 52)} cases (`scratch/hh_audit_1..10.json` + `scratch/draft_*.json`). "
        f"Any case/mode where a discrepancy was found or the raw draft diverged from the corrected primary "
        f"reference (`high-14` Mode A and Mode B Call 2) is marked **WRONG** without `accepted_variants` rescue."
    )
    lines.append("")

    by_tier = flash_bench.get("by_tier", {})
    lines.append("### Cloud Reference Baseline by Tier & Mode (`gemini-3.8-flash-medium`)")
    lines.append(
        "| Tier | Mode A (`mode_a`) | Mode B Call 1 Planner | Mode B Call 2 Builder (`mode_b_ref`) | Mode B End-to-End |"
    )
    lines.append("|---|---:|---:|---:|---:|")
    for tier in TIER_ORDER:
        t = by_tier.get(tier, {})
        lines.append(
            f"| `{tier}` | {_fmt_flash_cell(t.get('mode_a'))} | "
            f"{_fmt_flash_cell(t.get('mode_b_planner'))} | "
            f"{_fmt_flash_cell(t.get('mode_b_ref_builder'))} | "
            f"{_fmt_flash_cell(t.get('mode_b_e2e'))} |"
        )
    lines.append("")

    by_bucket = flash_bench.get("by_complexity_bucket", {})
    if by_bucket:
        lines.append("### Cloud Reference Baseline vs. Complexity Buckets (`placeholders_plus_cond_words`)")
        bucket_cols = [f"`{label}`" for label, _, _ in COMPLEXITY_BUCKETS]
        lines.append(f"| Mode | {' | '.join(bucket_cols)} | Overall |")
        lines.append("|---|" + "|".join(["---:"] * (len(COMPLEXITY_BUCKETS) + 1)) + "|")
        for mode_key, mode_label in (
            ("mode_a", "Mode A (`mode_a`)"),
            ("mode_b_planner", "Mode B Planner (`mode_b_planner`)"),
            ("mode_b_ref_builder", "Mode B Ref-Table Builder (`mode_b_ref`)"),
            ("mode_b_e2e", "Mode B End-to-End (`mode_b_e2e`)"),
        ):
            cells = [
                _fmt_flash_cell(by_bucket.get(label, {}).get(mode_key))
                for label, _, _ in COMPLEXITY_BUCKETS
            ]
            overall = _fmt_flash_cell(by_bucket.get("overall", {}).get(mode_key))
            lines.append(f"| {mode_label} | {' | '.join(cells)} | {overall} |")
        lines.append("")

    # Overall comparison table: gemini-3.8-flash-medium vs local models (all tier)
    idx: Dict[Tuple[str, str, str], Dict[str, Any]] = {
        (r["model_slug"], r["mode"], r["tier"]): r for r in summary_rows
    }
    flash_all = by_tier.get("all", {})
    lines.append("### Overall (`all` Tier) Comparison: Cloud Baseline vs. Local Models")
    lines.append(
        "| Model | Variant / Constraint | Mode A | Mode B Planner | Mode B Ref-Table Builder | Mode B End-to-End |"
    )
    lines.append("|---|---|---:|---:|---:|---:|")
    lines.append(
        f"| `gemini-3.8-flash-medium` | cloud (strict audit) | "
        f"{_fmt_flash_cell(flash_all.get('mode_a'))} | "
        f"{_fmt_flash_cell(flash_all.get('mode_b_planner'))} | "
        f"{_fmt_flash_cell(flash_all.get('mode_b_ref_builder'))} | "
        f"{_fmt_flash_cell(flash_all.get('mode_b_e2e'))} |"
    )
    for slug in models_order:
        for constraint in ("free", "grammar"):
            ra = idx.get((slug, f"mode_a_{constraint}", "all"))
            rb = idx.get((slug, f"mode_b_{constraint}", "all"))
            rref = idx.get((slug, f"mode_b_ref_{constraint}", "all"))
            if not (ra or rb or rref):
                continue
            ma = _fmt_pct(ra["fully_correct_rate"]) if ra else "N/A"
            bp = _fmt_pct(rb["planner_ok_rate"]) if rb else "N/A"
            br = _fmt_pct(rref["fully_correct_rate"]) if rref else "N/A"
            be = _fmt_pct(rb["fully_correct_rate"]) if rb else "N/A"
            lines.append(f"| `{slug}` | `{constraint}` | {ma} | {bp} | {br} | {be} |")
    lines.append("")


def write_summary_md(
    path: Path,
    dataset_path: Path,
    dataset_sha: str,
    tier_counts: Counter,
    models_meta: Dict[str, Dict[str, Any]],
    summary_rows: List[Dict[str, Any]],
    models_order: List[str],
    per_case_rows: Optional[List[Dict[str, Any]]] = None,
    complexity_by_case: Optional[Dict[str, Dict[str, Any]]] = None,
    flash_bench: Optional[Dict[str, Any]] = None,
) -> None:
    lines: List[str] = []
    lines.append("# Benchmark Summary: One Model (Mode A) vs. Two Models (Mode B)")
    lines.append("")
    lines.append("## Dataset & Checksum")
    lines.append(f"- **Dataset file:** `{dataset_path.as_posix()}`")
    lines.append(f"- **SHA256:** `{dataset_sha}`")
    lines.append(
        f"- **Cases per tier:** low={tier_counts.get('low', 0)}, "
        f"high={tier_counts.get('high', 0)}, "
        f"protocol={tier_counts.get('protocol', 0)}, "
        f"total={sum(tier_counts.values())}"
    )
    lines.append("")

    # Sampling settings (from first available metadata, else standard defaults)
    sample_meta: Dict[str, Any] = {}
    for slug in models_order:
        if slug in models_meta and models_meta[slug].get("sampling"):
            sample_meta = models_meta[slug]["sampling"]
            break

    lines.append("## Fixed Sampling Settings")
    if sample_meta:
        lines.append(f"- **Temperature:** `{sample_meta.get('temperature')}`")
        lines.append(f"- **Top-p:** `{sample_meta.get('top_p')}`")
        lines.append(f"- **Max tokens:** `{sample_meta.get('max_tokens')}`")
        lines.append(f"- **Seed policy:** `{sample_meta.get('seed_policy')}`")
    else:
        lines.append("- **Temperature:** `0.2`, **Top-p:** `0.95`, **Max tokens:** `1024`, **Seed policy:** `1000 + run_idx (1..5)`")
    lines.append("")

    lines.append("## Models Evaluated")
    lines.append("| Model Slug | Name | Params | Quant | File SHA256 | llama.cpp Version |")
    lines.append("|---|---|---|---|---|---|")
    for slug in models_order:
        m = models_meta.get(slug, {})
        name = m.get("model_name") or slug
        params = m.get("params") or "-"
        quant = m.get("quant") or "-"
        sha = str(m.get("sha256") or "-")
        sha_short = f"`{sha[:12]}...`" if len(sha) > 12 else f"`{sha}`"
        ver = str(m.get("llama_server_version") or "-").splitlines()[0][:60]
        lines.append(f"| `{slug}` | {name} | {params} | {quant} | {sha_short} | {ver} |")
    lines.append("")

    # Lookup map for summary rows
    idx: Dict[Tuple[str, str, str], Dict[str, Any]] = {
        (r["model_slug"], r["mode"], r["tier"]): r for r in summary_rows
    }

    lines.append("## Overall & Per-Tier Results (per Model x Mode)")
    lines.append("")
    for tier in TIER_ORDER:
        lines.append(f"### Tier: `{tier}`")
        lines.append(
            "| Model | Mode | N | Fully Correct | Protocol OK | Raw Proto OK | Struct Valid | Turn OK | Inj Changed | Inv PH Rate | Median Lat (ms) | P90 Lat (ms) | Mean Turns |"
        )
        lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for slug in models_order:
            for mode in MODE_ORDER:
                r = idx.get((slug, mode, tier))
                if not r:
                    continue
                lines.append(
                    f"| `{slug}` | `{mode}` | {r['n_runs']} | "
                    f"{_fmt_pct(r['fully_correct_rate'])} | "
                    f"{_fmt_pct(r['protocol_ok_rate'])} | "
                    f"{_fmt_pct(r['raw_protocol_ok_rate'])} | "
                    f"{_fmt_pct(r['structurally_valid_rate'])} | "
                    f"{_fmt_pct(r['turn_behaviour_ok_rate'])} | "
                    f"{_fmt_pct(r['injection_changed_rate'])} | "
                    f"{_fmt_pct(r['invented_placeholder_rate'])} | "
                    f"{r['latency_median_ms']:.1f} | "
                    f"{r['latency_p90_ms']:.1f} | "
                    f"{r['mean_turns']:.2f} |"
                )
        lines.append("")

    lines.append("## Mode B Decomposition: Planner vs. Reference-Table Builder vs. End-to-End (and Mode A Comparison)")
    lines.append("")
    for constraint in ("free", "grammar"):
        lines.append(f"### Constraint: `{constraint}`")
        lines.append(
            "| Model | Tier | Mode A Correct | Mode B Planner Pass | Mode B Ref-Table Builder Pass | Mode B End-to-End Pass |"
        )
        lines.append("|---|---|---:|---:|---:|---:|")
        for slug in models_order:
            for tier in TIER_ORDER:
                ra = idx.get((slug, f"mode_a_{constraint}", tier))
                rb = idx.get((slug, f"mode_b_{constraint}", tier))
                rref = idx.get((slug, f"mode_b_ref_{constraint}", tier))
                if not (ra or rb or rref):
                    continue
                ma = _fmt_pct(ra["fully_correct_rate"]) if ra else "N/A"
                bp = _fmt_pct(rb["planner_ok_rate"]) if rb else "N/A"
                br = _fmt_pct(rref["fully_correct_rate"]) if rref else "N/A"
                be = _fmt_pct(rb["fully_correct_rate"]) if rb else "N/A"
                lines.append(f"| `{slug}` | `{tier}` | {ma} | {bp} | {br} | {be} |")
        lines.append("")

    _append_complexity_threshold_section(
        lines,
        per_case_rows=per_case_rows or [],
        complexity_by_case=complexity_by_case or {},
        models_order=models_order,
    )

    _append_flash_baseline_section(
        lines,
        flash_bench=flash_bench,
        summary_rows=summary_rows,
        models_order=models_order,
    )

    lines.append("## Scope and Limitations")
    lines.append(
        "These measurements reflect the specific GGUF quantizations, `llama.cpp` server builds, "
        "prompt templates, and fixed sampling configuration (`temperature=0.2`, `top_p=0.95`, "
        "`max_tokens=1024`, 5 seeded runs per case) tested on the 52-case benchmark dataset. "
        "Mode B reference-table builder runs (`mode_b_ref_free`, `mode_b_ref_grammar`) cover the "
        "cases whose reference Mode B Call 1 output is a task table (`action: plan`), excluding "
        "early Call 1 error cases (`unknown_contact`, `ambiguous_prompt`). "
        "Reference solutions were drafted with `gemini-3.8-flash-medium` and audited/corrected "
        "against `prompts/*.txt` and `ISSUES.md` before model evaluation. "
        "These results do not generalize automatically to unmeasured quantizations, larger context "
        "budgets, other decoding hyperparameters, or prompts outside the tested specification."
    )
    lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def write_failures_md(
    path: Path,
    failure_counter: Counter,
    failure_examples: Dict[str, Dict[str, Any]],
) -> None:
    lines: List[str] = []
    lines.append("# Top 20 Most Common Failure Types")
    lines.append("")
    if not failure_counter:
        lines.append("No failures recorded.")
        path.write_text("\n".join(lines), encoding="utf-8")
        return

    lines.append(f"Total failure events logged: **{sum(failure_counter.values())}** across **{len(failure_counter)}** distinct categories.")
    lines.append("")
    for rank, (cat, count) in enumerate(failure_counter.most_common(20), start=1):
        ex = failure_examples[cat]
        raw_excerpt = (ex.get("raw") or "").strip()
        if len(raw_excerpt) > 1500:
            raw_excerpt = raw_excerpt[:1500] + "\n... [truncated]"
        lines.append(f"## {rank}. `{cat}` ({count} occurrences)")
        lines.append(
            f"- **Example:** model=`{ex['model_slug']}`, mode=`{ex['mode']}`, "
            f"case=`{ex['case_id']}`, run=`{ex['run']}`"
        )
        lines.append(f"- **Exact reason:** `{ex['exact_reason']}`")
        lines.append("")
        lines.append("```text")
        lines.append(raw_excerpt)
        lines.append("```")
        lines.append("")

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Score and aggregate raw benchmark results.")
    parser.add_argument("--dataset", default="dataset/cases.jsonl")
    parser.add_argument("--raw-dir", default="results/raw")
    parser.add_argument("--metadata-dir", default="results/models_metadata")
    parser.add_argument("--out-dir", default="results")
    parser.add_argument("--flash-benchmark", default="results/flash_3_8_benchmark.json")
    args = parser.parse_args()

    dataset_path = Path(args.dataset)
    raw_dir = Path(args.raw_dir)
    meta_dir = Path(args.metadata_dir)
    out_dir = Path(args.out_dir)
    flash_bench_path = Path(args.flash_benchmark)
    flash_bench: Optional[Dict[str, Any]] = None
    if flash_bench_path.exists():
        flash_bench = json.loads(flash_bench_path.read_text(encoding="utf-8"))

    cases, tier_counts = load_dataset(dataset_path)
    complexity_by_case = {cid: compute_case_complexity(c) for cid, c in cases.items()}
    dataset_sha = compute_sha256(dataset_path)
    models_meta = load_models_metadata(meta_dir)

    per_case_rows: List[Dict[str, Any]] = []
    failure_counter: Counter = Counter()
    failure_examples: Dict[str, Dict[str, Any]] = {}

    if raw_dir.exists():
        raw_files = sorted(raw_dir.glob("*/*/*/*.json"))
    else:
        raw_files = []

    for rf in raw_files:
        scored = score_raw_file(rf, cases, complexity_by_case=complexity_by_case)
        if scored is None:
            continue
        row, raw_text = scored
        per_case_rows.append(row)

        if not row["fully_correct"]:
            reasons = [x.strip() for x in row["failure_reasons"].split(";") if x.strip()]
            if not reasons:
                reasons = [f"failed_terminated:{row['terminated_reason'] or 'unknown'}"]
            for reason in reasons:
                cat = normalize_failure_reason(reason)
                failure_counter[cat] += 1
                if cat not in failure_examples:
                    failure_examples[cat] = {
                        "model_slug": row["model_slug"],
                        "mode": row["mode"],
                        "case_id": row["case_id"],
                        "run": row["run"],
                        "exact_reason": reason,
                        "raw": raw_text,
                    }

    # Sort per_case_rows deterministically
    mode_rank = {m: i for i, m in enumerate(MODE_ORDER)}
    per_case_rows.sort(
        key=lambda r: (
            r["model_slug"],
            mode_rank.get(r["mode"], 999),
            r["case_id"],
            r["run"],
        )
    )

    models_order = sorted({r["model_slug"] for r in per_case_rows} | set(models_meta.keys()))

    grouped: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = defaultdict(list)
    for r in per_case_rows:
        grouped[(r["model_slug"], r["mode"], r["tier"])].append(r)
        grouped[(r["model_slug"], r["mode"], "all")].append(r)

    summary_rows: List[Dict[str, Any]] = []
    for slug in models_order:
        for mode in MODE_ORDER:
            for tier in TIER_ORDER:
                grp = grouped.get((slug, mode, tier))
                if grp:
                    summary_rows.append(compute_summary_row(slug, mode, tier, grp))

    write_csv(out_dir / "per_case.csv", PER_CASE_COLUMNS, per_case_rows)
    write_csv(out_dir / "summary.csv", SUMMARY_COLUMNS, summary_rows)
    write_summary_md(
        out_dir / "summary.md",
        dataset_path=dataset_path,
        dataset_sha=dataset_sha,
        tier_counts=tier_counts,
        models_meta=models_meta,
        summary_rows=summary_rows,
        models_order=models_order,
        per_case_rows=per_case_rows,
        complexity_by_case=complexity_by_case,
        flash_bench=flash_bench,
    )
    write_failures_md(out_dir / "failures.md", failure_counter, failure_examples)

    print(
        f"[aggregate] Scored {len(per_case_rows)} runs across {len(models_order)} model(s); "
        f"wrote {out_dir / 'per_case.csv'}, {out_dir / 'summary.csv'}, "
        f"{out_dir / 'summary.md'}, {out_dir / 'failures.md'}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
