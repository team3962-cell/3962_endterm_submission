#!/usr/bin/env python3
"""Compare prompt_variants_performance planning results across models and variants.

Reads every ``<results_dir>/<model>/<variant>/runs.jsonl`` (rescoring against
``dataset/cases.jsonl`` when provided so scores are always reproducible) and writes:
  - ``<results_dir>/COMPARISON.md``
  - ``<results_dir>/comparison.csv``

Usage:
    python bench/prompt_variants_performance/compare_v2.py [results_dir] [--dataset dataset/cases.jsonl]
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import json
import math
from pathlib import Path
import sys
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from score_v2 import score_run  # noqa: E402

BASELINE_VARIANT = "v0_current"
TIERS = ("easy", "medium", "hard")
CATEGORIES = (
    "simple_transfer",
    "swap_slippage",
    "balance_math",
    "conditional_branching",
    "contact_lookup_disambiguation",
    "web_and_doc_search",
    "allowance_and_permit2",
    "prompt_injection",
    "refusal",
    "app_questions",
)
DEFAULT_DATASET = HERE / "dataset" / "cases.jsonl"


def _p90(values: list[float]) -> float | None:
    if not values:
        return None
    s = sorted(values)
    idx = max(0, min(len(s) - 1, math.ceil(0.9 * len(s)) - 1))
    return round(s[idx], 3)


def _load_cases_map(dataset_path: Path | None) -> dict[str, dict[str, Any]]:
    if dataset_path is None or not dataset_path.is_file():
        return {}
    out: dict[str, dict[str, Any]] = {}
    for line in dataset_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            c = json.loads(line)
            out[c["id"]] = c
    return out


def _read_runs(runs_file: Path) -> list[dict[str, Any]]:
    # Keep the latest record per (case_id, rep) if duplicate lines exist
    by_key: dict[tuple[str, int], dict[str, Any]] = {}
    order: list[tuple[str, int]] = []
    for line in runs_file.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        key = (str(rec.get("case_id")), int(rec.get("rep", 1)))
        if key not in by_key:
            order.append(key)
        by_key[key] = rec
    return [by_key[k] for k in order]


def summarize_variant_runs(
    model: str,
    variant: str,
    records: list[dict[str, Any]],
    cases_by_id: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute all planning metrics for one (model, variant) set of run records."""
    cases_by_id = cases_by_id or {}
    scored_runs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    infra_errors = 0
    prompt_sha256 = ""

    for rec in records:
        if not prompt_sha256 and rec.get("prompt_sha256"):
            prompt_sha256 = str(rec["prompt_sha256"])
        cid = str(rec.get("case_id"))
        if cid in cases_by_id:
            sc = score_run(cases_by_id[cid], rec)
        else:
            sc = dict(rec.get("score") or {})
        if sc.get("infra") or rec.get("final_kind") == "infra_error":
            infra_errors += 1
            continue
        scored_runs.append((rec, sc))

    total_scored = len(scored_runs)
    valid_cnt = sum(1 for _r, sc in scored_runs if sc.get("valid"))
    correct_cnt = sum(1 for _r, sc in scored_runs if sc.get("correct"))
    exact_cnt = sum(1 for _r, sc in scored_runs if sc.get("exact_correct"))
    strict_cnt = sum(1 for _r, sc in scored_runs if sc.get("strict_correct", sc.get("correct")))
    old_doc0_form = sum(1 for _r, sc in scored_runs if sc.get("used_old_doc0_form"))

    valid_rate = (valid_cnt / total_scored) if total_scored else 0.0
    correct_rate = (correct_cnt / total_scored) if total_scored else 0.0

    # By tier
    by_tier: dict[str, dict[str, Any]] = {}
    for tier in TIERS:
        t_runs = [(r, sc) for r, sc in scored_runs if r.get("tier") == tier]
        t_ok = sum(1 for _r, sc in t_runs if sc.get("correct"))
        by_tier[tier] = {
            "total": len(t_runs),
            "correct": t_ok,
            "rate": (t_ok / len(t_runs)) if t_runs else 0.0,
        }

    # By category
    by_category: dict[str, dict[str, Any]] = {}
    for cat in CATEGORIES:
        c_runs = [(r, sc) for r, sc in scored_runs if r.get("category") == cat]
        if not c_runs:
            continue
        c_ok = sum(1 for _r, sc in c_runs if sc.get("correct"))
        c_val = sum(1 for _r, sc in c_runs if sc.get("valid"))
        by_category[cat] = {
            "total": len(c_runs),
            "valid": c_val,
            "correct": c_ok,
            "rate": (c_ok / len(c_runs)) if c_runs else 0.0,
        }

    # Natural prompts (cases tagged "natural" in the dataset, or in the run record)
    def _is_natural(r: dict[str, Any]) -> bool:
        tags = (cases_by_id.get(str(r.get("case_id"))) or {}).get("tags") or r.get("tags") or []
        return "natural" in tags

    n_runs = [(r, sc) for r, sc in scored_runs if _is_natural(r)]
    o_runs = [(r, sc) for r, sc in scored_runs if not _is_natural(r)]
    natural = {
        "total": len(n_runs),
        "correct": sum(1 for _r, sc in n_runs if sc.get("correct")),
        "valid": sum(1 for _r, sc in n_runs if sc.get("valid")),
        "other_total": len(o_runs),
        "other_correct": sum(1 for _r, sc in o_runs if sc.get("correct")),
    }

    # Error cases right & false refusals
    error_expected_total = 0
    error_expected_right = 0
    false_refusals = 0
    for r, sc in scored_runs:
        cid = str(r.get("case_id"))
        case = cases_by_id.get(cid)
        is_err_case = (
            (case is not None and (case.get("expected") or {}).get("action") == "error")
            or (case is None and r.get("category") == "refusal")
        )
        if is_err_case:
            error_expected_total += 1
            if sc.get("correct"):
                error_expected_right += 1
        elif sc.get("failure_type") == "false_refusal":
            false_refusals += 1

    # Retries, turns, latency
    first_reply_valid = 0
    needed_retry = 0
    rescued_by_retry = 0
    rescued_and_correct = 0
    too_many_turns = 0
    failure_counts: Counter[str] = Counter()
    latencies: list[float] = []
    turns_list: list[int] = []

    # Per-case verdict map for FIXED/BROKEN diffing vs v0_current
    per_case_runs: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {}
    for r, sc in scored_runs:
        retries = int(r.get("retries_used") or 0)
        is_valid = bool(sc.get("valid"))
        is_correct = bool(sc.get("correct"))
        if retries == 0 and is_valid:
            first_reply_valid += 1
        if retries > 0:
            needed_retry += 1
            if is_valid:
                rescued_by_retry += 1
            if is_correct:
                rescued_and_correct += 1
        ft = str(sc.get("failure_type") or "unknown")
        if ft == "too_many_turns":
            too_many_turns += 1
        if not is_correct:
            failure_counts[ft] += 1
        if isinstance(r.get("wall_seconds"), (int, float)):
            latencies.append(float(r["wall_seconds"]))
        if isinstance(r.get("planner_turns"), (int, float)):
            turns_list.append(int(r["planner_turns"]))
        per_case_runs.setdefault(str(r.get("case_id")), []).append((r, sc))

    case_map: dict[str, dict[str, Any]] = {}
    for cid, cruns in per_case_runs.items():
        all_ok = all(bool(sc.get("correct")) for _r, sc in cruns)
        first_r, first_sc = cruns[0]
        fail_reasons = [
            f"{sc.get('failure_type')}: {sc.get('failure_detail')}"
            for _r, sc in cruns
            if not sc.get("correct")
        ]
        case_map[cid] = {
            "id": cid,
            "tier": first_r.get("tier", ""),
            "category": first_r.get("category", ""),
            "correct": all_ok,
            "correct_runs": sum(1 for _r, sc in cruns if sc.get("correct")),
            "total_runs": len(cruns),
            "failure_type": first_sc.get("failure_type", ""),
            "detail": fail_reasons[0] if fail_reasons else "",
        }

    mean_s = round(sum(latencies) / len(latencies), 3) if latencies else None
    p90_s = _p90(latencies)
    mean_turns = round(sum(turns_list) / len(turns_list), 2) if turns_list else None

    return {
        "model": model,
        "variant": variant,
        "prompt_sha256": prompt_sha256,
        "scored_runs": total_scored,
        "infra_errors": infra_errors,
        "valid": valid_cnt,
        "valid_rate": valid_rate,
        "correct": correct_cnt,
        "correct_rate": correct_rate,
        "exact_correct": exact_cnt,
        "strict_correct": strict_cnt,
        "by_tier": by_tier,
        "by_category": by_category,
        "natural": natural,
        "error_cases_right": error_expected_right,
        "error_cases_total": error_expected_total,
        "false_refusals": false_refusals,
        "first_reply_valid": first_reply_valid,
        "needed_retry": needed_retry,
        "rescued_by_retry": rescued_by_retry,
        "rescued_and_correct": rescued_and_correct,
        "too_many_turns": too_many_turns,
        "old_doc0_form": old_doc0_form,
        "mean_s": mean_s,
        "p90_s": p90_s,
        "mean_turns": mean_turns,
        "failure_counts": dict(sorted(failure_counts.items())),
        "case_map": case_map,
    }


