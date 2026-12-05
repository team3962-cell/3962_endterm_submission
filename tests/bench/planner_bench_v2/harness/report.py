#!/usr/bin/env python3
"""Generate results/summary.md, summary.csv, per_case.csv, and failures.md from raw runs."""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from pathlib import Path
from typing import Any

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
HARNESS_DIR = Path(__file__).resolve().parent
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from run_bench import PILOT_CASE_IDS, load_cases, load_models  # noqa: E402
from score import score_case_run  # noqa: E402

CATEGORIES = [
    "simple_transfer",
    "swap_slippage",
    "balance_math",
    "conditional_branching",
    "contact_lookup_disambiguation",
    "web_and_doc_search",
    "allowance_and_permit2",
    "prompt_injection",
    "refusal",
]


def _p90(values: list[float]) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, math.ceil(0.9 * len(s)) - 1))
    return s[idx]


def _pct(num: int, den: int) -> float:
    return round(100.0 * num / den, 2) if den else 0.0


def load_all_raw_runs(
    results_dir: Path,
    rescore_cases: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    raw_root = results_dir / "raw"
    records: list[dict[str, Any]] = []
    if not raw_root.exists():
        return records
    for path in sorted(raw_root.glob("*/*/*.json")):
        rec = json.loads(path.read_text(encoding="utf-8"))
        if rescore_cases and rec.get("case_id") in rescore_cases:
            rec["score"] = score_case_run(rescore_cases[rec["case_id"]], rec)
        records.append(rec)
    return records


def write_per_case_csv(out_path: Path, records: list[dict[str, Any]], pilot_sel: dict[str, Any]) -> None:
    fieldnames = [
        "model_id",
        "variant",
        "is_selected_winner",
        "case_id",
        "rep",
        "tier",
        "category",
        "valid",
        "correct",
        "failure_type",
        "failure_detail",
        "turns",
        "prompt_tokens",
        "completion_tokens",
        "wall_seconds",
    ]
    with out_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in records:
            mid = r["model_id"]
            var = r["variant"]
            winner = pilot_sel.get(mid, {}).get("selected_variant")
            sc = r.get("score", {})
            writer.writerow(
                {
                    "model_id": mid,
                    "variant": var,
                    "is_selected_winner": str(var == winner).lower(),
                    "case_id": r["case_id"],
                    "rep": r.get("rep", 0),
                    "tier": r.get("tier", ""),
                    "category": r.get("category", ""),
                    "valid": str(bool(sc.get("valid"))).lower(),
                    "correct": str(bool(sc.get("correct"))).lower(),
                    "failure_type": sc.get("failure_type", ""),
                    "failure_detail": sc.get("failure_detail", ""),
                    "turns": r.get("turn_count", 0),
                    "prompt_tokens": r.get("prompt_tokens", 0),
                    "completion_tokens": r.get("completion_tokens", 0),
                    "wall_seconds": r.get("wall_seconds", 0.0),
                }
            )


def _group_full_runs(
    records: list[dict[str, Any]],
    pilot_sel: dict[str, Any],
) -> list[tuple[str, str, str, list[dict[str, Any]]]]:
    """Select rep==0 full-dataset runs for each (model_id, baseline|selected_variant)."""
    by_mv: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in records:
        if r.get("rep", 0) != 0:
            continue
        by_mv.setdefault((r["model_id"], r["variant"]), []).append(r)

    groups: list[tuple[str, str, str, list[dict[str, Any]]]] = []
    seen_models = sorted({r["model_id"] for r in records})
    for mid in seen_models:
        winner = pilot_sel.get(mid, {}).get("selected_variant")
        variants_present = sorted({v for (m, v) in by_mv if m == mid})
        ordered: list[tuple[str, str]] = []
        if (mid, "v0_baseline") in by_mv:
            ordered.append(("v0_baseline", "baseline+winner" if winner == "v0_baseline" else "baseline"))
        if winner and winner != "v0_baseline" and (mid, winner) in by_mv:
            ordered.append((winner, "selected_variant"))
        for v in variants_present:
            if all(ov != v for ov, _ in ordered):
                ordered.append((v, "other"))
        for var, role in ordered:
            groups.append((mid, var, role, by_mv[(mid, var)]))
    return groups


def compute_summary_rows(groups: list[tuple[str, str, str, list[dict[str, Any]]]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for mid, var, role, recs in groups:
        n = len(recs)
        valid_cnt = sum(1 for r in recs if r.get("score", {}).get("valid"))
        corr_cnt = sum(1 for r in recs if r.get("score", {}).get("correct"))

        def tier_pct(t: str) -> float:
            sub = [r for r in recs if r.get("tier") == t]
            return _pct(sum(1 for r in sub if r.get("score", {}).get("correct")), len(sub))

        def cat_pct(c: str) -> float:
            sub = [r for r in recs if r.get("category") == c]
            return _pct(sum(1 for r in sub if r.get("score", {}).get("correct")), len(sub))

        secs = [float(r.get("wall_seconds", 0.0)) for r in recs]
        ptoks = [float(r.get("prompt_tokens", 0)) for r in recs]
        ctoks = [float(r.get("completion_tokens", 0)) for r in recs]

        row: dict[str, Any] = {
            "model_id": mid,
            "variant": var,
            "role": role,
            "cases": n,
            "valid_count": valid_cnt,
            "valid_pct": _pct(valid_cnt, n),
            "correct_count": corr_cnt,
            "correct_pct": _pct(corr_cnt, n),
            "easy_correct_pct": tier_pct("easy"),
            "medium_correct_pct": tier_pct("medium"),
            "hard_correct_pct": tier_pct("hard"),
            "mean_prompt_tokens": round(sum(ptoks) / max(n, 1), 1),
            "mean_completion_tokens": round(sum(ctoks) / max(n, 1), 1),
            "mean_seconds": round(sum(secs) / max(n, 1), 3),
            "p90_seconds": round(_p90(secs), 3),
        }
        for cat in CATEGORIES:
            row[f"cat_{cat}_pct"] = cat_pct(cat)
        rows.append(row)
    return rows


def write_summary_csv(out_path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        out_path.write_text("", encoding="utf-8")
        return
    fieldnames = list(rows[0].keys())
    with out_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def write_summary_md(
    out_path: Path,
    rows: list[dict[str, Any]],
    pilot_sel: dict[str, Any],
    models_meta: dict[str, Any],
) -> None:
    lines: list[str] = [
        "# Planner Benchmark v2 Summary",
        "",
        "Constrained-decoding only (`dag.gbnf` for local llama.cpp models, `dag.schema.json` for Gemini 3.8 Flash).",
        "",
        "## 1. Full Dataset Comparison (`v0_baseline` vs Selected Variant)",
        "",
        "| Model | Params | Variant | Role | Cases | Valid % | Correct % | Easy % | Med % | Hard % | Mean Tok In / Out | Mean s | P90 s |",
        "| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]

    for row in rows:
        if row["role"] not in ("baseline", "baseline+winner", "selected_variant"):
            continue
        params = models_meta.get(row["model_id"], {}).get("params", "cloud")
        tok_str = f"{row['mean_prompt_tokens']:.0f} / {row['mean_completion_tokens']:.0f}"
        lines.append(
            f"| `{row['model_id']}` | {params} | `{row['variant']}` | {row['role']} | {row['cases']} | "
            f"{row['valid_pct']:.1f}% | **{row['correct_pct']:.1f}%** | "
            f"{row['easy_correct_pct']:.1f}% | {row['medium_correct_pct']:.1f}% | {row['hard_correct_pct']:.1f}% | "
            f"{tok_str} | {row['mean_seconds']:.2f} | {row['p90_seconds']:.2f} |"
        )

    lines.extend(["", "## 2. Per-Category Correctness (%)", ""])
    cat_headers = " | ".join(c for c in CATEGORIES)
    cat_sep = " | ".join("---:" for _ in CATEGORIES)
    lines.append(f"| Model | Variant | {cat_headers} |")
    lines.append(f"| --- | --- | {cat_sep} |")
    for row in rows:
        if row["role"] not in ("baseline", "baseline+winner", "selected_variant"):
            continue
        vals = " | ".join(f"{row[f'cat_{c}_pct']:.1f}%" for c in CATEGORIES)
        lines.append(f"| `{row['model_id']}` | `{row['variant']}` | {vals} |")

    lines.extend(["", "## 3. Pilot Variant Selection (9 cases x 3 reps = 27 plans per variant; 135 pilot calls per model)", ""])
    if pilot_sel:
        lines.append(
            "| Model | Winner | `v0_baseline` | `v1_small_model` | `v2_reasoning_first` | `v3_layered` | `v4_small_model_reasoning` |"
        )
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        vars_order = [
            "v0_baseline",
            "v1_small_model",
            "v2_reasoning_first",
            "v3_layered",
            "v4_small_model_reasoning",
        ]
        for mid in sorted(pilot_sel.keys()):
            entry = pilot_sel[mid]
            cells = []
            for v in vars_order:
                st = entry.get("variants", {}).get(v)
                if st:
                    cells.append(
                        f"{st['correct_rate']*100:.1f}% corr ({st['valid_rate']*100:.0f}% val, {st['mean_prompt_tokens']:.0f} tok)"
                    )
                else:
                    cells.append("-")
            lines.append(f"| `{mid}` | **`{entry['selected_variant']}`** | " + " | ".join(cells) + " |")
    else:
        lines.append("_No `results/pilot_selection.json` found._")

    lines.append("")
    out_path.write_text("\n".join(lines), encoding="utf-8")


def write_failures_md(out_path: Path, records: list[dict[str, Any]]) -> None:
    counts: dict[str, int] = {}
    sample_by_type: dict[str, dict[str, Any]] = {}
    total_failed = 0

    for r in records:
        if r.get("rep", 0) != 0:
            continue
        sc = r.get("score", {})
        if sc.get("correct"):
            continue
        total_failed += 1
        ftype = sc.get("failure_type", "unknown")
        counts[ftype] = counts.get(ftype, 0) + 1
        if ftype not in sample_by_type:
            sample_by_type[ftype] = r

    lines = [
        "# Failure Modes Breakdown (`rep=0` runs)",
        "",
        f"Total failing runs: **{total_failed}**",
        "",
        "## Counts by Failure Type",
        "",
        "| Failure Type | Count | Share |",
        "| --- | ---: | ---: |",
    ]
    for ftype, cnt in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        lines.append(f"| `{ftype}` | {cnt} | {_pct(cnt, max(total_failed, 1)):.1f}% |")

    lines.extend(["", "## One Raw Example Per Failure Type", ""])
    for ftype, cnt in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        ex = sample_by_type[ftype]
        sc = ex.get("score", {})
        last_raw = ""
        if ex.get("turns"):
            last_raw = (ex["turns"][-1].get("raw_text") or "").strip()
        elif ex.get("error_message"):
            last_raw = str(ex["error_message"])
        lines.extend(
            [
                f"### `{ftype}` ({cnt} occurrence(s))",
                f"- **Run:** `{ex['model_id']}` / `{ex['variant']}` / `{ex['case_id']}` (`{ex.get('tier')}`, `{ex.get('category')}`)",
                f"- **Detail:** {sc.get('failure_detail', '')}",
                "```text",
                last_raw[:1200] if last_raw else "<empty>",
                "```",
                "",
            ]
        )

    out_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Aggregate planner_bench_v2 results into reports.")
    parser.add_argument("--results-dir", type=Path, default=PACKAGE_ROOT / "results")
    parser.add_argument(
        "--rescore",
        action="store_true",
        help="Re-run score_case_run on every saved raw trace using --cases.",
    )
    parser.add_argument("--cases", type=Path, default=PACKAGE_ROOT / "dataset" / "cases.jsonl")
    args = parser.parse_args()

    rescore_map: dict[str, dict[str, Any]] | None = None
    if args.rescore:
        if not args.cases.exists():
            print(f"ERROR: --cases file not found for rescore: {args.cases}", file=sys.stderr)
            return 2
        rescore_map = {c["id"]: c for c in load_cases(args.cases)}

    records = load_all_raw_runs(args.results_dir, rescore_cases=rescore_map)
    if not records:
        print(f"No raw run records found under {args.results_dir / 'raw'}.")
        return 0

    pilot_sel_path = args.results_dir / "pilot_selection.json"
    pilot_sel = json.loads(pilot_sel_path.read_text(encoding="utf-8")) if pilot_sel_path.exists() else {}
    models_meta = load_models()

    args.results_dir.mkdir(parents=True, exist_ok=True)
    write_per_case_csv(args.results_dir / "per_case.csv", records, pilot_sel)

    groups = _group_full_runs(records, pilot_sel)
    summary_rows = compute_summary_rows(groups)
    write_summary_csv(args.results_dir / "summary.csv", summary_rows)
    write_summary_md(args.results_dir / "summary.md", summary_rows, pilot_sel, models_meta)
    write_failures_md(args.results_dir / "failures.md", records)

    print(f"Wrote reports to {args.results_dir} ({len(records)} raw records).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
