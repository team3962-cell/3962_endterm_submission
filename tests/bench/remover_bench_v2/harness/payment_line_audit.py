"""Payment-line audit for document rows of S1..S5 (team rule)."""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any, Sequence

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness.text_utils import find_must_keep_in_order

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
# Query-aware systems (Q1..Q5) send the reader only the parts that could answer ONE question, so they drop
# unrelated payment lines by design; they are judged by answer retention instead (report section
# "Query-aware document removal"). The keep-every-payment-line rule applies to the query-blind removers.
AUDIT_SYSTEMS = {"S1", "S2", "S3", "S4", "S5"}


def _load_doc_cases(dataset_path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load document cases indexed by `id` from `dataset_path` or known dataset files."""
    candidates: list[Path] = []
    if dataset_path is not None and dataset_path.exists():
        candidates.append(dataset_path)
    else:
        ds_dir = PACKAGE_ROOT / "dataset"
        for name in ("full_cases.jsonl", "seed_cases.jsonl"):
            p = ds_dir / name
            if p.exists():
                candidates.append(p)
    docs: dict[str, dict[str, Any]] = {}
    for p in candidates:
        with p.open("r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s:
                    continue
                obj = json.loads(s)
                if obj.get("kind") == "document" and obj.get("id") and obj["id"] not in docs:
                    docs[obj["id"]] = obj
    return docs


def run_payment_line_audit(
    rows: Sequence[dict[str, Any]],
    results_dir: Path,
    *,
    dataset_path: Path | None = None,
    out_path: Path | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Audit every document row of S1..S5 and write `payment_line_audit.csv`."""
    docs_by_id = _load_doc_cases(dataset_path)
    raw_root = results_dir / "raw"
    audit_rows: list[dict[str, Any]] = []
    misses: list[dict[str, Any]] = []

    for r in rows:
        system = str(r.get("system", ""))
        if system not in AUDIT_SYSTEMS or r.get("kind") != "document":
            continue
        variant = str(r.get("variant", ""))
        case_id = str(r.get("case_id", ""))
        doc_id = str(r.get("doc_id") or case_id)
        doc_case = docs_by_id.get(doc_id)
        if not doc_case:
            continue

        raw_file = raw_root / system / variant / f"{case_id}.json"
        if not raw_file.exists():
            continue
        raw_obj = json.loads(raw_file.read_text(encoding="utf-8"))
        guarded_out = str(raw_obj.get("guarded_output", ""))

        payment_lines: list[str] = []
        for mk in doc_case.get("must_keep", []):
            for line in str(mk).splitlines():
                sline = line.strip()
                if sline:
                    payment_lines.append(sline)

        for idx, pline in enumerate(payment_lines, start=1):
            kept = len(find_must_keep_in_order(guarded_out, [pline])) == 0
            entry = {
                "dataset": str(r.get("dataset", "")),
                "mode": str(r.get("mode", "remover")),
                "system": system,
                "variant": variant,
                "doc_id": doc_id,
                "case_id": case_id,
                "query": str(r.get("query", "")),
                "line_index": idx,
                "payment_line": pline,
                "kept": kept,
            }
            audit_rows.append(entry)
            if not kept:
                misses.append(entry)

    csv_path = out_path or (results_dir / "payment_line_audit.csv")
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "dataset",
        "mode",
        "system",
        "variant",
        "doc_id",
        "case_id",
        "query",
        "line_index",
        "payment_line",
        "kept",
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(audit_rows)

    return audit_rows, misses


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit crypto payment-line retention for S1..S5.")
    parser.add_argument("--results-dir", type=Path, default=Path("results"), help="Results directory")
    parser.add_argument("--scored-rows", type=Path, default=None, help="Optional scored_rows.jsonl path")
    parser.add_argument("--dataset", type=Path, default=None, help="Optional dataset JSONL for document definitions")
    parser.add_argument("--out", type=Path, default=None, help="Output CSV path (default: <results-dir>/payment_line_audit.csv)")
    args = parser.parse_args(argv)

    rows_path = args.scored_rows or (args.results_dir / "scored_rows.jsonl")
    if not rows_path.exists():
        print(f"ERROR: scored rows file not found: {rows_path}", file=sys.stderr)
        return 1

    rows = [json.loads(line) for line in rows_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    audit_rows, misses = run_payment_line_audit(
        rows,
        args.results_dir,
        dataset_path=args.dataset,
        out_path=args.out,
    )
    out_csv = args.out or (args.results_dir / "payment_line_audit.csv")
    print(f"Payment-line audit: {len(audit_rows)} line check(s), {len(misses)} miss(es) -> {out_csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
