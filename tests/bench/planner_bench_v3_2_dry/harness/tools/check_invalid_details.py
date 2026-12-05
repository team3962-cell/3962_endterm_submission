#!/usr/bin/env python3
"""Verify _validate_turn vs score.py across all 5 local configurations."""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent.parent.parent
HARNESS_DIR = PACKAGE_ROOT / "harness"
VENDOR_DIR = PACKAGE_ROOT / "vendor"
for p in (str(HARNESS_DIR), str(VENDOR_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from access_layer.dag import DictEntry  # noqa: E402
from access_layer.front.planner import _TurnError, _validate_turn  # noqa: E402
from run_bench import load_cases  # noqa: E402
from score import _build_dict_entries, score_case_run  # noqa: E402


def _entries_for_case(case: dict) -> tuple[list[DictEntry], dict[str, DictEntry]]:
    entries_map = _build_dict_entries(case.get("dict", {}))
    for meta in case.get("lookup", {}).get("registry", {}).values():
        for key in ("address", "choice"):
            ph = meta.get(key)
            if isinstance(ph, str) and ph.startswith("<") and ph not in entries_map:
                entries_map[ph] = DictEntry(placeholder=ph, value="0x" + "0" * 40, origins={"address_book"})
    return list(entries_map.values()), entries_map


def main() -> int:
    cases = {c["id"]: c for c in load_cases(PACKAGE_ROOT / "dataset" / "cases.jsonl")}
    raw_root = (PACKAGE_ROOT.parent / "planner_bench_v3_1_retry" / "first_attempts") / "raw"

    for model_dir in sorted(raw_root.iterdir()):
        if not model_dir.is_dir() or model_dir.name == "gemini-3.8-flash":
            continue
        for var_dir in sorted(model_dir.iterdir()):
            counts: Counter[str] = Counter()
            for p in sorted(var_dir.glob("*.json")):
                rec = json.loads(p.read_text(encoding="utf-8"))
                case = cases[rec["case_id"]]
                sc = score_case_run(case, rec)
                turns = rec.get("turns", [])
                final_raw = turns[-1].get("raw_text", "") if turns else ""
                entries, entries_map = _entries_for_case(case)
                attachments = set(case.get("attachments", []))
                try:
                    _validate_turn(final_raw, entries, entries_map, {}, attachments, "")
                    vt_err = False
                except _TurnError:
                    vt_err = True
                except Exception as exc:
                    vt_err = True
                    print(f"NON-TURN-ERR {p.name}: {type(exc).__name__}: {exc}")

                if sc["valid"]:
                    if vt_err:
                        counts["score_valid_but_vt_err"] += 1
                    else:
                        counts["both_valid"] += 1
                else:
                    ft = sc["failure_type"]
                    if ft.startswith("protocol_"):
                        counts[f"protocol_vt_{'err' if vt_err else 'ok'}"] += 1
                    else:
                        counts[f"nonproto_vt_{'err' if vt_err else 'ok'}"] += 1
            print(f"{model_dir.name}/{var_dir.name}: {dict(counts)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