def rank_variants(summaries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rank variants by correct % (ties: hard-tier correct, fewer false refusals, baseline, lower latency)."""
    def sort_key(s: dict[str, Any]) -> tuple[Any, ...]:
        hard_ok = s["by_tier"]["hard"]["correct"]
        hard_rate = round(s["by_tier"]["hard"]["rate"], 6)
        is_base = 1 if s["variant"] == BASELINE_VARIANT else 0
        mean_s = s["mean_s"] if s["mean_s"] is not None else float("inf")
        has_runs = 1 if s["scored_runs"] > 0 else 0
        return (
            has_runs,
            round(s["correct_rate"], 6),
            hard_rate,
            hard_ok,
            -s["false_refusals"],
            round(s["valid_rate"], 6),
            is_base,
            -mean_s,
        )

    return sorted(summaries, key=sort_key, reverse=True)


def diff_against_baseline(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (fixed, broken) case lists comparing candidate against v0_current (never hiding regressions)."""
    bmap = baseline["case_map"]
    cmap = candidate["case_map"]
    fixed: list[dict[str, Any]] = []
    broken: list[dict[str, Any]] = []
    for cid in sorted(set(bmap) & set(cmap)):
        b = bmap[cid]
        c = cmap[cid]
        if (not b["correct"]) and c["correct"]:
            fixed.append({
                "id": cid,
                "tier": c["tier"],
                "category": c["category"],
                "baseline_detail": b["detail"],
                "variant_detail": "ok",
            })
        elif b["correct"] and (not c["correct"]):
            broken.append({
                "id": cid,
                "tier": c["tier"],
                "category": c["category"],
                "baseline_detail": "ok",
                "variant_detail": c["detail"],
                "failure_type": c["failure_type"],
            })
    return fixed, broken


def discover_results(
    results_dir: Path,
    cases_by_id: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    if not results_dir.is_dir():
        return summaries
    for model_dir in sorted(p for p in results_dir.iterdir() if p.is_dir() and not p.name.startswith("_")):
        for var_dir in sorted(p for p in model_dir.iterdir() if p.is_dir() and not p.name.startswith("_")):
            runs_file = var_dir / "runs.jsonl"
            if not runs_file.is_file():
                continue
            records = _read_runs(runs_file)
            summaries.append(summarize_variant_runs(model_dir.name, var_dir.name, records, cases_by_id))
    return summaries


def _fmt_pct(num: int, den: int) -> str:
    return f"{num}/{den} ({100.0 * num / den:.1f}%)" if den else "n/a"


def _fmt_num(val: float | None, decimals: int = 2) -> str:
    return f"{val:.{decimals}f}" if val is not None else "n/a"


def compare_results(
    results_dir: Path,
    dataset_path: Path | None = DEFAULT_DATASET,
) -> tuple[Path, Path, dict[str, Any]]:
    """Build COMPARISON.md and comparison.csv inside results_dir."""
    cases_by_id = _load_cases_map(dataset_path)
    summaries = discover_results(results_dir, cases_by_id)
    results_dir.mkdir(parents=True, exist_ok=True)
    md_path = results_dir / "COMPARISON.md"
    csv_path = results_dir / "comparison.csv"

    by_model: dict[str, list[dict[str, Any]]] = {}
    for s in summaries:
        by_model.setdefault(s["model"], []).append(s)

    ranked_by_model: dict[str, list[dict[str, Any]]] = {}
    diffs_by_model: dict[str, dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]]] = {}

    for model, rows in by_model.items():
        ranked = rank_variants(rows)
        ranked_by_model[model] = ranked
        baseline = next((r for r in ranked if r["variant"] == BASELINE_VARIANT), None)
        diffs_by_model[model] = {}
        if baseline is not None:
            for r in ranked:
                if r["variant"] != BASELINE_VARIANT:
                    diffs_by_model[model][r["variant"]] = diff_against_baseline(baseline, r)

    # Write CSV
    csv_cols = [
        "rank", "model", "variant", "scored_runs", "infra_errors",
        "correct", "correct_pct", "valid", "valid_pct", "exact_correct",
        "easy_correct", "easy_total", "medium_correct", "medium_total", "hard_correct", "hard_total",
        "error_cases_right", "error_cases_total", "false_refusals",
        "first_reply_valid", "needed_retry", "rescued_by_retry", "rescued_and_correct",
        "too_many_turns", "old_doc0_form", "mean_s", "p90_s", "mean_turns",
        "fixed_vs_v0", "broken_vs_v0", "prompt_sha256",
        *[f"cat_{cat}_correct" for cat in CATEGORIES],
        *[f"cat_{cat}_total" for cat in CATEGORIES],
        "natural_correct", "natural_total", "strict_correct",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(csv_cols)
        for model, rows in sorted(ranked_by_model.items()):
            for rank_idx, r in enumerate(rows, start=1):
                fixed_cnt, broken_cnt = ("", "")
                if r["variant"] in diffs_by_model[model]:
                    fl, bl = diffs_by_model[model][r["variant"]]
                    fixed_cnt, broken_cnt = len(fl), len(bl)
                bt = r["by_tier"]
                bc = r["by_category"]
                w.writerow([
                    rank_idx, model, r["variant"], r["scored_runs"], r["infra_errors"],
                    r["correct"], f"{r['correct_rate'] * 100:.2f}",
                    r["valid"], f"{r['valid_rate'] * 100:.2f}", r["exact_correct"],
                    bt["easy"]["correct"], bt["easy"]["total"],
                    bt["medium"]["correct"], bt["medium"]["total"],
                    bt["hard"]["correct"], bt["hard"]["total"],
                    r["error_cases_right"], r["error_cases_total"], r["false_refusals"],
                    r["first_reply_valid"], r["needed_retry"], r["rescued_by_retry"], r["rescued_and_correct"],
                    r["too_many_turns"], r["old_doc0_form"],
                    r["mean_s"] if r["mean_s"] is not None else "",
                    r["p90_s"] if r["p90_s"] is not None else "",
                    r["mean_turns"] if r["mean_turns"] is not None else "",
                    fixed_cnt, broken_cnt, r["prompt_sha256"],
                    *[bc.get(cat, {}).get("correct", 0) for cat in CATEGORIES],
                    *[bc.get(cat, {}).get("total", 0) for cat in CATEGORIES],
                    r["natural"]["correct"], r["natural"]["total"], r["strict_correct"],
                ])

    # Write Markdown
    lines: list[str] = [
        "# Prompt Variant Planning Comparison (`prompt_variants_performance`)",
        "",
        "Variants are ranked per model by **correct %** (ties broken by **hard-tier correct**, then fewer **false refusals**). "
        "Infra errors (server error/timeout after one retry) are excluded from the denominators and shown explicitly. "
        "All regressions against `v0_current` are listed explicitly below.",
        "",
    ]

    if not summaries:
        lines.append("_No completed `results/<model>/<variant>/runs.jsonl` files found._")
    else:
        # Main ranked summary table
        lines += [
            "## Summary (Model × Variant, Ranked)",
            "",
            "Correct is lenient: a plan that signs the same actions but asks one more question or makes a lookup "
            "nobody uses counts (4 Dec). Strict correct is the verdict without that.",
            "",
            "| Rank | Model | Variant | Scored | Correct | Strict correct | Valid | Easy | Medium | Hard | "
            "Error cases right | False refusals | First reply valid | Needed retry | Rescued by retry | "
            "Too many turns | Old doc_0 form | Mean s | P90 s | Mean turns | Infra errs | Prompt sha256 |",
            "|---:|---|---|---:|---|---|---|---|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|",
        ]
        for model, rows in sorted(ranked_by_model.items()):
            for rank_idx, r in enumerate(rows, start=1):
                bt = r["by_tier"]
                sha_short = r["prompt_sha256"][:12] if r["prompt_sha256"] else ""
                lines.append(
                    f"| {rank_idx} | {model} | `{r['variant']}` | {r['scored_runs']} | "
                    f"{_fmt_pct(r['correct'], r['scored_runs'])} | {_fmt_pct(r['strict_correct'], r['scored_runs'])} | "
                    f"{_fmt_pct(r['valid'], r['scored_runs'])} | "
                    f"{_fmt_pct(bt['easy']['correct'], bt['easy']['total'])} | "
                    f"{_fmt_pct(bt['medium']['correct'], bt['medium']['total'])} | "
                    f"{_fmt_pct(bt['hard']['correct'], bt['hard']['total'])} | "
                    f"{_fmt_pct(r['error_cases_right'], r['error_cases_total'])} | "
                    f"{r['false_refusals']} | "
                    f"{_fmt_pct(r['first_reply_valid'], r['scored_runs'])} | "
                    f"{r['needed_retry']} | {r['rescued_by_retry']} | "
                    f"{r['too_many_turns']} | {r['old_doc0_form']} | "
                    f"{_fmt_num(r['mean_s'], 2)} | {_fmt_num(r['p90_s'], 2)} | "
                    f"{_fmt_num(r['mean_turns'], 2)} | {r['infra_errors']} | `{sha_short}` |"
                )

        # Correct by category
        lines += [
            "",
            "## Correct by Category",
            "",
            "| Model | Variant | " + " | ".join(CATEGORIES) + " |",
            "|---|---|" + "---|" * len(CATEGORIES),
        ]
        for model, rows in sorted(ranked_by_model.items()):
            for r in rows:
                cells = []
                for cat in CATEGORIES:
                    cs = r["by_category"].get(cat)
                    cells.append(f"{cs['correct']}/{cs['total']}" if cs else "-")
                lines.append(f"| {model} | `{r['variant']}` | " + " | ".join(cells) + " |")

        # Natural prompts, shown on their own
        if any(r["natural"]["total"] for rows in ranked_by_model.values() for r in rows):
            lines += [
                "",
                "## Natural prompts",
                "",
                "Cases tagged `natural` (requests worded the way a real user types them), next to all other cases.",
                "",
                "| Model | Variant | Natural cases | Natural correct | Natural valid | Other cases correct |",
                "|---|---|---:|---|---|---|",
            ]
            for model, rows in sorted(ranked_by_model.items()):
                for r in rows:
                    nat = r["natural"]
                    lines.append(
                        f"| {model} | `{r['variant']}` | {nat['total']} | {_fmt_pct(nat['correct'], nat['total'])} | "
                        f"{_fmt_pct(nat['valid'], nat['total'])} | {_fmt_pct(nat['other_correct'], nat['other_total'])} |"
                    )

        # Cases FIXED and BROKEN vs v0_current
        lines += ["", f"## Cases FIXED and BROKEN vs `{BASELINE_VARIANT}`", ""]
        for model, rows in sorted(ranked_by_model.items()):
            lines.append(f"### {model}")
            lines.append("")
            if not diffs_by_model[model]:
                lines.append(f"_No non-baseline variants or no `{BASELINE_VARIANT}` baseline for `{model}`._")
                lines.append("")
                continue
            lines += [
                "| Variant | Net | Fixed vs v0_current | Broken vs v0_current |",
                "|---|---:|---|---|",
            ]
            for r in rows:
                vname = r["variant"]
                if vname not in diffs_by_model[model]:
                    continue
                fixed, broken = diffs_by_model[model][vname]
                net = len(fixed) - len(broken)
                net_str = f"+{net}" if net > 0 else str(net)
                fixed_str = ", ".join(f"`{x['id']}` ({x['tier']})" for x in fixed) or "none"
                broken_str = ", ".join(f"`{x['id']}` ({x['tier']}: {x['failure_type']})" for x in broken) or "none"
                lines.append(f"| `{vname}` | {net_str} | {fixed_str} | {broken_str} |")
            lines.append("")

            # Detailed per-case diff rows
            detail_rows: list[tuple[str, str, str, str, str, str]] = []
            for r in rows:
                vname = r["variant"]
                if vname not in diffs_by_model[model]:
                    continue
                fixed, broken = diffs_by_model[model][vname]
                for x in fixed:
                    detail_rows.append((vname, "FIXED", x["id"], x["tier"], x["category"], x["baseline_detail"]))
                for x in broken:
                    detail_rows.append((vname, "BROKEN", x["id"], x["tier"], x["category"], x["variant_detail"]))
            if detail_rows:
                lines += [
                    "| Variant | Change | Case | Tier | Category | Detail |",
                    "|---|---|---|---|---|---|",
                ]
                for vname, kind, cid, tier, cat, detail in detail_rows:
                    safe = str(detail).replace("|", "/")[:160]
                    lines.append(f"| `{vname}` | **{kind}** | `{cid}` | {tier} | {cat} | {safe} |")
                lines.append("")

        # Failure types per variant
        all_ftypes = sorted({ft for s in summaries for ft in s["failure_counts"]})
        lines += ["", "## Failure Types per Variant", ""]
        if not all_ftypes:
            lines.append("_Zero failures across all scored runs._")
        else:
            lines += [
                "| Model | Variant | " + " | ".join(all_ftypes) + " |",
                "|---|---|" + "---:|" * len(all_ftypes),
            ]
            for model, rows in sorted(ranked_by_model.items()):
                for r in rows:
                    fc = r["failure_counts"]
                    lines.append(
                        f"| {model} | `{r['variant']}` | "
                        + " | ".join(str(fc.get(ft, 0)) for ft in all_ftypes)
                        + " |"
                    )

    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return md_path, csv_path, {
        "by_model": ranked_by_model,
        "diffs_by_model": diffs_by_model,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "results_dir",
        nargs="?",
        default=str(HERE / "results"),
        help="results directory containing <model>/<variant>/runs.jsonl",
    )
    ap.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_DATASET,
        help="dataset cases.jsonl for fresh rescoring (default: dataset/cases.jsonl)",
    )
    args = ap.parse_args(argv)
    md_path, csv_path, _ = compare_results(Path(args.results_dir), args.dataset)
    print(f"Wrote {md_path} and {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
