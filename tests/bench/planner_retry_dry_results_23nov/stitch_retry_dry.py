"""Stitch planner first attempt, single retry, DRY 0.8 and DRY soft into one table, one scorer.

Scorer: the retry package's harness (repo planner_bench_v3_1_retry after F9 plus <think> stripping,
checked by diff). Joined on (model, variant, case_id, rep). Usage:
    python -I stitch_retry_dry.py <retry_pkg_dir> <dry_pkg_dir> <out_dir>
"""
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

retry_pkg, dry_pkg, out_dir = (Path(a) for a in sys.argv[1:4])
sys.path.insert(0, str(retry_pkg / "harness"))
sys.path.insert(0, str(retry_pkg / "vendor"))
from run_bench import load_cases  # noqa: E402
from run_retry import classify_first_attempt  # noqa: E402
from score import score_case_run  # noqa: E402

cases = load_cases(retry_pkg / "dataset" / "cases.jsonl") if "dataset" else None
if isinstance(cases, list):
    cases = {c["id"]: c for c in cases}
first_dir = retry_pkg / "first_attempts" / "raw"
retry_dir = retry_pkg / "results" / "raw_retry"
dry_dirs = {"dry08": dry_pkg / "results" / "raw_dry" / "dry08" / "raw",
            "dry_soft": dry_pkg / "results" / "raw_dry" / "dry_soft" / "raw"}

def capped(rec):
    cap = int(rec.get("output_cap") or 1024)
    return any(t.get("finish_reason") == "length" or int(t.get("completion_tokens") or 0) >= cap - 1 for t in rec.get("turns", []))


rows = []
missing = defaultdict(int)
for mdir in sorted(first_dir.iterdir()):
    for vdir in sorted(mdir.iterdir()):
        model, variant = mdir.name, vdir.name
        for p in sorted(vdir.glob("*.json")):
            first = json.loads(p.read_text(encoding="utf-8"))
            case = cases[first["case_id"]]
            rep = int(first.get("rep", 0))
            fs, _need, _resc, _ = classify_first_attempt(case, first)
            row = {"model": model, "variant": variant, "case_id": case["id"], "rep": rep,
                   "complexity": int(case["complexity"]),
                   "first_valid": bool(fs.get("valid")), "first_correct": bool(fs.get("correct")),
                   "first_cap": capped(first)}
            rp = retry_dir / model / variant / p.name
            if rp.exists():
                rr = json.loads(rp.read_text(encoding="utf-8"))
                rs = score_case_run(case, rr)
                row.update(retry_valid=bool(rs.get("valid")), retry_correct=bool(rs.get("correct")), retry_present=True)
            else:
                if model != "gemini-3.8-flash":
                    missing[(model, variant, "retry")] += 1
                row.update(retry_valid=row["first_valid"], retry_correct=row["first_correct"], retry_present=False)
            for tag, d in dry_dirs.items():
                dp = d / model / variant / p.name
                if dp.exists():
                    dr = json.loads(dp.read_text(encoding="utf-8"))
                    ds = score_case_run(case, dr)
                    row[f"{tag}_valid"] = bool(ds.get("valid"))
                    row[f"{tag}_correct"] = bool(ds.get("correct"))
                    row[f"{tag}_cap"] = capped(dr)
                else:
                    missing[(model, variant, tag)] += 1
                    row[f"{tag}_valid"] = row[f"{tag}_correct"] = row[f"{tag}_cap"] = None
            rows.append(row)

out_dir.mkdir(parents=True, exist_ok=True)
with (out_dir / "stitched_rows.csv").open("w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
    w.writeheader()
    w.writerows(rows)


def pct(a, b):
    return f"{100 * a / b:.1f}%" if b else "n/a"


groups = defaultdict(list)
for r in rows:
    groups[(r["model"], r["variant"])].append(r)
lines = ["| Model | Variant | Runs | Correct: first | + one retry | DRY 0.8 | DRY soft | Valid: first | + retry | DRY 0.8 | Cap hits: first | DRY 0.8 | DRY 0.8 fixed / broke |",
         "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
for (m, v), rs in sorted(groups.items()):
    n = len(rs)
    d8 = [r for r in rs if r["dry08_correct"] is not None]
    ds = [r for r in rs if r["dry_soft_correct"] is not None]
    fixed = sum(1 for r in d8 if not r["first_correct"] and r["dry08_correct"])
    broke = sum(1 for r in d8 if r["first_correct"] and not r["dry08_correct"])
    lines.append(
        f"| {m} | {v} | {n} | {pct(sum(r['first_correct'] for r in rs), n)} | {pct(sum(r['retry_correct'] for r in rs), n)} | "
        f"{pct(sum(r['dry08_correct'] for r in d8), len(d8)) if d8 else '-'} | {pct(sum(r['dry_soft_correct'] for r in ds), len(ds)) if ds else '-'} | "
        f"{pct(sum(r['first_valid'] for r in rs), n)} | {pct(sum(r['retry_valid'] for r in rs), n)} | "
        f"{pct(sum(r['dry08_valid'] for r in d8), len(d8)) if d8 else '-'} | {sum(r['first_cap'] for r in rs)} | "
        f"{sum(r['dry08_cap'] for r in d8) if d8 else '-'} | {f'{fixed} / {broke}' if d8 else '-'} |")
(out_dir / "STITCHED.md").write_text("\n".join(lines) + "\n\nMissing rows: " + json.dumps({"|".join(k): v for k, v in missing.items()}) + "\n", encoding="utf-8")
print("\n".join(lines))
print("missing:", dict(missing))
