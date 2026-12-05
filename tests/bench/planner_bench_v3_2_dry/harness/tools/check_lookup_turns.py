#!/usr/bin/env python3
"""Check how lookup turns look in first_attempts/raw/."""

from __future__ import annotations

import json
import sys
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent.parent.parent
HARNESS_DIR = PACKAGE_ROOT / "harness"
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from run_bench import _simulate_lookup_reply, load_cases  # noqa: E402


def main() -> int:
    cases = {c["id"]: c for c in load_cases(PACKAGE_ROOT / "dataset" / "cases.jsonl")}
    raw_root = (PACKAGE_ROOT.parent / "planner_bench_v3_1_retry" / "first_attempts") / "raw" / "gemma-4-12b" / "v1_small_model"
    shown = 0
    for p in sorted(raw_root.glob("*.json")):
        rec = json.loads(p.read_text(encoding="utf-8"))
        if len(rec.get("turns", [])) > 1:
            case = cases[rec["case_id"]]
            print(f"=== {p.name} ===")
            print("registry:", case.get("lookup", {}).get("registry", {}))
            for t in rec["turns"]:
                print(f"  turn {t['turn']}: {t['raw_text'][:120]!r}")
                if (t.get("parsed") or {}).get("action") == "lookup":
                    print("  sim_reply:", _simulate_lookup_reply(case, t["parsed"]))
            shown += 1
            if shown >= 3:
                break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
