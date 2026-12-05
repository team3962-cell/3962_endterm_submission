"""Check that the scorer's failures are real failures, for both sides of the DRY comparison.

Step 1  python harness/failure_audit.py make  [--preset dry08] [--sample 10]
        Writes results/failure_audit_<preset>.jsonl: one line per failing row (first attempt and DRY), with the
        request, expected plan, accepted alternatives, the model's final output, and the scorer's reason.
        Field "audit":  "full"   = must be judged by hand (valid but scored wrong, or a parse error below
                                    the token limit): the scorer may be too strict here;
                        "sample" = rejected by the product's own checker; judge the first N per
                                    (model, side, failure type) to confirm the checker's reason is right;
                        "auto"   = output hit the token limit: a real failure, pre-filled.
        Field "verdict" is null except for "auto" rows.
Step 2  The person or agent running the bench fills "verdict" and "reason" for every "full" row and every
        "sample" row:  real | scorer_wrong | unsure   (reason: one sentence, e.g. "plan is equivalent: the
        two lookups are in the other order and nothing depends on the order").
Step 3  python harness/failure_audit.py tally [--preset dry08]
        Writes results/FAILURE_AUDIT_<preset>.md: per model and side, failures reported, confirmed real,
        scorer wrong, unsure, not judged, and correct % after correction.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

from run_bench import load_cases  # noqa: E402
from score import score_case_run  # noqa: E402

VERDICTS = ("real", "scorer_wrong", "unsure")


def _final_output(rec: dict[str, Any]) -> str:
    turns = rec.get("turns") or []
    return (turns[-1].get("raw_text") or "") if turns else ""


def make(preset: str, sample: int) -> int:
    cases = {c["id"]: c for c in load_cases(PACKAGE_ROOT / "dataset" / "cases.jsonl")}
    models = {m["id"]: m for m in json.loads((PACKAGE_ROOT / "models.json").read_text(encoding="utf-8"))["models"]}
    dry_root = PACKAGE_ROOT / "results" / "raw_dry" / preset / "raw"
    if not dry_root.exists():
        print(f"No DRY results at {dry_root}.")
        return 2
    out_path = PACKAGE_ROOT / "results" / f"failure_audit_{preset}.jsonl"
    old: dict[str, dict[str, Any]] = {}
    if out_path.exists():  # keep verdicts already written
        for line in out_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                old[r["key"]] = r
    rows: list[dict[str, Any]] = []
    seen_sample: Counter = Counter()
    for dry_f in sorted(dry_root.glob("*/*/*.json")):
        model, variant = dry_f.parent.parent.name, dry_f.parent.name
        cap = int(models.get(model, {}).get("max_tokens") or 1024)
        first_f = (PACKAGE_ROOT.parent / "planner_bench_v3_1_retry" / "first_attempts") / "raw" / model / variant / dry_f.name
        for side, f in (("first", first_f), ("dry", dry_f)):
            if not f.exists():
                continue
            rec = json.loads(f.read_text(encoding="utf-8"))
            if rec.get("status") != "ok" or rec.get("case_id") not in cases:
                continue
            case = cases[rec["case_id"]]
            sc = score_case_run(case, rec)
            if sc.get("correct"):
                continue
            ftype = sc.get("failure_type") or ("wrong_plan" if sc.get("valid") else "invalid")
            hit_cap = any((t.get("completion_tokens") or 0) >= cap for t in rec.get("turns", []))
            if hit_cap:
                audit = "auto"
            elif sc.get("valid") or ftype == "parse_error":
                audit = "full"
            else:
                seen_sample[(model, variant, side, ftype)] += 1
                audit = "sample" if seen_sample[(model, variant, side, ftype)] <= sample else "not_sampled"
            key = f"{model}|{variant}|{side}|{rec['case_id']}|{rec['rep']}"
            row = {
                "key": key, "model": model, "variant": variant, "side": side, "case_id": rec["case_id"],
                "rep": rec["rep"], "audit": audit, "valid": sc.get("valid"), "failure_type": ftype,
                "failure_detail": sc.get("failure_detail"), "request": case.get("planner_input"),
                "placeholders": case.get("dict"), "lookup": case.get("lookup"),
                "expected": case.get("expected"), "accept_alternatives": case.get("accept_alternatives"),
                "case_notes": case.get("notes"), "model_output": _final_output(rec)[-6000:],
                "turns": len(rec.get("turns") or []),
                "verdict": "real" if audit == "auto" else None,
                "reason": "output hit the token limit" if audit == "auto" else None,
            }
            if key in old and old[key].get("verdict") and audit != "auto":
                row["verdict"], row["reason"] = old[key]["verdict"], old[key].get("reason")
            rows.append(row)
    out_path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    c = Counter(r["audit"] for r in rows)
    print(f"Wrote {out_path.name}: {len(rows)} failing rows; to judge: {c['full']} full + {c['sample']} sampled; "
          f"{c['auto']} auto (token limit); {c['not_sampled']} checker rejections not sampled")
    return 0


def tally(preset: str) -> int:
    path = PACKAGE_ROOT / "results" / f"failure_audit_{preset}.jsonl"
    if not path.exists():
        print(f"Run 'make' first: {path} not found.")
        return 2
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    bad = [r for r in rows if r.get("verdict") not in (None, *VERDICTS)]
    if bad:
        print(f"{len(bad)} rows have a verdict outside {VERDICTS}, e.g. {bad[0]['key']}: {bad[0]['verdict']!r}")
        return 2
    # totals per (model, variant, side) from the raw results, for the corrected correct %
    cases = {c["id"]: c for c in load_cases(PACKAGE_ROOT / "dataset" / "cases.jsonl")}
    totals: Counter = Counter()
    correct: Counter = Counter()
    for dry_f in (PACKAGE_ROOT / "results" / "raw_dry" / preset / "raw").glob("*/*/*.json"):
        model, variant = dry_f.parent.parent.name, dry_f.parent.name
        for side, f in (("first", (PACKAGE_ROOT.parent / "planner_bench_v3_1_retry" / "first_attempts") / "raw" / model / variant / dry_f.name),
                        ("dry", dry_f)):
            if f.exists():
                rec = json.loads(f.read_text(encoding="utf-8"))
                if rec.get("status") == "ok" and rec.get("case_id") in cases:
                    totals[(model, variant, side)] += 1
                    correct[(model, variant, side)] += bool(score_case_run(cases[rec["case_id"]], rec).get("correct"))
    g: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        g[(r["model"], r["variant"], r["side"])].append(r)
    L = [f"# Failure audit (preset {preset})", "",
         "Every row the scorer marked wrong was checked: valid-but-wrong plans and parse errors below the token "
         "limit by hand (all of them); rejections by the product's checker by sample; token-limit runs are real "
         "by definition. 'Corrected correct %' adds the rows judged scorer_wrong to the scorer's correct count.", "",
         "| Model | Variant | Side | Rows | Scored correct | Failures | Real | Scorer wrong | Unsure | Not judged "
         "| Correct % (scorer) | Correct % (corrected) |",
         "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for k in sorted(totals):
        rs = g.get(k, [])
        v = Counter(r.get("verdict") for r in rs)
        n, ok = totals[k], correct[k]
        L.append(f"| {k[0]} | {k[1]} | {k[2]} | {n} | {ok} | {len(rs)} | {v['real']} | {v['scorer_wrong']} | "
                 f"{v['unsure']} | {v[None]} | {100 * ok / n:.1f}% | {100 * (ok + v['scorer_wrong']) / n:.1f}% |")
    sw = [r for r in rows if r.get("verdict") == "scorer_wrong"]
    L += ["", "## Rows judged scorer_wrong", ""]
    L += [f"- {r['key']} ({r['failure_type']}): {r.get('reason') or ''}" for r in sw] or ["- none"]
    sample_wrong = [r for r in rows if r["audit"] == "sample" and r.get("verdict") == "scorer_wrong"]
    if sample_wrong:
        L += ["", f"Warning: {len(sample_wrong)} sampled checker rejections were judged wrong; the unsampled rows of "
              "those failure types may hide more. Judge them all before using the corrected numbers."]
    (PACKAGE_ROOT / "results" / f"FAILURE_AUDIT_{preset}.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"Wrote results/FAILURE_AUDIT_{preset}.md")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=["make", "tally"])
    ap.add_argument("--preset", default="dry08")
    ap.add_argument("--sample", type=int, default=10, help="checker rejections judged per (model, side, type)")
    a = ap.parse_args()
    return make(a.preset, a.sample) if a.step == "make" else tally(a.preset)


if __name__ == "__main__":
    raise SystemExit(main())
