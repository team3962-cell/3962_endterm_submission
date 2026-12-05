#!/usr/bin/env python3
"""Inspect first_attempts/raw/ rescoring results and failure types."""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent.parent.parent
HARNESS_DIR = PACKAGE_ROOT / "harness"
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from run_bench import load_cases  # noqa: E402
from score import score_case_run  # noqa: E402


def main() -> int:
    cases = {c["id"]: c for c in load_cases(PACKAGE_ROOT / "dataset" / "cases.jsonl")}
    raw_root = (PACKAGE_ROOT.parent / "planner_bench_v3_1_retry" / "first_attempts") / "raw"

    for model_dir in sorted(raw_root.iterdir()):
        if not model_dir.is_dir():
            continue
        for var_dir in sorted(model_dir.iterdir()):
            if not var_dir.is_dir():
                continue
            total = 0
            old_valid = 0
            new_valid = 0
            rescued = 0
            new_invalid_types: Counter[str] = Counter()
            old_invalid_types: Counter[str] = Counter()
            reps: Counter[int] = Counter()
            for p in sorted(var_dir.glob("*.json")):
                rec = json.loads(p.read_text(encoding="utf-8"))
                total += 1
                reps[rec.get("rep", -1)] += 1
                old_sc = rec.get("score") or {}
                if old_sc.get("valid"):
                    old_valid += 1
                else:
                    old_invalid_types[old_sc.get("failure_type", "?")] += 1
                case = cases[rec["case_id"]]
                new_sc = score_case_run(case, rec)
                if new_sc.get("valid"):
                    new_valid += 1
                    if not old_sc.get("valid"):
                        rescued += 1
                else:
                    new_invalid_types[new_sc.get("failure_type", "?")] += 1
            print(
                f"{model_dir.name}/{var_dir.name}: total={total} reps={dict(reps)} "
                f"old_valid={old_valid} new_valid={new_valid} rescued={rescued} "
                f"new_invalid={total - new_valid}"
            )
            if new_invalid_types:
                print(f"  new_invalid_types: {dict(new_invalid_types)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
