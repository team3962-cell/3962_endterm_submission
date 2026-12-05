#!/usr/bin/env python3
"""Run all BENCH5 self-checks inside bench/planner_bench_v3_1_retry/."""

from __future__ import annotations

import csv
import json
import py_compile
import re
import subprocess
import sys
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent.parent.parent
HARNESS_DIR = PACKAGE_ROOT / "harness"
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from report_retry import LOCAL_CONFIGS, generate_report  # noqa: E402
from run_bench import load_cases  # noqa: E402
from run_retry import classify_first_attempt  # noqa: E402
from score import score_case_run  # noqa: E402


def check_py_compile() -> None:
    py_files = sorted((PACKAGE_ROOT / "harness").rglob("*.py"))
    for p in py_files:
        py_compile.compile(str(p), doraise=True)
    print(f"[PASS] py_compile: {len(py_files)} harness Python files compiled cleanly.")


def check_dry_runs() -> None:
    models = ["gemma-4-e4b", "qwen3.5-4b", "qwen3.5-9b", "gemma-4-12b"]
    for mid in models:
        res = subprocess.run(
            [sys.executable, "-I", str(HARNESS_DIR / "run_retry.py"), "--model", mid, "--dry-run", "2"],
            capture_output=True,
            text=True,
            check=True,
        )
        data = json.loads(res.stdout)
        assert len(data) == 2, f"Expected 2 dry-run samples for {mid}, got {len(data)}"
        for item in data:
            last_msg = item["messages"][-1]
            assert last_msg["role"] == "user"
            assert "Your previous output was invalid:" in last_msg["content"]
            assert "Output EXACTLY ONE valid YAML document matching the protocol." in last_msg["content"]
    print(f"[PASS] dry-run 2: all {len(models)} local models printed valid retry messages with no network.")


def check_report_matches_rescore() -> None:
    cases = {c["id"]: c for c in load_cases(PACKAGE_ROOT / "dataset" / "cases.jsonl")}
    md_path, csv_path = generate_report(
        (PACKAGE_ROOT.parent / "planner_bench_v3_1_retry" / "first_attempts") / "raw",
        PACKAGE_ROOT / "results",
    )
    assert md_path.exists() and csv_path.exists()

    with csv_path.open("r", encoding="utf-8") as f:
        rows = {
            (r["model_id"], r["variant"]): r
            for r in csv.DictReader(f)
            if r["slice_type"] == "overall"
        }

    for mid, var in LOCAL_CONFIGS:
        vdir = (PACKAGE_ROOT.parent / "planner_bench_v3_1_retry" / "first_attempts") / "raw" / mid / var
        direct_valid = 0
        direct_correct = 0
        direct_rescued = 0
        direct_retry = 0
        direct_total = 0
        for p in sorted(vdir.glob("*.json")):
            rec = json.loads(p.read_text(encoding="utf-8"))
            case = cases[rec["case_id"]]
            sc = score_case_run(case, rec)
            _, retry_needed, rescued, _ = classify_first_attempt(case, rec)
            direct_total += 1
            if sc.get("valid"):
                direct_valid += 1
            if sc.get("correct"):
                direct_correct += 1
            if rescued:
                direct_rescued += 1
            if retry_needed:
                direct_retry += 1

        row = rows[(mid, var)]
        assert int(row["n_runs"]) == direct_total
        assert int(row["first_valid"]) == direct_valid
        assert int(row["first_correct"]) == direct_correct
        assert int(row["rescued_by_checker"]) == direct_rescued
        assert int(row["retry_needed"]) == direct_retry
        print(
            f"  verified {mid}/{var}: runs={direct_total} valid={direct_valid} "
            f"correct={direct_correct} rescued={direct_rescued} retry_needed={direct_retry}"
        )
    print("[PASS] report_retry.py: first-attempt numbers match direct rescoring.")


def check_no_external_paths() -> None:
    drive_re = re.compile(r"(?<![A-Za-z0-9_])[CD]:[/\\]")
    words = ["Inter" + "IIT", "Down" + "loads"]
    hits: list[str] = []
    for p in sorted(PACKAGE_ROOT.rglob("*")):
        if not p.is_file():
            continue
        if "__pycache__" in p.parts:
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if drive_re.search(text):
            hits.append(f"{p.relative_to(PACKAGE_ROOT)} contains drive path")
        for w in words:
            if w in text:
                hits.append(f"{p.relative_to(PACKAGE_ROOT)} contains {w!r}")
    assert not hits, "External path references found:\n" + "\n".join(hits)
    print("[PASS] no external paths in any package file.")


def check_readme_counts() -> None:
    readme = (PACKAGE_ROOT / "README.md").read_text(encoding="utf-8")
    for count in ("174", "74", "112", "145", "63", "568"):
        assert count in readme, f"Expected retry count {count} in README.md"
    print("[PASS] README.md contains retry call counts for all 5 configurations.")


def main() -> int:
    check_py_compile()
    check_dry_runs()
    check_report_matches_rescore()
    check_no_external_paths()
    check_readme_counts()
    print("ALL BENCH5 SELF-CHECKS PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
