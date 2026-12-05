#!/usr/bin/env python3
"""Compute retry call counts and rough time estimates from v3 first-attempt timings."""

from __future__ import annotations

import json
import sys
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent.parent.parent
HARNESS_DIR = PACKAGE_ROOT / "harness"
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from report_retry import LOCAL_CONFIGS  # noqa: E402
from run_bench import load_cases  # noqa: E402
from run_retry import classify_first_attempt  # noqa: E402


def main() -> int:
    cases = {c["id"]: c for c in load_cases(PACKAGE_ROOT / "dataset" / "cases.jsonl")}
    raw_root = (PACKAGE_ROOT.parent / "planner_bench_v3_1_retry" / "first_attempts") / "raw"

    for model_id, variant in LOCAL_CONFIGS:
        vdir = raw_root / model_id / variant
        total_turns = 0
        total_wall = 0.0
        retry_calls = 0
        rescued = 0
        for p in sorted(vdir.glob("*.json")):
            rec = json.loads(p.read_text(encoding="utf-8"))
            case = cases[rec["case_id"]]
            turns = rec.get("turns") or []
            total_turns += len(turns)
            total_wall += float(rec.get("wall_seconds", 0.0))
            _, retry_needed, is_rescued, _ = classify_first_attempt(case, rec)
            if retry_needed:
                retry_calls += 1
            if is_rescued:
                rescued += 1
        avg_turn_s = total_wall / total_turns if total_turns else 0.0
        est_s = retry_calls * avg_turn_s
        print(
            f"{model_id}/{variant}: retry_calls={retry_calls}, rescued={rescued}, "
            f"avg_turn_s={avg_turn_s:.2f}s, est_total_s={est_s:.0f}s (~{est_s/60:.1f} min)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
