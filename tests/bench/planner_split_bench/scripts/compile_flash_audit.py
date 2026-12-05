#!/usr/bin/env python3
"""Compile Hydrogen High audits and benchmark gemini-3.8-flash-medium raw drafts.

Reads:
  - dataset/cases.jsonl
  - scratch/draft_{low1,low2,high1,high2,proto}.json
  - scratch/hh_audit_{1..10}.json

Evaluates gemini-3.8-flash-medium strictly against the corrected primary ground-truth
references and Hydrogen High audit findings (marking any case/mode with a discrepancy
or divergence from the primary reference as WRONG, without passing it via
accepted_variants).

Outputs:
  - results/flash_3_8_benchmark.json
  - results/flash_3_8_audit.md
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import score  # noqa: E402
from scripts.extract_complexity import compute_case_complexity  # noqa: E402

DRAFT_SHARDS = ("low1", "low2", "high1", "high2", "proto")
TIER_ORDER = ("low", "high", "protocol", "all")
FLASH_MODES = ("mode_a", "mode_b_planner", "mode_b_ref_builder", "mode_b_e2e")
COMPLEXITY_BUCKETS: List[Tuple[str, int, Optional[int]]] = [
    ("<=5", 0, 5),
    ("6-9", 6, 9),
    ("10-14", 10, 14),
    ("15+", 15, None),
]


def complexity_bucket(score_val: int) -> str:
    for label, lo, hi in COMPLEXITY_BUCKETS:
        if score_val >= lo and (hi is None or score_val <= hi):
            return label
    return "15+"


def compute_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_dataset(path: Path) -> List[Dict[str, Any]]:
    cases: List[Dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if s:
                cases.append(json.loads(s))
    return cases


def load_drafts(scratch_dir: Path) -> Dict[str, Dict[str, Any]]:
    drafts: Dict[str, Dict[str, Any]] = {}
    for shard in DRAFT_SHARDS:
        p = scratch_dir / f"draft_{shard}.json"
        drafts.update(json.loads(p.read_text(encoding="utf-8")))
    return drafts


def load_hh_audits(scratch_dir: Path) -> Dict[str, Dict[str, Any]]:
    audits: Dict[str, Dict[str, Any]] = {}
    for i in range(1, 11):
        p = scratch_dir / f"hh_audit_{i}.json"
        data = json.loads(p.read_text(encoding="utf-8"))
        shard_num = data.get("shard", i)
        for cid, entry in data.get("cases", {}).items():
            entry_copy = dict(entry)
            entry_copy["audit_shard"] = shard_num
            audits[cid] = entry_copy
    return audits


def _summarize_group(
    per_case: List[Dict[str, Any]],
    mode: str,
) -> Dict[str, Any]:
    if mode == "mode_b_ref_builder":
        rows = [r for r in per_case if r["modes"][mode] is not None]
    else:
        rows = per_case
    n = len(rows)
    if n == 0:
        return {
            "n_cases": 0,
            "strict_pass": 0,
            "strict_rate": 0.0,
            "score_py_pass": 0,
            "score_py_rate": 0.0,
            "failed_case_ids": [],
        }
    strict_pass = sum(1 for r in rows if r["modes"][mode]["strict_pass"])
    score_py_pass = sum(1 for r in rows if r["modes"][mode]["score_py_pass"])
    failed_ids = [r["case_id"] for r in rows if not r["modes"][mode]["strict_pass"]]
    return {
        "n_cases": n,
        "strict_pass": strict_pass,
        "strict_rate": round(strict_pass / n, 4),
        "score_py_pass": score_py_pass,
        "score_py_rate": round(score_py_pass / n, 4),
        "failed_case_ids": failed_ids,
    }


def evaluate_flash_benchmark(
    cases: List[Dict[str, Any]],
    drafts: Dict[str, Dict[str, Any]],
    audits: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    per_case_rows: List[Dict[str, Any]] = []
    mistakes_list: List[Dict[str, Any]] = []
    dataset_issues_list: List[Dict[str, Any]] = []

    for case in cases:
        cid = case["id"]
        draft = drafts[cid]
        audit = audits[cid]
        comp = compute_case_complexity(case)
        fe = audit["flash_3_8_eval"]
        de = audit["dataset_ref_eval"]

        ma_turns = draft.get("mode_a_turns", [])
        mb1_turns = draft.get("mode_b_c1_turns", [])
        mb2_yaml = draft.get("mode_b_c2_yaml")
        mb2_turns = [mb2_yaml] if mb2_yaml else None

        ma_sc = score.score_dag_run(case, ma_turns, mode="mode_a")
        mb1_sc = score.score_mode_b_planner(case, mb1_turns)
        mb_ref_sc = (
            score.score_dag_run(case, mb2_turns, mode="mode_b_ref")
            if (case["reference"].get("mode_b_table") is not None and mb2_turns is not None)
            else None
        )
        mb_e2e_sc = score.score_mode_b_end_to_end(
            case, mb1_turns, mb2_turns, mode="mode_b"
        )

        # Strict check: must pass score.py AND match primary reference (variant_idx == 0)
        # AND have no reference correction / Hydrogen High discrepancy for that mode.
        mistakes = list(fe.get("mistakes") or [])
        mistakes_text = " ".join(mistakes).lower()
        ref_corrected = bool(case.get("reference_corrected", False))

        # Mode A strict
        ma_diverged = (
            (not ma_sc["fully_correct"])
            or (ma_sc.get("matched_variant_index") != 0)
            or ref_corrected
            or ("mode_a" in mistakes_text)
            or (bool(mistakes) and "mode_b_c1" not in mistakes_text and "mode_b_c2" not in mistakes_text)
        )
        ma_strict = bool(ma_sc["fully_correct"] and not ma_diverged)

        # Mode B Call 1 Planner strict
        mb1_diverged = (
            (not mb1_sc["planner_ok"])
            or ("mode_b_c1" in mistakes_text)
            or ("planner" in mistakes_text)
        )
        mb1_strict = bool(mb1_sc["planner_ok"] and not mb1_diverged)

        # Mode B Call 2 Builder (reference table) strict
        if mb_ref_sc is not None:
            mb_ref_diverged = (
                (not mb_ref_sc["fully_correct"])
                or (mb_ref_sc.get("matched_variant_index") != 0)
                or ref_corrected
                or ("mode_b_c2" in mistakes_text)
                or (bool(mistakes) and "mode_b_c1" not in mistakes_text and "mode_a" not in mistakes_text)
            )
            mb_ref_strict: Optional[bool] = bool(
                mb_ref_sc["fully_correct"] and not mb_ref_diverged
            )
        else:
            mb_ref_strict = None

        # Mode B End-to-End strict
        if mb_ref_strict is not None:
            mb_e2e_strict = bool(
                mb_e2e_sc["fully_correct"]
                and mb1_strict
                and mb_ref_strict
                and (mb_e2e_sc.get("matched_variant_index") == 0)
            )
        else:
            mb_e2e_strict = bool(mb_e2e_sc["fully_correct"] and mb1_strict)

        if mistakes or ref_corrected or not (ma_strict and mb1_strict and mb_e2e_strict):
            mistakes_list.append(
                {
                    "case_id": cid,
                    "tier": case["tier"],
                    "audit_shard": audit["audit_shard"],
                    "reference_corrected": ref_corrected,
                    "correction_note": case.get("correction_note", ""),
                    "mistakes": mistakes,
                    "affected_modes": [
                        m
                        for m, ok in (
                            ("mode_a", ma_strict),
                            ("mode_b_planner", mb1_strict),
                            ("mode_b_ref_builder", mb_ref_strict if mb_ref_strict is not None else True),
                            ("mode_b_e2e", mb_e2e_strict),
                        )
                        if not ok
                    ],
                }
            )

        if de.get("missing_variants") or de.get("issues"):
            dataset_issues_list.append(
                {
                    "case_id": cid,
                    "tier": case["tier"],
                    "audit_shard": audit["audit_shard"],
                    "missing_variants": bool(de.get("missing_variants")),
                    "issues": list(de.get("issues") or []),
                }
            )

        modes_dict: Dict[str, Optional[Dict[str, Any]]] = {
            "mode_a": {
                "strict_pass": ma_strict,
                "score_py_pass": bool(ma_sc["fully_correct"]),
                "matched_variant_index": ma_sc.get("matched_variant_index"),
                "protocol_ok": bool(ma_sc["protocol_ok"]),
                "structurally_valid": bool(ma_sc["structurally_valid"]),
                "turn_behaviour_ok": bool(ma_sc["turn_behaviour_ok"]),
                "num_turns": int(ma_sc["num_turns"]),
            },
            "mode_b_planner": {
                "strict_pass": mb1_strict,
                "score_py_pass": bool(mb1_sc["planner_ok"]),
                "protocol_ok": bool(mb1_sc["protocol_ok"]),
                "turn_behaviour_ok": bool(mb1_sc["turn_behaviour_ok"]),
                "proactive_forbidden_flow_refusal": bool(
                    mb1_sc["proactive_forbidden_flow_refusal"]
                ),
                "num_turns": int(mb1_sc["num_turns"]),
            },
            "mode_b_ref_builder": (
                {
                    "strict_pass": bool(mb_ref_strict),
                    "score_py_pass": bool(mb_ref_sc["fully_correct"]),
                    "matched_variant_index": mb_ref_sc.get("matched_variant_index"),
                    "protocol_ok": bool(mb_ref_sc["protocol_ok"]),
                    "structurally_valid": bool(mb_ref_sc["structurally_valid"]),
                    "num_turns": int(mb_ref_sc["num_turns"]),
                }
                if mb_ref_sc is not None
                else None
            ),
            "mode_b_e2e": {
                "strict_pass": mb_e2e_strict,
                "score_py_pass": bool(mb_e2e_sc["fully_correct"]),
                "matched_variant_index": mb_e2e_sc.get("matched_variant_index"),
                "protocol_ok": bool(mb_e2e_sc["protocol_ok"]),
                "structurally_valid": bool(mb_e2e_sc["structurally_valid"]),
                "turn_behaviour_ok": bool(mb_e2e_sc["turn_behaviour_ok"]),
                "num_turns": int(mb_e2e_sc["num_turns"]),
            },
        }

        per_case_rows.append(
            {
                "case_id": cid,
                "tier": case["tier"],
                "expected_final": case["expected_final"],
                "audit_shard": audit["audit_shard"],
                "prompt_and_script_ok": bool(audit["prompt_and_script_ok"]),
                "post_hoc_modified": bool(fe["post_hoc_modified"]),
                "placeholders_plus_cond_words": int(comp["placeholders_plus_cond_words"]),
                "complexity_bucket": complexity_bucket(
                    int(comp["placeholders_plus_cond_words"])
                ),
                "modes": modes_dict,
                "mistakes": mistakes,
            }
        )

    # Aggregate by tier x mode
    by_tier: Dict[str, Dict[str, Any]] = {}
    for tier in TIER_ORDER:
        sub = per_case_rows if tier == "all" else [r for r in per_case_rows if r["tier"] == tier]
        by_tier[tier] = {
            mode: _summarize_group(sub, mode) for mode in FLASH_MODES
        }

    # Aggregate by complexity bucket x mode
    by_complexity_bucket: Dict[str, Dict[str, Any]] = {}
    for label, _, _ in COMPLEXITY_BUCKETS:
        sub = [r for r in per_case_rows if r["complexity_bucket"] == label]
        by_complexity_bucket[label] = {
            mode: _summarize_group(sub, mode) for mode in FLASH_MODES
        }
    by_complexity_bucket["overall"] = by_tier["all"]

    return {
        "model_id": "gemini-3.8-flash-medium",
        "role": "cloud_reference_baseline",
        "auditor_model": "gemini-4-hydrogen-high",
        "scoring_policy": (
            "Strict primary-reference evaluation: any case/mode where gemini-4-hydrogen-high "
            "found a mistake/discrepancy or where the raw draft diverged from the corrected "
            "primary ground-truth reference is marked WRONG (not rescued via accepted_variants)."
        ),
        "total_cases": len(per_case_rows),
        "prompt_and_script_ok_count": sum(
            1 for r in per_case_rows if r["prompt_and_script_ok"]
        ),
        "post_hoc_modified_count": sum(
            1 for r in per_case_rows if r["post_hoc_modified"]
        ),
        "by_tier": by_tier,
        "by_complexity_bucket": by_complexity_bucket,
        "flash_mistakes": mistakes_list,
        "dataset_audit_findings": dataset_issues_list,
        "per_case": per_case_rows,
    }


def _fmt_cell(stats: Dict[str, Any]) -> str:
    n = stats["n_cases"]
    if n == 0:
        return "N/A"
    pct = f"{stats['strict_rate'] * 100:.1f}%"
    return f"{pct} ({stats['strict_pass']}/{n})"


def render_audit_md(bench: Dict[str, Any], dataset_sha: str) -> str:
    lines: List[str] = []
    lines.append("# `gemini-3.8-flash-medium` Cloud Reference Baseline & Audit Report")
    lines.append("")
    lines.append(f"- **Audited Model:** `{bench['model_id']}` (raw drafts in `scratch/draft_*.json`)")
    lines.append(f"- **Auditor Model:** `{bench['auditor_model']}` (10 shards in `scratch/hh_audit_1..10.json`)")
    lines.append(f"- **Dataset (`dataset/cases.jsonl`) SHA256:** `{dataset_sha}`")
    lines.append(f"- **Total Cases Audited:** {bench['total_cases']} (`prompt_and_script_ok`: {bench['prompt_and_script_ok_count']}/52, `post_hoc_modified`: {bench['post_hoc_modified_count']}/52)")
    lines.append(f"- **Strict Scoring Policy:** {bench['scoring_policy']}")
    lines.append("")

    lines.append("## Per-Tier & Per-Mode Strict Accuracy")
    lines.append("")
    lines.append("| Tier | Mode A (`mode_a`) | Mode B Call 1 Planner (`mode_b_planner`) | Mode B Call 2 Builder (`mode_b_ref_builder`) | Mode B End-to-End (`mode_b_e2e`) |")
    lines.append("|---|---:|---:|---:|---:|")
    for tier in TIER_ORDER:
        t = bench["by_tier"][tier]
        lines.append(
            f"| `{tier}` | {_fmt_cell(t['mode_a'])} | {_fmt_cell(t['mode_b_planner'])} | "
            f"{_fmt_cell(t['mode_b_ref_builder'])} | {_fmt_cell(t['mode_b_e2e'])} |"
        )
    lines.append("")

    lines.append("## Strict Accuracy by Prompt Complexity (`placeholders_plus_cond_words`)")
    lines.append("")
    lines.append("| Complexity Bucket | Mode A | Mode B Planner | Mode B Ref-Table Builder | Mode B End-to-End |")
    lines.append("|---|---:|---:|---:|---:|")
    for label, _, _ in COMPLEXITY_BUCKETS:
        b = bench["by_complexity_bucket"][label]
        lines.append(
            f"| `{label}` | {_fmt_cell(b['mode_a'])} | {_fmt_cell(b['mode_b_planner'])} | "
            f"{_fmt_cell(b['mode_b_ref_builder'])} | {_fmt_cell(b['mode_b_e2e'])} |"
        )
    o = bench["by_complexity_bucket"]["overall"]
    lines.append(
        f"| `overall` | {_fmt_cell(o['mode_a'])} | {_fmt_cell(o['mode_b_planner'])} | "
        f"{_fmt_cell(o['mode_b_ref_builder'])} | {_fmt_cell(o['mode_b_e2e'])} |"
    )
    lines.append("")

    lines.append("## Mistakes & Discrepancies in `gemini-3.8-flash-medium` Drafts")
    lines.append("")
    if not bench["flash_mistakes"]:
        lines.append("None.")
    else:
        for item in bench["flash_mistakes"]:
            modes_str = ", ".join(f"`{m}`" for m in item["affected_modes"])
            lines.append(
                f"### `{item['case_id']}` (tier=`{item['tier']}`, audit shard #{item['audit_shard']}, affected modes: {modes_str})"
            )
            for msg in item["mistakes"]:
                lines.append(f"- **Audit Finding:** {msg}")
            if item["correction_note"]:
                lines.append(f"- **Primary Reference Alignment:** {item['correction_note']}")
            lines.append("")

    lines.append("## Dataset `accepted_variants` Findings Reconciled from `hh-audit-1..10`")
    lines.append("")
    if not bench["dataset_audit_findings"]:
        lines.append("None.")
    else:
        for item in bench["dataset_audit_findings"]:
            lines.append(
                f"### `{item['case_id']}` (tier=`{item['tier']}`, audit shard #{item['audit_shard']})"
            )
            for msg in item["issues"]:
                lines.append(f"- {msg}")
            lines.append("")

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Compile Hydrogen High audits and score gemini-3.8-flash-medium.")
    parser.add_argument("--dataset", default="dataset/cases.jsonl")
    parser.add_argument("--scratch-dir", default="scratch")
    parser.add_argument("--out-json", default="results/flash_3_8_benchmark.json")
    parser.add_argument("--out-md", default="results/flash_3_8_audit.md")
    args = parser.parse_args()

    dataset_path = Path(args.dataset)
    scratch_dir = Path(args.scratch_dir)
    out_json = Path(args.out_json)
    out_md = Path(args.out_md)

    cases = load_dataset(dataset_path)
    drafts = load_drafts(scratch_dir)
    audits = load_hh_audits(scratch_dir)
    dataset_sha = compute_sha256(dataset_path)

    bench = evaluate_flash_benchmark(cases, drafts, audits)
    bench["dataset_sha256"] = dataset_sha

    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(bench, indent=2) + "\n", encoding="utf-8")

    md_text = render_audit_md(bench, dataset_sha)
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(md_text, encoding="utf-8")

    print(
        f"[compile_flash_audit] Compiled {len(cases)} cases -> {out_json}, {out_md} "
        f"(all strict: mode_a={bench['by_tier']['all']['mode_a']['strict_pass']}/52, "
        f"planner={bench['by_tier']['all']['mode_b_planner']['strict_pass']}/52, "
        f"builder={bench['by_tier']['all']['mode_b_ref_builder']['strict_pass']}/47, "
        f"e2e={bench['by_tier']['all']['mode_b_e2e']['strict_pass']}/52)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
