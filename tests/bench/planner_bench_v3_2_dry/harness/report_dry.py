"""Compare DRY runs with the saved v3 first attempts, row by row (same model, variant, case, rep, seed).

Both sides are rescored with the same scorer (score.py over vendor/access_layer), so only the sampler differs.
If retry results exist (results/raw_retry/<model>/<variant>/, from run_retry.py of v3.1), a "with one retry"
column is added for the first attempts.

Usage:  python harness/report_dry.py [--preset dry08]
Writes results/REPORT_dry_<preset>.md and results/rows_dry_<preset>.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dry_subset import repeats_a_tool  # noqa: E402
from run_bench import load_cases  # noqa: E402
from score import score_case_run  # noqa: E402


def _cap_hit(rec: dict[str, Any], max_tokens: int) -> bool:
    return any((t.get("completion_tokens") or 0) >= max_tokens for t in rec.get("turns", []))


def _pct(n: int, d: int) -> str:
    return f"{100 * n / d:.1f}%" if d else "-"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--preset", default="dry08")
    ap.add_argument("--cases", type=Path, default=PACKAGE_ROOT / "dataset" / "cases.jsonl")
    args = ap.parse_args()
    cases = {c["id"]: c for c in load_cases(args.cases)}
    models = {m["id"]: m for m in json.loads((PACKAGE_ROOT / "models.json").read_text(encoding="utf-8"))["models"]}
    dry_root = PACKAGE_ROOT / "results" / "raw_dry" / args.preset / "raw"
    if not dry_root.exists():
        print(f"No DRY results at {dry_root}. Run harness/run_bench.py --dry {args.preset} first.")
        return 2

    rows: list[dict[str, Any]] = []
    for mdir in sorted(p for p in dry_root.iterdir() if p.is_dir()):
        model = mdir.name
        max_tokens = int(models.get(model, {}).get("max_tokens") or 1024)
        for vdir in sorted(p for p in mdir.iterdir() if p.is_dir()):
            for f in sorted(vdir.glob("*.json")):
                d = json.loads(f.read_text(encoding="utf-8"))
                if d.get("status") != "ok":
                    continue
                cid = d["case_id"]
                first_f = (PACKAGE_ROOT.parent / "planner_bench_v3_1_retry" / "first_attempts") / "raw" / model / vdir.name / f.name
                if not first_f.exists() or cid not in cases:
                    rows.append({"model": model, "variant": vdir.name, "case_id": cid, "rep": d["rep"],
                                 "missing_first": True})
                    continue
                first = json.loads(first_f.read_text(encoding="utf-8"))
                s_first, s_dry = score_case_run(cases[cid], first), score_case_run(cases[cid], d)
                retry_f = PACKAGE_ROOT / "results" / "raw_retry" / model / vdir.name / f.name
                s_retry = None
                if retry_f.exists():
                    r = json.loads(retry_f.read_text(encoding="utf-8"))
                    s_retry = r.get("score") or None
                rows.append({
                    "model": model, "variant": vdir.name, "case_id": cid, "rep": d["rep"], "seed": d["seed"],
                    "complexity": cases[cid].get("complexity"), "repeats_tool": repeats_a_tool(cases[cid]),
                    "first_valid": s_first["valid"], "first_correct": s_first["correct"],
                    "first_failure": s_first.get("failure_type"), "first_cap_hit": _cap_hit(first, max_tokens),
                    "dry_valid": s_dry["valid"], "dry_correct": s_dry["correct"],
                    "dry_failure": s_dry.get("failure_type"), "dry_cap_hit": _cap_hit(d, max_tokens),
                    "retry_valid": None if s_retry is None else s_retry.get("valid"),
                    "retry_correct": None if s_retry is None else s_retry.get("correct"),
                    "dry_tokens": d.get("completion_tokens"), "first_tokens": first.get("completion_tokens"),
                })

    out = PACKAGE_ROOT / "results"
    good = [r for r in rows if not r.get("missing_first")]
    missing = [r for r in rows if r.get("missing_first")]
    with (out / f"rows_dry_{args.preset}.csv").open("w", newline="", encoding="utf-8") as fh:
        if good:
            w = csv.DictWriter(fh, fieldnames=list(good[0]))
            w.writeheader()
            w.writerows(good)

    L = [f"# DRY sampler vs first attempt (preset {args.preset})", "",
         "Same cases, reps, seeds, grammar and prompts; only the DRY sampler differs. Both sides rescored with "
         "the same scorer. 'Token cap' = a turn reached max_tokens (runaway output). 'Repeats a tool' = cases "
         "whose expected plan or required lookups use the same tool twice, where DRY can do harm.", ""]
    for title, sel in [("All rows run", lambda r: True), ("Cases that repeat a tool (harm check)",
                                                           lambda r: r["repeats_tool"]),
                       ("Rows where the first attempt hit the token cap (loop check)", lambda r: r["first_cap_hit"])]:
        L += [f"## {title}", "",
              "| Model | Variant | Rows | Valid first | Valid DRY | Correct first | Correct DRY | Cap hits first "
              "| Cap hits DRY | Correct first+retry | Fixed by DRY | Broken by DRY |",
              "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
        keys = sorted({(r["model"], r["variant"]) for r in good})
        for m, v in keys:
            rs = [r for r in good if r["model"] == m and r["variant"] == v and sel(r)]
            if not rs:
                continue
            n = len(rs)
            rc = sum(1 for r in rs if r["first_correct"] or r["retry_correct"])
            L.append(f"| {m} | {v} | {n} | {_pct(sum(r['first_valid'] for r in rs), n)} | "
                     f"{_pct(sum(r['dry_valid'] for r in rs), n)} | {_pct(sum(r['first_correct'] for r in rs), n)} | "
                     f"{_pct(sum(r['dry_correct'] for r in rs), n)} | {sum(r['first_cap_hit'] for r in rs)} | "
                     f"{sum(r['dry_cap_hit'] for r in rs)} | "
                     f"{_pct(rc, n) if any(r['retry_correct'] is not None for r in rs) else 'no retry data'} | "
                     f"{sum(1 for r in rs if r['dry_correct'] and not r['first_correct'])} | "
                     f"{sum(1 for r in rs if r['first_correct'] and not r['dry_correct'])} |")
        L.append("")
    L += ["## Failure types", "", "| Model | Variant | First attempt | DRY |", "|---|---|---|---|"]
    for m, v in sorted({(r["model"], r["variant"]) for r in good}):
        rs = [r for r in good if r["model"] == m and r["variant"] == v]
        f1 = Counter(r["first_failure"] for r in rs if not r["first_valid"])
        f2 = Counter(r["dry_failure"] for r in rs if not r["dry_valid"])
        L.append(f"| {m} | {v} | {', '.join(f'{k} {n}' for k, n in f1.most_common(6)) or '-'} | "
                 f"{', '.join(f'{k} {n}' for k, n in f2.most_common(6)) or '-'} |")
    if missing:
        L += ["", f"{len(missing)} DRY rows had no matching first attempt and are left out: "
              + ", ".join(f"{r['model']}/{r['case_id']}/rep{r['rep']}" for r in missing[:20])]
    (out / f"REPORT_dry_{args.preset}.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"Wrote results/REPORT_dry_{args.preset}.md ({len(good)} rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
