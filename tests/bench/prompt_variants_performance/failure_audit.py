#!/usr/bin/env python3
"""Audit scorer failures by hand to catch honest equivalent plans marked wrong.

Step 1:
    python bench/prompt_variants_performance/failure_audit.py make [--results-dir results] [--sample 10]
    Writes <results_dir>/failure_audit.jsonl: one line per failing non-infra run with request,
    expected plan, accepted alternatives, final model output, and scorer reason.
    - "auto": output hit the token limit (output_limit) -> pre-filled verdict="real".
    - "full": valid plan scored wrong or parse error -> judge EVERY row.
    - "sample": checker/protocol rejection -> judge first N per (model, variant, failure_type).

Step 2:
    Fill "verdict" (real | scorer_wrong | unsure) and one-sentence "reason" for every "full"
    and "sample" row. Rerunning `make` preserves already-written verdicts.

Step 3:
    python bench/prompt_variants_performance/failure_audit.py tally [--results-dir results]
    Writes <results_dir>/FAILURE_AUDIT.md with scorer correct % and corrected correct %.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from compare_v2 import DEFAULT_DATASET, _load_cases_map, _read_runs  # noqa: E402
from score_v2 import score_run  # noqa: E402

VERDICTS = ("real", "scorer_wrong", "unsure")


def _final_assistant_output(rec: dict[str, Any]) -> str:
    if rec.get("final_dag_text"):
        return str(rec["final_dag_text"])
    transcript = rec.get("transcript") or []
    for msg in reversed(transcript):
        if msg.get("role") == "assistant":
            return str(msg.get("content") or "")
    return ""


def make(results_dir: Path, dataset_path: Path, sample: int, out_path: Path | None = None) -> int:
    cases = _load_cases_map(dataset_path)
    if not cases:
        print(f"Dataset not found or empty: {dataset_path}", file=sys.stderr)
        return 2
    audit_path = out_path or (results_dir / "failure_audit.jsonl")
    old: dict[str, dict[str, Any]] = {}
    if audit_path.is_file():
        for line in audit_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                old[r["key"]] = r

    rows: list[dict[str, Any]] = []
    seen_sample: Counter[tuple[str, str, str]] = Counter()

    for runs_file in sorted(results_dir.glob("*/*/runs.jsonl")):
        model = runs_file.parent.parent.name
        variant = runs_file.parent.name
        if model.startswith("_") or variant.startswith("_"):
            continue
        for rec in _read_runs(runs_file):
            cid = str(rec.get("case_id"))
            if cid not in cases:
                continue
            case = cases[cid]
            sc = score_run(case, rec)
            if sc.get("infra") or sc.get("correct"):
                continue
            ftype = str(sc.get("failure_type") or ("wrong_structure" if sc.get("valid") else "invalid"))
            if ftype == "output_limit":
                audit = "auto"
            elif sc.get("valid") or ftype == "parse":
                audit = "full"
            else:
                seen_sample[(model, variant, ftype)] += 1
                audit = "sample" if seen_sample[(model, variant, ftype)] <= sample else "not_sampled"
            rep = int(rec.get("rep", 1))
            key = f"{model}|{variant}|{cid}|{rep}"
            row: dict[str, Any] = {
                "key": key,
                "model": model,
                "variant": variant,
                "case_id": cid,
                "tier": case.get("tier"),
                "category": case.get("category"),
                "rep": rep,
                "audit": audit,
                "valid": bool(sc.get("valid")),
                "failure_type": ftype,
                "failure_detail": sc.get("failure_detail"),
                "request": case.get("planner_input"),
                "placeholders": case.get("dict"),
                "lookup": case.get("lookup"),
                "expected": case.get("expected"),
                "accept_alternatives": case.get("accept_alternatives"),
                "case_notes": case.get("notes"),
                "model_output": _final_assistant_output(rec)[-6000:],
                "planner_turns": int(rec.get("planner_turns") or 0),
                "retries_used": int(rec.get("retries_used") or 0),
                "verdict": "real" if audit == "auto" else None,
                "reason": "output hit the token limit" if audit == "auto" else None,
            }
            if key in old and old[key].get("verdict") and audit != "auto":
                row["verdict"] = old[key]["verdict"]
                row["reason"] = old[key].get("reason")
            rows.append(row)

    audit_path.parent.mkdir(parents=True, exist_ok=True)
    audit_path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    c = Counter(r["audit"] for r in rows)
    print(
        f"Wrote {audit_path}: {len(rows)} failing rows; to judge: {c['full']} full + {c['sample']} sampled; "
        f"{c['auto']} auto (token limit); {c['not_sampled']} checker rejections not sampled"
    )
    return 0


def tally(results_dir: Path, dataset_path: Path, audit_path: Path | None = None, out_md: Path | None = None) -> int:
    in_path = audit_path or (results_dir / "failure_audit.jsonl")
    if not in_path.is_file():
        print(f"Run 'make' first: {in_path} not found.", file=sys.stderr)
        return 2
    rows = [json.loads(x) for x in in_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    bad = [r for r in rows if r.get("verdict") not in (None, *VERDICTS)]
    if bad:
        print(f"{len(bad)} rows have a verdict outside {VERDICTS}, e.g. {bad[0]['key']}: {bad[0]['verdict']!r}", file=sys.stderr)
        return 2

    cases = _load_cases_map(dataset_path)
    totals: Counter[tuple[str, str]] = Counter()
    correct: Counter[tuple[str, str]] = Counter()
    for runs_file in sorted(results_dir.glob("*/*/runs.jsonl")):
        model = runs_file.parent.parent.name
        variant = runs_file.parent.name
        if model.startswith("_") or variant.startswith("_"):
            continue
        for rec in _read_runs(runs_file):
            cid = str(rec.get("case_id"))
            if cid not in cases:
                continue
            sc = score_run(cases[cid], rec)
            if sc.get("infra"):
                continue
            totals[(model, variant)] += 1
            correct[(model, variant)] += int(bool(sc.get("correct")))

    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        grouped[(r["model"], r["variant"])].append(r)

    md_lines = [
        "# Failure Audit (`prompt_variants_performance`)",
        "",
        "Valid-but-wrong plans and parse errors are audited in full; checker rejections are audited by sample; "
        "token-limit runs (`output_limit`) are auto-marked real. `Corrected correct %` adds rows judged `scorer_wrong` "
        "to the scorer's correct count.",
        "",
        "| Model | Variant | Scored | Scored correct | Failures | Real | Scorer wrong | Unsure | Not judged | Correct % (scorer) | Correct % (corrected) |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for k in sorted(totals):
        rs = grouped.get(k, [])
        v = Counter(r.get("verdict") for r in rs)
        n, ok = totals[k], correct[k]
        pct_raw = f"{100.0 * ok / n:.1f}%" if n else "n/a"
        pct_corr = f"{100.0 * (ok + v['scorer_wrong']) / n:.1f}%" if n else "n/a"
        md_lines.append(
            f"| {k[0]} | `{k[1]}` | {n} | {ok} | {len(rs)} | {v['real']} | {v['scorer_wrong']} | "
            f"{v['unsure']} | {v[None]} | {pct_raw} | {pct_corr} |"
        )

    sw = [r for r in rows if r.get("verdict") == "scorer_wrong"]
    md_lines += ["", "## Rows judged `scorer_wrong`", ""]
    md_lines += [f"- `{r['key']}` ({r['failure_type']}): {r.get('reason') or ''}" for r in sw] or ["- none"]
    sample_wrong = [r for r in rows if r.get("audit") == "sample" and r.get("verdict") == "scorer_wrong"]
    if sample_wrong:
        md_lines += [
            "",
            f"Warning: {len(sample_wrong)} sampled checker rejections were judged `scorer_wrong`; "
            "re-audit all rows of those failure types (`make --sample 1000`) before relying on corrected numbers.",
        ]

    md_path = out_md or (results_dir / "FAILURE_AUDIT.md")
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    print(f"Wrote {md_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=["make", "tally"])
    ap.add_argument("--results-dir", type=Path, default=HERE / "results")
    ap.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    ap.add_argument("--sample", type=int, default=10, help="checker rejections sampled per (model, variant, failure_type)")
    ap.add_argument("--audit-file", type=Path, default=None, help="override path to failure_audit.jsonl")
    args = ap.parse_args(argv)
    if args.step == "make":
        return make(args.results_dir, args.dataset, args.sample, args.audit_file)
    return tally(args.results_dir, args.dataset, args.audit_file)


if __name__ == "__main__":
    raise SystemExit(main())
