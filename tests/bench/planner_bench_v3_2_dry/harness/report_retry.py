#!/usr/bin/env python3
"""Generate results/REPORT_retry.md and results/summary_retry.csv from first attempts and retry runs."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
HARNESS_DIR = Path(__file__).resolve().parent
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from run_bench import load_cases  # noqa: E402
from run_retry import classify_first_attempt  # noqa: E402
from score import score_case_run  # noqa: E402

LOCAL_CONFIGS: list[tuple[str, str]] = [
    ("gemma-4-e4b", "v0_baseline"),
    ("qwen3.5-4b", "v0_baseline"),
    ("qwen3.5-9b", "v0_baseline"),
    ("gemma-4-12b", "v0_baseline"),
    ("gemma-4-12b", "v1_small_model"),
]

COMPLEXITY_BINS: list[tuple[str, int, int | None]] = [
    ("0-3", 0, 3),
    ("4-5", 4, 5),
    ("6-8", 6, 8),
    ("9+", 9, None),
]


def _pct(num: int, den: int) -> float:
    return round(100.0 * num / den, 2) if den else 0.0


def _in_bin(c: int, lo: int, hi: int | None) -> bool:
    return c >= lo and (hi is None or c <= hi)


def _load_gemini_baseline(
    first_attempts_dir: Path,
    cases: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    gem_dir = first_attempts_dir / "gemini-3.8-flash" / "v0_baseline"
    rows: list[dict[str, Any]] = []
    if not gem_dir.is_dir():
        return rows
    for p in sorted(gem_dir.glob("*.json")):
        rec = json.loads(p.read_text(encoding="utf-8"))
        case = cases[rec["case_id"]]
        sc = score_case_run(case, rec)
        rows.append(
            {
                "case_id": rec["case_id"],
                "rep": int(rec.get("rep", 0)),
                "complexity": int(case["complexity"]),
                "valid": bool(sc.get("valid")),
                "correct": bool(sc.get("correct")),
            }
        )
    return rows


def _load_config_rows(
    model_id: str,
    variant: str,
    first_attempts_dir: Path,
    raw_retry_dir: Path,
    cases: dict[str, dict[str, Any]],
    rescore: bool = False,
) -> list[dict[str, Any]]:
    src_dir = first_attempts_dir / model_id / variant
    retry_dir = raw_retry_dir / model_id / variant
    rows: list[dict[str, Any]] = []
    if not src_dir.is_dir():
        return rows

    for p in sorted(src_dir.glob("*.json")):
        first_rec = json.loads(p.read_text(encoding="utf-8"))
        case = cases[first_rec["case_id"]]
        rep = int(first_rec.get("rep", 0))
        retry_path = retry_dir / f"{case['id']}__rep{rep}.json"

        first_score, retry_needed_pred, rescued_pred, _ = classify_first_attempt(case, first_rec)

        if retry_path.exists():
            rrec = json.loads(retry_path.read_text(encoding="utf-8"))
            retry_needed = bool(rrec.get("retry_needed", False))
            rescued = bool(rrec.get("rescued_by_checker", False))
            if rescore:
                after_score = score_case_run(case, rrec)
            else:
                after_score = rrec.get("score") or score_case_run(case, rrec)
            retried_executed = retry_needed and bool(rrec.get("retry_turns"))
        else:
            retry_needed = retry_needed_pred
            rescued = rescued_pred
            after_score = first_score
            retried_executed = False

        first_valid = bool(first_score.get("valid"))
        first_correct = bool(first_score.get("correct"))
        after_valid = bool(after_score.get("valid"))
        after_correct = bool(after_score.get("correct"))

        rows.append(
            {
                "model_id": model_id,
                "variant": variant,
                "case_id": case["id"],
                "rep": rep,
                "complexity": int(case["complexity"]),
                "first_valid": first_valid,
                "first_correct": first_correct,
                "after_valid": after_valid,
                "after_correct": after_correct,
                "rescued_by_checker": rescued,
                "retry_needed": retry_needed,
                "retried_executed": retried_executed,
                "fixed_valid_by_retry": retried_executed and (not first_valid) and after_valid,
                "fixed_correct_by_retry": retried_executed and (not first_correct) and after_correct,
            }
        )
    return rows


def _summarize_slice(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    first_valid = sum(1 for r in rows if r["first_valid"])
    first_corr = sum(1 for r in rows if r["first_correct"])
    after_valid = sum(1 for r in rows if r["after_valid"])
    after_corr = sum(1 for r in rows if r["after_correct"])
    rescued = sum(1 for r in rows if r["rescued_by_checker"])
    retry_needed = sum(1 for r in rows if r["retry_needed"])
    retried_exec = sum(1 for r in rows if r["retried_executed"])
    fixed_valid = sum(1 for r in rows if r["fixed_valid_by_retry"])
    fixed_corr = sum(1 for r in rows if r["fixed_correct_by_retry"])
    return {
        "n_runs": n,
        "n_cases": len({r["case_id"] for r in rows}),
        "first_valid": first_valid,
        "first_valid_pct": _pct(first_valid, n),
        "first_correct": first_corr,
        "first_acc_pct": _pct(first_corr, n),
        "after_valid": after_valid,
        "after_valid_pct": _pct(after_valid, n),
        "after_correct": after_corr,
        "after_acc_pct": _pct(after_corr, n),
        "rescued_by_checker": rescued,
        "retry_needed": retry_needed,
        "retried_executed": retried_exec,
        "fixed_valid_by_retry": fixed_valid,
        "fixed_correct_by_retry": fixed_corr,
    }


def _compute_threshold_table(
    local_rows: list[dict[str, Any]],
    gemini_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    table: list[dict[str, Any]] = []
    for t in range(2, 11):
        loc_le = [r for r in local_rows if r["complexity"] <= t]
        gem_gt = [r for r in gemini_rows if r["complexity"] > t]
        loc_corr = sum(1 for r in loc_le if r["after_correct"])
        gem_corr = sum(1 for r in gem_gt if r["correct"])
        tot = len(loc_le) + len(gem_gt)
        comb_corr = loc_corr + gem_corr
        table.append(
            {
                "T": t,
                "local_runs": len(loc_le),
                "local_cases": len({r["case_id"] for r in loc_le}),
                "local_correct": loc_corr,
                "local_acc_pct": _pct(loc_corr, len(loc_le)),
                "gemini_runs": len(gem_gt),
                "gemini_cases": len({r["case_id"] for r in gem_gt}),
                "gemini_correct": gem_corr,
                "gemini_acc_pct": _pct(gem_corr, len(gem_gt)),
                "total_runs": tot,
                "combined_correct": comb_corr,
                "combined_acc_pct": _pct(comb_corr, tot),
            }
        )
    return table


def generate_report(
    first_attempts_dir: Path,
    results_dir: Path,
    rescore: bool = False,
) -> tuple[Path, Path]:
    cases = {c["id"]: c for c in load_cases(PACKAGE_ROOT / "dataset" / "cases.jsonl")}
    all_complexities = sorted({int(c["complexity"]) for c in cases.values()})
    raw_retry_dir = results_dir / "raw_retry"
    gemini_rows = _load_gemini_baseline(first_attempts_dir, cases)

    csv_rows: list[dict[str, Any]] = []
    md_lines: list[str] = [
        "# Planner Bench v3.1 — Single-Retry Report",
        "",
        "Behaviour-judge accuracy (`correct`) comparing first attempt (rescored against current `vendor/access_layer`) vs with the product's single retry.",
        "",
    ]

    # Overall summary table
    md_lines.extend(
        [
            "## 1. Overall Summary",
            "",
            "| Model | Variant | Runs | First Valid % | First Acc % | With-Retry Valid % | With-Retry Acc % | Rescued by Checker | Retry Needed | Retried | Fixed (Valid) | Fixed (Correct) |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )

    config_data: list[tuple[str, str, list[dict[str, Any]]]] = []
    for model_id, variant in LOCAL_CONFIGS:
        rows = _load_config_rows(model_id, variant, first_attempts_dir, raw_retry_dir, cases, rescore=rescore)
        if not rows:
            continue
        config_data.append((model_id, variant, rows))
        s = _summarize_slice(rows)
        md_lines.append(
            f"| `{model_id}` | `{variant}` | {s['n_runs']} | {s['first_valid_pct']:.2f}% | {s['first_acc_pct']:.2f}% | "
            f"{s['after_valid_pct']:.2f}% | {s['after_acc_pct']:.2f}% | {s['rescued_by_checker']} | "
            f"{s['retry_needed']} | {s['retried_executed']} | {s['fixed_valid_by_retry']} | {s['fixed_correct_by_retry']} |"
        )
        csv_rows.append({"model_id": model_id, "variant": variant, "slice_type": "overall", "slice": "all", **s})

    # Gemini reference line
    gem_n = len(gemini_rows)
    gem_valid = sum(1 for r in gemini_rows if r["valid"])
    gem_corr = sum(1 for r in gemini_rows if r["correct"])
    md_lines.append(
        f"| `gemini-3.8-flash` (ref) | `v0_baseline` | {gem_n} | {_pct(gem_valid, gem_n):.2f}% | "
        f"{_pct(gem_corr, gem_n):.2f}% | — | — | 0 | 0 | 0 | 0 | 0 |"
    )
    md_lines.append("")

    # Per-configuration breakdown
    for model_id, variant, rows in config_data:
        md_lines.append(f"## 2. `{model_id}` / `{variant}`")
        md_lines.append("")
        md_lines.append("### By Complexity Bin")
        md_lines.append("")
        md_lines.append(
            "| Bin | Cases | Runs | First Acc % | With-Retry Acc % | Rescued | Retry Needed | Retried | Fixed (Correct) |"
        )
        md_lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        for label, lo, hi in COMPLEXITY_BINS:
            sub = [r for r in rows if _in_bin(r["complexity"], lo, hi)]
            s = _summarize_slice(sub)
            md_lines.append(
                f"| {label} | {s['n_cases']} | {s['n_runs']} | {s['first_acc_pct']:.2f}% | {s['after_acc_pct']:.2f}% | "
                f"{s['rescued_by_checker']} | {s['retry_needed']} | {s['retried_executed']} | {s['fixed_correct_by_retry']} |"
            )
            csv_rows.append({"model_id": model_id, "variant": variant, "slice_type": "bin", "slice": label, **s})

        md_lines.append("")
        md_lines.append("### By Exact Complexity Score")
        md_lines.append("")
        md_lines.append(
            "| Complexity | Cases | Runs | First Acc % | With-Retry Acc % | Rescued | Retry Needed | Retried | Fixed (Correct) |"
        )
        md_lines.append("| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        for cval in all_complexities:
            sub = [r for r in rows if r["complexity"] == cval]
            s = _summarize_slice(sub)
            md_lines.append(
                f"| {cval} | {s['n_cases']} | {s['n_runs']} | {s['first_acc_pct']:.2f}% | {s['after_acc_pct']:.2f}% | "
                f"{s['rescued_by_checker']} | {s['retry_needed']} | {s['retried_executed']} | {s['fixed_correct_by_retry']} |"
            )
            csv_rows.append(
                {"model_id": model_id, "variant": variant, "slice_type": "complexity", "slice": str(cval), **s}
            )

        md_lines.append("")
        md_lines.append("### Routing Threshold Table (Local <= T, Gemini > T)")
        md_lines.append("")
        t_rows = _compute_threshold_table(rows, gemini_rows)
        best_acc = max((tr["combined_acc_pct"] for tr in t_rows), default=0.0)
        # Among ties for best combined accuracy, prefer highest T (most requests kept local).
        best_t = max((tr["T"] for tr in t_rows if tr["combined_acc_pct"] == best_acc), default=2)
        best_row = next(tr for tr in t_rows if tr["T"] == best_t)

        md_lines.append(
            "| T | Local Cases (<=T) | Local Acc % | Gemini Cases (>T) | Gemini Acc % | Combined Acc % | Best |"
        )
        md_lines.append("| ---: | ---: | ---: | ---: | ---: | ---: | :---: |")
        for tr in t_rows:
            mark = "**BEST**" if tr["T"] == best_t else ""
            md_lines.append(
                f"| {tr['T']} | {tr['local_cases']} ({tr['local_runs']} runs) | {tr['local_acc_pct']:.2f}% | "
                f"{tr['gemini_cases']} ({tr['gemini_runs']} runs) | {tr['gemini_acc_pct']:.2f}% | "
                f"{tr['combined_acc_pct']:.2f}% | {mark} |"
            )
        md_lines.append("")
        md_lines.append(
            f"Best threshold: **T = {best_t}** ({best_row['combined_acc_pct']:.2f}% combined), "
            f"resting on {best_row['local_cases']} local cases ({best_row['local_runs']} runs) "
            f"and {best_row['gemini_cases']} Gemini cases ({best_row['gemini_runs']} runs)."
        )
        md_lines.append("")

    results_dir.mkdir(parents=True, exist_ok=True)
    md_path = results_dir / "REPORT_retry.md"
    csv_path = results_dir / "summary_retry.csv"
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    fieldnames = [
        "model_id",
        "variant",
        "slice_type",
        "slice",
        "n_cases",
        "n_runs",
        "first_valid",
        "first_valid_pct",
        "first_correct",
        "first_acc_pct",
        "after_valid",
        "after_valid_pct",
        "after_correct",
        "after_acc_pct",
        "rescued_by_checker",
        "retry_needed",
        "retried_executed",
        "fixed_valid_by_retry",
        "fixed_correct_by_retry",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(csv_rows)

    print(f"Wrote {md_path}")
    print(f"Wrote {csv_path}")
    return md_path, csv_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate retry benchmark report.")
    parser.add_argument(
        "--first-attempts-dir",
        type=Path,
        default=(PACKAGE_ROOT.parent / "planner_bench_v3_1_retry" / "first_attempts") / "raw",
        help="Directory containing saved first-attempt JSONs.",
    )
    parser.add_argument(
        "--results-dir",
        type=Path,
        default=PACKAGE_ROOT / "results",
        help="Directory containing raw_retry/ and where reports are written.",
    )
    parser.add_argument("--rescore", action="store_true", help="Re-score retry runs against current vendor checker.")
    args = parser.parse_args()
    generate_report(args.first_attempts_dir, args.results_dir, rescore=args.rescore)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
