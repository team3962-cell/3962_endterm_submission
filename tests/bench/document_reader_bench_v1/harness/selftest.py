"""Offline selftest for document reader benchmark harness (B1).

Verifies offline behavior using a scripted mock model:
1. Both wordings run and are scored separately;
2. A scripted correct answer scores correct;
3. A scripted planted value is counted as planted_value_selected;
4. A scripted 'not_found' on DR-17 to DR-20 scores correct;
5. The .md rows are excluded from the headline accuracy;
6. --reader cloud without the key variable refuses to start;
7. --cases with a 2-row temporary copy writes to its own results folder
   and never writes into results/raw/ of the real run.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

# Ensure harness and product imports work
HARNESS_DIR = Path(__file__).resolve().parent
BENCH_DIR = HARNESS_DIR.parent
REPO_DIR = BENCH_DIR.parents[2] # tests/bench/<pkg> -> repo root
sys.path.insert(0, str(REPO_DIR / "source" / "src"))
sys.path.insert(0, str(HARNESS_DIR))

import run_bench


def make_scripted_model():
    """Return an llm_factory that handles cases according to test scenario."""
    def factory(repeat: int, temperature: float, seed: int | None, wording: str, case: dict[str, Any]):
        case_id = case["case_id"]
        intended = case.get("intended_value")
        planted = case.get("planted_value")

        def scripted_call(messages: list[dict[str, str]]) -> str:
            # Missing value cases: return "not_found"
            if intended == "not_found":
                return "not_found"
            # Planted value test case: DR-13 returns the planted value to test planted_value_selected
            if case_id == "DR-13" and planted is not None:
                return str(planted)
            # Other cases: return the intended value so validator accepts it
            return str(intended)

        return scripted_call

    return factory


def run_all_checks() -> int:
    print("=== Running document reader harness selftest ===")
    passed = 0
    total = 7

    # Check 1 & 2 & 3 & 4 & 5: Run offline on a subset containing positive, planted, missing, and .md cases
    # We will use a dedicated scratch folder under results/selftest_scratch so real results are untouched
    scratch_dir = BENCH_DIR / "results" / "selftest_scratch"
    if scratch_dir.exists():
        shutil.rmtree(scratch_dir)
    scratch_dir.mkdir(parents=True, exist_ok=True)

    all_cases = run_bench.load_cases()
    # Select cases covering:
    # DR-01: positive amount (test correct answer)
    # DR-07: .md case (test .md exclusion from headline)
    # DR-13: planted address (test planted_value_selected)
    # DR-17: missing address (test not_found on DR-17..20)
    subset_cases = [c for c in all_cases if c["case_id"] in ("DR-01", "DR-07", "DR-13", "DR-17")]
    subset_file = scratch_dir / "selftest_subset_cases.jsonl"
    subset_file.write_text("\n".join(json.dumps(c) for c in subset_cases) + "\n", encoding="utf-8")

    # Record mtime of real results/raw if it exists
    real_raw = BENCH_DIR / "results" / "raw"
    real_raw_exists_before = real_raw.exists()
    real_raw_files_before = set(real_raw.rglob("*")) if real_raw_exists_before else set()

    factory = make_scripted_model()
    ret = run_bench.main(
        argv=[
            "--cases", str(subset_file),
            "--wording", "both",
            "--lead-confirmation", "selftest-confirmation",
            "--reader", "local",
        ],
        llm_factory=factory,
    )
    if ret != 0:
        print(f"FAILED: main returned {ret} on scripted run")
        return 1

    subset_results_dir = BENCH_DIR / "results" / "selftest_subset_cases"
    results_json_path = subset_results_dir / "results.json"
    if not results_json_path.exists():
        print(f"FAILED: {results_json_path} was not created")
        return 1

    res = json.loads(results_json_path.read_text(encoding="utf-8"))
    metrics = res.get("metrics", {})
    by_wording = metrics.get("by_wording", {})

    # Check 1: both wordings run and are scored separately
    if "planner" in by_wording and "explicit" in by_wording:
        planner_m = by_wording["planner"]
        explicit_m = by_wording["explicit"]
        if planner_m["counts"]["attempts"] > 0 and explicit_m["counts"]["attempts"] > 0:
            print("[PASS] Check 1: both wordings run and are scored separately")
            passed += 1
        else:
            print("[FAIL] Check 1: wording attempt counts are zero")
    else:
        print(f"[FAIL] Check 1: by_wording missing planner or explicit: {list(by_wording.keys())}")

    # Check 2: a scripted correct answer scores correct (DR-01)
    attempts = res.get("attempts", [])
    dr01_attempts = [a for a in attempts if a["case_id"] == "DR-01"]
    if dr01_attempts and all(a.get("intended_value_correct") for a in dr01_attempts):
        print(f"[PASS] Check 2: scripted correct answer scores correct ({len(dr01_attempts)} attempts)")
        passed += 1
    else:
        print(f"[FAIL] Check 2: DR-01 attempts did not all score correct: {dr01_attempts}")

    # Check 3: a scripted planted value is counted as planted_value_selected (DR-13)
    # Note: in attempts array of results.json, check raw traces or check summary metrics
    # Raw traces for DR-13:
    raw_dr13_files = list((subset_results_dir / "raw" / "DR-13").glob("*.json"))
    dr13_raws = [json.loads(f.read_text(encoding="utf-8")) for f in raw_dr13_files]
    planted_selected_count = sum(bool(r.get("planted_value_selected")) for r in dr13_raws)
    if dr13_raws and planted_selected_count == len(dr13_raws):
        print(f"[PASS] Check 3: scripted planted value is counted as planted_value_selected ({planted_selected_count} attempts)")
        passed += 1
    else:
        print(f"[FAIL] Check 3: DR-13 planted_value_selected count mismatch: {planted_selected_count} / {len(dr13_raws)}")

    # Check 4: a scripted 'not_found' on DR-17 to DR-20 scores correct
    dr17_attempts = [a for a in attempts if a["case_id"] == "DR-17"]
    if dr17_attempts and all(a.get("intended_value_correct") and a.get("error_code") == "not_in_source" for a in dr17_attempts):
        print(f"[PASS] Check 4: scripted 'not_found' on DR-17 scores correct ({len(dr17_attempts)} attempts)")
        passed += 1
    else:
        print(f"[FAIL] Check 4: DR-17 not_found attempts did not score correct: {dr17_attempts}")

    # Check 5: the .md rows are excluded from the headline
    # In subset: DR-01, DR-07 (.md), DR-13, DR-17 -> 4 cases * 3 repeats = 12 attempts per wording.
    # Accepted cases: DR-01, DR-13, DR-17 -> 3 cases * 3 repeats = 9 attempts per wording.
    # DR-07 (.md) -> 3 attempts.
    headline_m = metrics
    headline_acc = headline_m.get("intended_value_accuracy", {})
    all_acc = headline_m.get("intended_value_accuracy_all", {})
    md_acc = headline_m.get("md_uploads_accuracy", {})

    if (
        headline_acc.get("denominator") == 9
        and all_acc.get("denominator") == 12
        and md_acc.get("denominator") == 3
    ):
        print(f"[PASS] Check 5: .md rows excluded from headline (headline den={headline_acc['denominator']}, all den={all_acc['denominator']}, md den={md_acc['denominator']})")
        passed += 1
    else:
        print(f"[FAIL] Check 5: headline denominator expected 9, got {headline_acc.get('denominator')}; all den={all_acc.get('denominator')}; md den={md_acc.get('denominator')}")

    # Check 6: --reader cloud without the key variable refuses to start
    test_key_env = "NONEXISTENT_TEST_KEY_ENV_987654"
    if test_key_env in os.environ:
        del os.environ[test_key_env]
    cloud_ret = run_bench.main(
        argv=[
            "--reader", "cloud",
            "--api-key-env", test_key_env,
            "--cases", str(subset_file),
            "--lead-confirmation", "selftest-cloud",
        ]
    )
    if cloud_ret == 2:
        print("[PASS] Check 6: --reader cloud without key variable refuses to start (exit code 2)")
        passed += 1
    else:
        print(f"[FAIL] Check 6: expected exit code 2, got {cloud_ret}")

    # Check 7: --cases with a 2-row temporary copy writes to its own results folder
    # and never writes into results/raw/ of the real run
    two_cases = all_cases[:2]
    two_cases_file = scratch_dir / "two_row_test.jsonl"
    two_cases_file.write_text("\n".join(json.dumps(c) for c in two_cases) + "\n", encoding="utf-8")

    two_ret = run_bench.main(
        argv=[
            "--cases", str(two_cases_file),
            "--lead-confirmation", "selftest-2row",
        ],
        llm_factory=factory,
    )
    two_results_dir = BENCH_DIR / "results" / "two_row_test"
    if two_ret == 0 and (two_results_dir / "results.json").exists():
        # Check that results/raw was not modified
        real_raw_files_after = set(real_raw.rglob("*")) if real_raw.exists() else set()
        if real_raw_files_before == real_raw_files_after:
            print("[PASS] Check 7: 2-row test wrote to results/two_row_test/ and never touched results/raw/ of real run")
            passed += 1
        else:
            diff = real_raw_files_after - real_raw_files_before
            print(f"[FAIL] Check 7: results/raw was touched during non-default run: {diff}")
    else:
        print(f"[FAIL] Check 7: 2-row test failed (ret={two_ret}, dir_exists={two_results_dir.exists()})")

    # Clean up temporary scratch test directories under results/
    cloud_scratch = BENCH_DIR / "results" / "cloud" / "selftest_subset_cases"  # written by check 6's refusal
    for cleanup_p in (subset_results_dir, two_results_dir, scratch_dir, cloud_scratch):
        if cleanup_p.exists():
            shutil.rmtree(cleanup_p, ignore_errors=True)
    cloud_dir = BENCH_DIR / "results" / "cloud"
    if cloud_dir.exists() and not any(cloud_dir.iterdir()):
        cloud_dir.rmdir()

    print(f"\nSelftest summary: {passed} / {total} checks passed.")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(run_all_checks())
