#!/usr/bin/env python3
"""Pilot variant selector: evaluates all 5 prompt variants on the 9 fixed pilot cases (x3 reps = 27 plans/variant)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
HARNESS_DIR = Path(__file__).resolve().parent
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from run_bench import (  # noqa: E402
    ALL_VARIANTS,
    PILOT_CASE_IDS,
    load_cases,
    load_models,
    run_suite,
)


def summarize_pilot_records(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Aggregate pilot records by variant and compute selection metrics."""
    by_var: dict[str, list[dict[str, Any]]] = {}
    for rec in records:
        by_var.setdefault(rec["variant"], []).append(rec)

    table: dict[str, dict[str, Any]] = {}
    for variant, recs in by_var.items():
        n = len(recs)
        valid_cnt = sum(1 for r in recs if r.get("score", {}).get("valid"))
        correct_cnt = sum(1 for r in recs if r.get("score", {}).get("correct"))
        mean_ptok = sum(float(r.get("prompt_tokens", 0)) for r in recs) / max(n, 1)
        mean_ctok = sum(float(r.get("completion_tokens", 0)) for r in recs) / max(n, 1)
        mean_s = sum(float(r.get("wall_seconds", 0.0)) for r in recs) / max(n, 1)
        table[variant] = {
            "runs": n,
            "valid_count": valid_cnt,
            "valid_rate": round(valid_cnt / max(n, 1), 6),
            "correct_count": correct_cnt,
            "correct_rate": round(correct_cnt / max(n, 1), 6),
            "mean_prompt_tokens": round(mean_ptok, 2),
            "mean_completion_tokens": round(mean_ctok, 2),
            "mean_seconds": round(mean_s, 3),
        }
    return table


def choose_winner(table: dict[str, dict[str, Any]]) -> str:
    """Pick winning variant: highest correct_rate -> valid_rate -> fewest prompt tokens."""
    if not table:
        raise ValueError("Cannot choose winner from empty pilot table.")
    return max(
        sorted(table.keys()),
        key=lambda v: (
            table[v]["correct_rate"],
            table[v]["valid_rate"],
            -table[v]["mean_prompt_tokens"],
        ),
    )


def select_winner_for_model(
    model_id: str,
    pilot_records: list[dict[str, Any]],
    results_dir: Path | None = None,
) -> dict[str, Any]:
    """Compute pilot summary, pick winner, and persist in results/pilot_selection.json."""
    res_dir = results_dir or (PACKAGE_ROOT / "results")
    res_dir.mkdir(parents=True, exist_ok=True)
    sel_path = res_dir / "pilot_selection.json"

    table = summarize_pilot_records(pilot_records)
    winner = choose_winner(table)
    entry = {
        "model_id": model_id,
        "pilot_case_ids": PILOT_CASE_IDS,
        "selected_variant": winner,
        "variants": table,
    }

    all_sel: dict[str, Any] = {}
    if sel_path.exists():
        all_sel = json.loads(sel_path.read_text(encoding="utf-8"))
    all_sel[model_id] = entry
    tmp = sel_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(all_sel, indent=2), encoding="utf-8")
    tmp.replace(sel_path)
    return entry


def load_pilot_records_from_disk(model_id: str, results_dir: Path | None = None) -> list[dict[str, Any]]:
    raw_dir = (results_dir or (PACKAGE_ROOT / "results")) / "raw" / model_id
    records: list[dict[str, Any]] = []
    for variant in ALL_VARIANTS:
        vdir = raw_dir / variant
        if not vdir.exists():
            continue
        for cid in PILOT_CASE_IDS:
            for path in sorted(vdir.glob(f"{cid}__rep*.json")):
                records.append(json.loads(path.read_text(encoding="utf-8")))
    return records


def main() -> int:
    parser = argparse.ArgumentParser(description="Run or compute pilot prompt variant selection for a model.")
    parser.add_argument("--model", required=True, help="Model id from models.json.")
    parser.add_argument("--endpoint", default="http://127.0.0.1:8080/v1/chat/completions")
    parser.add_argument("--cases", type=Path, default=PACKAGE_ROOT / "dataset" / "seed_cases.jsonl")
    parser.add_argument("--reps", type=int, default=3)
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--skip-cloud-seed", action="store_true")
    parser.add_argument(
        "--from-raw",
        action="store_true",
        help="Do not call model; compute winner purely from existing pilot JSON files under results/raw/.",
    )
    args = parser.parse_args()

    models = load_models()
    if args.model not in models:
        print(f"ERROR: Unknown model {args.model!r}.", file=sys.stderr)
        return 2

    if args.from_raw:
        pilot_records = load_pilot_records_from_disk(args.model)
        if not pilot_records:
            print(f"ERROR: No pilot raw files found for {args.model}.", file=sys.stderr)
            return 2
    else:
        cases = [c for c in load_cases(args.cases) if c["id"] in PILOT_CASE_IDS]
        if len(cases) != len(PILOT_CASE_IDS):
            print(f"ERROR: Expected pilot IDs {PILOT_CASE_IDS} in {args.cases}.", file=sys.stderr)
            return 2
        pilot_records = run_suite(
            model_cfg=models[args.model],
            variants=ALL_VARIANTS,
            cases=cases,
            reps=args.reps,
            endpoint=args.endpoint,
            timeout_s=args.timeout,
            overwrite=args.overwrite,
            skip_cloud_seed=args.skip_cloud_seed,
        )

    entry = select_winner_for_model(args.model, pilot_records)
    print(f"\nPilot selection for {args.model}: winner = {entry['selected_variant']}")
    for var, stats in sorted(entry["variants"].items()):
        print(
            f"  {var:26s} correct={stats['correct_count']}/{stats['runs']} ({stats['correct_rate']*100:5.1f}%) "
            f"valid={stats['valid_count']}/{stats['runs']} ({stats['valid_rate']*100:5.1f}%) "
            f"ptok={stats['mean_prompt_tokens']:.1f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
