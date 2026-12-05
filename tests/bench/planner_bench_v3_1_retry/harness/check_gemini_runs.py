#!/usr/bin/env python3
"""Audit Gemini benchmark JSON files for corruption, missing runs, and truncated output."""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RESULTS = ROOT / "results" / "colab_final_results_contents" / "results"
DEFAULT_CASES = ROOT / "dataset" / "cases.jsonl"
MODEL_ID = "gemini-3.8-flash"
VARIANT = "v0_baseline"


def load_expected(cases_path: Path, reps: int) -> set[tuple[str, int]]:
    cases = [json.loads(line) for line in cases_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return {(case["id"], rep) for case in cases for rep in range(reps)}


def audit(results_dir: Path, expected: set[tuple[str, int]]) -> dict[str, Any]:
    raw_dir = results_dir / "raw" / MODEL_ID / VARIANT
    report: dict[str, Any] = {
        "model": MODEL_ID,
        "variant": VARIANT,
        "raw_dir": str(raw_dir),
        "files_seen": 0,
        "loaded_records": 0,
        "expected_runs": len(expected),
        "missing_runs": [],
        "duplicate_runs": [],
        "invalid_json_files": [],
        "unfinished_tmp_files": [],
        "path_record_mismatches": [],
        "identity_mismatches": [],
        "non_ok_status": [],
        "missing_turns": [],
        "empty_outputs": [],
        "invalid_output_json": [],
        "parsed_field_mismatches": [],
        "score_parse_mismatches": [],
        "provider_max_token_finishes": [],
        "legacy_near_cap_parse_errors": [],
        "token_accounting_mismatches": [],
        "valid_but_incorrect": [],
        "finish_reasons": Counter(),
        "failure_types": Counter(),
    }
    seen: Counter[tuple[str, int]] = Counter()
    if not raw_dir.exists():
        report["missing_directory"] = True
        report["missing_runs"] = [f"{case_id} rep={rep}" for case_id, rep in sorted(expected)]
        return report
    report["unfinished_tmp_files"] = [p.name for p in sorted(raw_dir.glob("*.json.tmp"))]

    for path in sorted(raw_dir.glob("*.json")):
        report["files_seen"] += 1
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            report["invalid_json_files"].append({"file": path.name, "error": str(exc)})
            continue
        report["loaded_records"] += 1
        case_id = str(rec.get("case_id", ""))
        rep = rec.get("rep")
        try:
            rep = int(rep)
        except (TypeError, ValueError):
            report["identity_mismatches"].append({"file": path.name, "case_id": case_id, "rep": rep})
            continue

        key = (case_id, rep)
        seen[key] += 1
        expected_name = f"{case_id}__rep{rep}.json"
        if path.name != expected_name:
            report["path_record_mismatches"].append({"file": path.name, "expected_file": expected_name})
        if key not in expected or rec.get("model_id") != MODEL_ID or rec.get("variant") != VARIANT:
            report["identity_mismatches"].append({
                "file": path.name, "case_id": case_id, "rep": rep,
                "model_id": rec.get("model_id"), "variant": rec.get("variant"),
            })
        if rec.get("status") != "ok":
            report["non_ok_status"].append({
                "case_id": case_id, "rep": rep, "status": rec.get("status"),
                "error_type": rec.get("error_type"), "error_message": rec.get("error_message"),
            })

        turns = rec.get("turns")
        if not isinstance(turns, list) or not turns:
            report["missing_turns"].append({"case_id": case_id, "rep": rep})
            continue
        final = turns[-1] if isinstance(turns[-1], dict) else {}
        finish = str(final.get("finish_reason") or "legacy-missing")
        report["finish_reasons"][finish] += 1
        score = rec.get("score") if isinstance(rec.get("score"), dict) else {}
        failure_type = str(score.get("failure_type") or "missing")
        report["failure_types"][failure_type] += 1

        raw_text = final.get("raw_text")
        if not isinstance(raw_text, str) or not raw_text.strip():
            report["empty_outputs"].append({"case_id": case_id, "rep": rep})
            continue
        try:
            reparsed = json.loads(raw_text)
        except Exception as exc:
            reparsed = None
            report["invalid_output_json"].append({
                "case_id": case_id, "rep": rep, "finish_reason": finish,
                "completion_tokens": final.get("completion_tokens"),
                "error": str(exc), "tail": raw_text[-140:],
            })
        if reparsed is not None and reparsed != final.get("parsed"):
            report["parsed_field_mismatches"].append({"case_id": case_id, "rep": rep})
        if failure_type == "parse_error" and reparsed is not None:
            report["score_parse_mismatches"].append({"case_id": case_id, "rep": rep})
        if finish.upper() in ("MAX_TOKENS", "MAX_OUTPUT_TOKENS"):
            report["provider_max_token_finishes"].append({
                "case_id": case_id, "rep": rep,
                "completion_tokens": final.get("completion_tokens"),
            })
        elif finish == "legacy-missing" and failure_type == "parse_error":
            try:
                tokens = int(final.get("completion_tokens") or 0)
            except (TypeError, ValueError):
                tokens = 0
            if tokens >= 1008:
                report["legacy_near_cap_parse_errors"].append({
                    "case_id": case_id, "rep": rep, "completion_tokens": tokens,
                })

        candidate_tokens = final.get("candidates_tokens")
        thought_tokens = final.get("thoughts_tokens")
        total_tokens = final.get("completion_tokens")
        if candidate_tokens is not None and thought_tokens is not None and total_tokens is not None:
            try:
                if int(candidate_tokens) + int(thought_tokens) != int(total_tokens):
                    report["token_accounting_mismatches"].append({
                        "case_id": case_id, "rep": rep,
                        "candidate_tokens": candidate_tokens,
                        "thoughts_tokens": thought_tokens,
                        "completion_tokens": total_tokens,
                    })
            except (TypeError, ValueError):
                report["token_accounting_mismatches"].append({"case_id": case_id, "rep": rep, "values": [candidate_tokens, thought_tokens, total_tokens]})

        if reparsed is not None and score.get("valid") is True and score.get("correct") is False:
            report["valid_but_incorrect"].append({
                "case_id": case_id, "rep": rep, "failure_type": failure_type,
                "failure_detail": score.get("failure_detail", ""),
            })

    report["missing_runs"] = [f"{case_id} rep={rep}" for case_id, rep in sorted(expected - set(seen))]
    report["duplicate_runs"] = [
        {"case_id": case_id, "rep": rep, "count": count}
        for (case_id, rep), count in sorted(seen.items()) if count > 1
    ]
    for key in ("finish_reasons", "failure_types"):
        report[key] = dict(report[key])
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results-dir", type=Path, default=DEFAULT_RESULTS, help="Results root containing raw/.")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES, help="Expected benchmark cases JSONL.")
    parser.add_argument("--reps", type=int, default=3, help="Expected repetitions per case.")
    parser.add_argument("--output", type=Path, help="Optional path to save the JSON audit report.")
    args = parser.parse_args()

    expected = load_expected(args.cases, args.reps)
    report = audit(args.results_dir, expected)
    summary = {
        "files_seen": report["files_seen"],
        "loaded_records": report["loaded_records"],
        "expected_runs": report["expected_runs"],
        "missing": len(report["missing_runs"]),
        "duplicates": len(report["duplicate_runs"]),
        "invalid_json_files": len(report["invalid_json_files"]),
        "unfinished_tmp_files": len(report["unfinished_tmp_files"]),
        "non_ok_status": len(report["non_ok_status"]),
        "empty_outputs": len(report["empty_outputs"]),
        "invalid_output_json": len(report["invalid_output_json"]),
        "parsed_field_mismatches": len(report["parsed_field_mismatches"]),
        "score_parse_mismatches": len(report["score_parse_mismatches"]),
        "provider_max_token_finishes": len(report["provider_max_token_finishes"]),
        "legacy_near_cap_parse_errors": len(report["legacy_near_cap_parse_errors"]),
        "token_accounting_mismatches": len(report["token_accounting_mismatches"]),
        "valid_but_incorrect": len(report["valid_but_incorrect"]),
        "finish_reasons": report["finish_reasons"],
        "failure_types": report["failure_types"],
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Full report: {args.output}")
    hard_corruption = any(summary[k] for k in (
        "missing", "duplicates", "invalid_json_files", "unfinished_tmp_files", "non_ok_status", "empty_outputs",
        "invalid_output_json", "parsed_field_mismatches", "score_parse_mismatches",
        "token_accounting_mismatches",
    ))
    return 1 if hard_corruption else 0


if __name__ == "__main__":
    raise SystemExit(main())

