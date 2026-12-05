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
        "complexity",
        "valid",
        "correct",
        "acceptable",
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
                    "complexity": r.get("complexity", ""),
                    "valid": "" if r.get("status") == "rate_limited" else str(bool(sc.get("valid"))).lower(),
                    "correct": "" if r.get("status") == "rate_limited" else str(bool(sc.get("correct"))).lower(),
                    "acceptable": "" if r.get("status") == "rate_limited" else str(bool(sc.get("acceptable"))).lower(),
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
        if r.get("status") == "rate_limited":
            continue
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
        acceptable_cnt = sum(1 for r in recs if r.get("score", {}).get("acceptable"))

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
            "acceptable_pct": _pct(acceptable_cnt, n),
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
        "# Planner Benchmark v3 Summary",
        "",
        "Constrained-decoding only (`dag.gbnf` for local llama.cpp models, `dag.schema.json` for Gemini 3.8 Flash).",
        "",
        "## 1. Model and variant comparison",
        "",
        "| Model | Params | Variant | Role | Cases | Valid % | Correct % | Acceptable % | Easy % | Med % | Hard % | Mean Tok In / Out | Mean s | P90 s |",
        "| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]

    for row in rows:
        if row["role"] not in ("baseline", "baseline+winner", "selected_variant"):
            continue
        params = models_meta.get(row["model_id"], {}).get("params", "cloud")
        tok_str = f"{row['mean_prompt_tokens']:.0f} / {row['mean_completion_tokens']:.0f}"
        lines.append(
            f"| `{row['model_id']}` | {params} | `{row['variant']}` | {row['role']} | {row['cases']} | "
            f"{row['valid_pct']:.1f}% | **{row['correct_pct']:.1f}%** | {row['acceptable_pct']:.1f}% | "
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

    lines.extend(["", "## 3. Fixed variant matrix", "", "No pilot selection is used. The model/variant assignments are fixed in `models.json`.", ""])
    out_path.write_text("\n".join(lines), encoding="utf-8")


def write_failures_md(out_path: Path, records: list[dict[str, Any]]) -> None:
    counts: dict[str, int] = {}
    sample_by_type: dict[str, dict[str, Any]] = {}
    total_failed = 0

    for r in records:
        if r.get("rep", 0) != 0:
            continue
        if r.get("status") == "rate_limited":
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


def append_v3_tables(path: Path, records: list[dict[str, Any]], cases: dict[str, dict[str, Any]]) -> None:
    """Append score-level, routing-threshold, acceptable-lens, and quota tables."""
    usable = [r for r in records if r.get("status") != "rate_limited"]
    groups: dict[tuple[str, str, int], list[dict[str, Any]]] = {}
    for r in usable:
        c = cases.get(r.get("case_id"), {})
        if "complexity" in c:
            groups.setdefault((r["model_id"], r["variant"], int(c["complexity"])), []).append(r)
    lines = ["", "## 4. Accuracy by complexity", "", "Correct = exact reference match. Valid = passes protocol, schema, and current checker. Rate-limited attempts are excluded.", "", "| Model | Variant | Score/bin | Cases | Correct % | Valid % |", "| --- | --- | ---: | ---: | ---: | ---: |"]
    for (mid, var, score), rs in sorted(groups.items()):
        lines.append(f"| `{mid}` | `{var}` | {score} | {len(rs)} | {_pct(sum(bool(x.get('score',{}).get('correct')) for x in rs),len(rs)):.1f}% | {_pct(sum(bool(x.get('score',{}).get('valid')) for x in rs),len(rs)):.1f}% |")
    bins = [("0-3", lambda x: x <= 3), ("4-5", lambda x: 4 <= x <= 5), ("6-8", lambda x: 6 <= x <= 8), ("9+", lambda x: x >= 9)]
    lines.extend(["", "### Pooled complexity bins", "", "| Model | Variant | Bin | Cases | Correct % | Valid % |", "| --- | --- | --- | ---: | ---: | ---: |"])
    for mid, var in sorted({(r["model_id"], r["variant"]) for r in usable}):
        for label, pred in bins:
            rs = [r for r in usable if r["model_id"] == mid and r["variant"] == var and r["case_id"] in cases and pred(int(cases[r["case_id"]].get("complexity", 0)))]
            lines.append(f"| `{mid}` | `{var}` | {label} | {len(rs)} | {_pct(sum(bool(x.get('score',{}).get('correct')) for x in rs),len(rs)):.1f}% | {_pct(sum(bool(x.get('score',{}).get('valid')) for x in rs),len(rs)):.1f}% |")
    lines.extend(["", "## 5. Threshold table", "", "For each T, route scores ≤T to the local model and >T to Gemini. Combined accuracy is computed on paired case and repetition rows; counts shown are local-side / cloud-side cases.", ""])
    gem = {(r["case_id"], r.get("rep", 0)): r for r in usable if r["model_id"] == "gemini-3.8-flash" and r["variant"] == "v0_baseline"}
    lines.extend(["| Local model | T | Local share ≤T | Local correct % | Gemini correct % >T | Combined correct % | Decision cases |", "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"])
    local_rows = [r for r in usable if r["model_id"] != "gemini-3.8-flash" and r["variant"] == "v0_baseline"]
    for mid in sorted({r["model_id"] for r in local_rows}):
        rs0 = [r for r in local_rows if r["model_id"] == mid]
        best = None
        vals = []
        for threshold in range(2, 11):
            lo = [r for r in rs0 if int(cases.get(r["case_id"], {}).get("complexity", 0)) <= threshold]
            hi_pairs = [(r, gem.get((r["case_id"], r.get("rep", 0)))) for r in rs0 if int(cases.get(r["case_id"], {}).get("complexity", 0)) > threshold]
            hi = [g for _, g in hi_pairs if g is not None]
            combined_correct = sum(bool(r.get("score", {}).get("correct")) for r in lo) + sum(bool(g.get("score", {}).get("correct")) for g in hi)
            denom = len(lo) + len(hi)
            combined = _pct(combined_correct, denom)
            local_share = _pct(len(lo), len(rs0))
            vals.append((combined, threshold, len(lo), len(hi)))
            if best is None or combined > best[0]: best = (combined, threshold)
        for threshold in range(2, 11):
            lo = [r for r in rs0 if int(cases.get(r["case_id"], {}).get("complexity", 0)) <= threshold]
            hi_pairs = [(r, gem.get((r["case_id"], r.get("rep", 0)))) for r in rs0 if int(cases.get(r["case_id"], {}).get("complexity", 0)) > threshold]
            hi = [g for _, g in hi_pairs if g is not None]
            cc = sum(bool(r.get("score", {}).get("correct")) for r in lo) + sum(bool(g.get("score", {}).get("correct")) for g in hi)
            denom = len(lo) + len(hi)
            mark = " **MAX**" if best and threshold == best[1] else ""
            lines.append(f"| `{mid}` | {threshold}{mark} | {_pct(len(lo),len(rs0)):.1f}% | {_pct(sum(bool(r.get('score',{}).get('correct')) for r in lo),len(lo)):.1f}% | {_pct(sum(bool(g.get('score',{}).get('correct')) for g in hi),len(hi)):.1f}% | {_pct(cc,denom):.1f}% | {len(lo)} + {len(hi)} = {denom} |")
    lines.extend(["", "## 6. Acceptable correctness lens", "", "Acceptable means the plan is valid and its multiset of signing steps matches a reference DAG exactly after argument quote normalization. Extra non-signing reads are allowed. See per-case `acceptable` values in `per_case.csv`.", "", "## 7. Gemini rate limits", "", "| Model | Rate-limited cases |", "| --- | ---: |"])
    for mid in sorted({r["model_id"] for r in records}):
        n = sum(r["model_id"] == mid and r.get("status") == "rate_limited" for r in records)
        lines.append(f"| `{mid}` | {n} |")
    path.write_text(path.read_text(encoding="utf-8") + "\n" + "\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Aggregate planner_bench_v3 results into reports.")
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
    append_v3_tables(args.results_dir / "summary.md", records, rescore_map or {c["id"]: c for c in load_cases(args.cases)})

    print(f"Wrote reports to {args.results_dir} ({len(records)} raw records).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
