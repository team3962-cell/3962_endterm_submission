#!/usr/bin/env python3
"""Extract prompt complexity metrics for all cases in dataset/cases.jsonl.

Generates:
  - dataset/prompt_complexity.csv
  - dataset/prompt_complexity.json

Also exposes `compute_case_complexity(case)` for reuse by scripts/aggregate_results.py.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path
from typing import Any, Dict, List

PLACEHOLDER_RE = re.compile(r"<([a-zA-Z][a-zA-Z0-9_]*_\d+)>")
USER_TAG_RE = re.compile(r"<user>(.*?)</user>", re.IGNORECASE | re.DOTALL)

CONDITION_PHRASES: tuple[str, ...] = (
    "else if",
    "if",
    "else",
    "otherwise",
    "whether",
    "in every case",
    "more than",
    "above",
    "exceeds",
    "at least",
    "below",
    "less than",
    "then",
    "afterwards",
    "what is left",
    "split",
    "equally",
)

STRICT_BRANCH_PHRASES: tuple[str, ...] = (
    "else if",
    "if",
    "else",
    "otherwise",
    "whether",
    "in every case",
    "more than",
    "above",
    "exceeds",
    "at least",
    "below",
    "less than",
)


def _build_phrase_regex(phrases: tuple[str, ...]) -> re.Pattern[str]:
    # Sort longest-match-first so multi-word phrases like "else if" match before "else"/"if".
    ordered = sorted(phrases, key=lambda p: (-len(p.split()), -len(p)))
    alts = [r"\s+".join(re.escape(tok) for tok in phrase.split()) for phrase in ordered]
    return re.compile(r"\b(?:" + "|".join(alts) + r")\b", re.IGNORECASE)


CONDITION_WORDS_RE = _build_phrase_regex(CONDITION_PHRASES)
STRICT_BRANCH_RE = _build_phrase_regex(STRICT_BRANCH_PHRASES)

CSV_COLUMNS = [
    "case_id",
    "tier",
    "expected_final",
    "unique_placeholders",
    "placeholder_occurrences",
    "placeholders_list",
    "condition_words_count",
    "condition_words_list",
    "strict_branch_words_count",
    "strict_branch_words_list",
    "placeholders_plus_cond_words",
    "occ_plus_strict_branch",
    "num_ref_nodes",
]


def extract_user_text(user_message: str) -> str:
    """Return text inside <user>...</user>, falling back to user_message if tag missing."""
    matches = USER_TAG_RE.findall(user_message or "")
    if matches:
        return "\n".join(matches)
    return user_message or ""


def _normalize_match(raw: str) -> str:
    return re.sub(r"\s+", " ", raw.strip().lower())


def compute_case_complexity(case: Dict[str, Any]) -> Dict[str, Any]:
    """Compute prompt complexity metrics for a single dataset case dict."""
    user_message = case.get("user_message", "") or ""
    all_placeholders = [f"<{m}>" for m in PLACEHOLDER_RE.findall(user_message)]
    unique_placeholders_list = list(dict.fromkeys(all_placeholders))

    user_inner = extract_user_text(user_message)
    cond_matches = [_normalize_match(m) for m in CONDITION_WORDS_RE.findall(user_inner)]
    strict_matches = [_normalize_match(m) for m in STRICT_BRANCH_RE.findall(user_inner)]

    ref_dag = (case.get("reference") or {}).get("mode_a_dag")
    num_ref_nodes = len(ref_dag) if isinstance(ref_dag, list) else 0

    unique_placeholders = len(unique_placeholders_list)
    placeholder_occurrences = len(all_placeholders)
    condition_words_count = len(cond_matches)
    strict_branch_words_count = len(strict_matches)

    return {
        "case_id": case["id"],
        "tier": case.get("tier", ""),
        "expected_final": case.get("expected_final", ""),
        "unique_placeholders": unique_placeholders,
        "placeholder_occurrences": placeholder_occurrences,
        "placeholders_list": unique_placeholders_list,
        "condition_words_count": condition_words_count,
        "condition_words_list": cond_matches,
        "strict_branch_words_count": strict_branch_words_count,
        "strict_branch_words_list": strict_matches,
        "placeholders_plus_cond_words": unique_placeholders + condition_words_count,
        "occ_plus_strict_branch": placeholder_occurrences + strict_branch_words_count,
        "num_ref_nodes": num_ref_nodes,
    }


def load_cases(dataset_path: Path) -> List[Dict[str, Any]]:
    cases: List[Dict[str, Any]] = []
    with dataset_path.open("r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if s:
                cases.append(json.loads(s))
    return cases


def write_outputs(
    rows: List[Dict[str, Any]],
    csv_path: Path,
    json_path: Path,
) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for r in rows:
            csv_row = dict(r)
            csv_row["placeholders_list"] = ";".join(r["placeholders_list"])
            csv_row["condition_words_list"] = ";".join(r["condition_words_list"])
            csv_row["strict_branch_words_list"] = ";".join(r["strict_branch_words_list"])
            writer.writerow({c: csv_row[c] for c in CSV_COLUMNS})

    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract prompt complexity metrics from dataset/cases.jsonl.")
    parser.add_argument("--dataset", default="dataset/cases.jsonl")
    parser.add_argument("--csv-out", default="dataset/prompt_complexity.csv")
    parser.add_argument("--json-out", default="dataset/prompt_complexity.json")
    args = parser.parse_args()

    cases = load_cases(Path(args.dataset))
    rows = [compute_case_complexity(c) for c in cases]
    write_outputs(rows, Path(args.csv_out), Path(args.json_out))
    print(f"[extract_complexity] Processed {len(rows)} cases -> {args.csv_out}, {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
