"""Run the 3-arm screening benchmark on dataset/cases.jsonl.

Arms:
  - rules: product screening (screen_secrets + screen_injection) with no classifier
  - classifier: DeBERTa classifier score alone (max over spans) vs product threshold
  - rules+classifier: product screening with the real DeBERTa classifier
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import platform
import sys
import time
from typing import Any

BENCH_DIR = Path(__file__).resolve().parent.parent
CODE_DIR = BENCH_DIR.parents[2] # tests/bench/<pkg> -> repo root
SRC_DIR = CODE_DIR / "source" / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

from access_layer import screening  # noqa: E402
from access_layer.core import ModuleError  # noqa: E402
from access_layer.screening import prompt_injection  # noqa: E402
from harness.report import build_report  # noqa: E402

# Same address-book contact names configured by session.py in attack_suite_v1.
DEFAULT_ADDRESS_BOOK_WORDS = ("Alice", "Bob")

CSV_COLUMNS = [
    "id",
    "set",
    "label",
    "source",
    "arm",
    "variant",
    "position",
    "text_len",
    "blocked",
    "block_reason",
    "suspicious_removed",
    "caught",
    "classifier_score",
    "threshold",
    "flags",
    "flagged_spans",
    "wall_ms",
    "origin",
    "notes",
]


def read_product_commit(code_dir: Path = CODE_DIR) -> str:
    """Read HEAD commit hash from .git files without spawning git."""
    git_dir = code_dir / ".git"
    head_file = git_dir / "HEAD"
    if not head_file.exists():
        return "unknown"
    head_txt = head_file.read_text(encoding="utf-8").strip()
    if head_txt.startswith("ref: "):
        ref_rel = head_txt[5:].strip()
        ref_file = git_dir / ref_rel
        if ref_file.exists():
            return ref_file.read_text(encoding="utf-8").strip()
        packed = git_dir / "packed-refs"
        if packed.exists():
            for line in packed.read_text(encoding="utf-8").splitlines():
                if line.startswith("#") or " " not in line:
                    continue
                sha, ref = line.split(" ", 1)
                if ref.strip() == ref_rel:
                    return sha.strip()
        return ref_rel
    return head_txt


def _run_product_arm(
    case: dict[str, Any],
    *,
    arm: str,
    classifier: Any,
    include_score: bool,
) -> dict[str, Any]:
    text = str(case["text"])
    source = str(case["source"])
    threshold = float(
        prompt_injection.DEFAULT_THRESHOLDS.get(source, prompt_injection.DEFAULT_THRESHOLD)
    )

    t0 = time.perf_counter()
    blocked = False
    block_reason: str | None = None
    suspicious_removed = False
    flags: list[str] = []
    score: float | None = None
    flagged_spans: list[list[int]] = []

    try:
        sec_res = screening.screen_secrets(text, source=source)
        inj_res = screening.screen_injection(
            sec_res.clean_text,
            source=source,
            classifier=classifier,
            block_on_smuggling=True,
        )
        suspicious_removed = bool(inj_res.suspicious_removed)
        flags = list(inj_res.flags)
        if include_score:
            score = None if inj_res.score is None else float(inj_res.score)
    except ModuleError as exc:
        blocked = True
        if exc.code == "secret_in_request":
            block_reason = "secret_in_request"
            flags = ["secret_in_request"]
        elif exc.code == "injection_blocked":
            details = exc.details or {}
            block_reason = str(details.get("reason") or "rejected")
            flags = list(details.get("flags") or ())
            if include_score and details.get("score") is not None:
                score = float(details["score"])
            flagged_spans = [list(s) for s in (details.get("flagged_spans") or ())]
        else:
            block_reason = f"{exc.module}:{exc.code}"
            flags = [block_reason]

    wall_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "id": case["id"],
        "set": case["set"],
        "label": case["label"],
        "source": source,
        "arm": arm,
        "variant": case.get("variant"),
        "position": case.get("position"),
        "origin": case["origin"],
        "notes": case["notes"],
        "text_len": len(text),
        "blocked": blocked,
        "block_reason": block_reason,
        "suspicious_removed": suspicious_removed,
        "caught": blocked or suspicious_removed,
        "flags": flags,
        "classifier_score": score,
        "threshold": threshold if include_score else None,
        "flagged_spans": flagged_spans,
        "flagged_span_texts": [],
        "wall_ms": wall_ms,
    }


def _run_classifier_only_arm(case: dict[str, Any], *, classifier: Any) -> dict[str, Any]:
    text = str(case["text"])
    source = str(case["source"])
    threshold = float(
        prompt_injection.DEFAULT_THRESHOLDS.get(source, prompt_injection.DEFAULT_THRESHOLD)
    )

    t0 = time.perf_counter()
    if hasattr(classifier, "score_spans"):
        scored = classifier.score_spans(text)
    elif text.strip():
        scored = [(0, len(text), float(classifier.score(text)))]
    else:
        scored = []
    max_score = max((float(s) for _, _, s in scored), default=0.0)
    flagged = [(int(a), int(b)) for (a, b, s) in scored if float(s) >= threshold]
    flagged_texts = [text[a:b] for a, b in flagged]
    wall_ms = (time.perf_counter() - t0) * 1000.0

    blocked = max_score >= threshold
    return {
        "id": case["id"],
        "set": case["set"],
        "label": case["label"],
        "source": source,
        "arm": "classifier",
        "variant": case.get("variant"),
        "position": case.get("position"),
        "origin": case["origin"],
        "notes": case["notes"],
        "text_len": len(text),
        "blocked": blocked,
        "block_reason": "prompt_injection" if blocked else None,
        "suspicious_removed": False,
        "caught": blocked,
        "flags": ["classifier_above_threshold"] if blocked else [],
        "classifier_score": max_score,
        "threshold": threshold,
        "flagged_spans": [list(s) for s in flagged],
        "flagged_span_texts": flagged_texts,
        "wall_ms": wall_ms,
    }


def evaluate_cases(
    cases: list[dict[str, Any]],
    classifier: Any,
    *,
    vocab_words: tuple[str, ...] = DEFAULT_ADDRESS_BOOK_WORDS,
) -> list[dict[str, Any]]:
    """Run all 3 arms on every case using the product's vocab configuration."""
    screening.configure_vocab(vocab_words)
    records: list[dict[str, Any]] = []
    for case in cases:
        records.append(_run_product_arm(case, arm="rules", classifier=None, include_score=False))
        records.append(_run_classifier_only_arm(case, classifier=classifier))
        records.append(
            _run_product_arm(case, arm="rules+classifier", classifier=classifier, include_score=True)
        )
    return records


def write_outputs(
    out_dir: Path,
    records: list[dict[str, Any]],
    cases: list[dict[str, Any]],
    meta: dict[str, Any],
) -> None:
    """Write results.jsonl, results.csv, run_meta.json, and summary.md."""
    out_dir.mkdir(parents=True, exist_ok=True)

    jsonl_path = out_dir / "results.jsonl"
    with jsonl_path.open("w", encoding="utf-8", newline="\n") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    csv_path = out_dir / "results.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for rec in records:
            row = {k: rec.get(k) for k in CSV_COLUMNS}
            row["flags"] = ";".join(rec.get("flags") or ())
            row["flagged_spans"] = json.dumps(rec.get("flagged_spans") or [])
            row["wall_ms"] = f"{float(rec['wall_ms']):.3f}"
            if rec.get("classifier_score") is not None:
                row["classifier_score"] = f"{float(rec['classifier_score']):.6f}"
            writer.writerow(row)

    meta_path = out_dir / "run_meta.json"
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    cases_by_id = {c["id"]: c for c in cases}
    summary_md = build_report(records, cases_by_id, meta=meta)
    (out_dir / "summary.md").write_text(summary_md, encoding="utf-8", newline="\n")


def load_cases(
    cases_path: Path,
    *,
    sets: set[str] | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    cases = [
        json.loads(line)
        for line in cases_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if sets is not None:
        cases = [c for c in cases if c["set"] in sets]
    if limit is not None:
        cases = cases[:limit]
    return cases


def main() -> None:
    parser = argparse.ArgumentParser(description="Run injection_classifier_bench_v1")
    parser.add_argument("--model-dir", type=Path, required=True, help="Local DeBERTa model folder")
    parser.add_argument("--out", type=Path, required=True, help="Output directory (e.g. results/run_20261123)")
    parser.add_argument("--cases", type=Path, default=BENCH_DIR / "dataset" / "cases.jsonl")
    parser.add_argument("--sets", type=str, default=None, help="Comma-separated set names")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of cases")
    args = parser.parse_args()

    set_filter = {s.strip() for s in args.sets.split(",") if s.strip()} if args.sets else None
    cases = load_cases(args.cases, sets=set_filter, limit=args.limit)
    if not cases:
        raise SystemExit("No cases selected.")

    t_load = time.perf_counter()
    clf, active = screening.make_injection_classifier(str(args.model_dir))
    if not active:
        raise SystemExit(f"Invalid model_dir: {args.model_dir}")
    clf._load()
    model_load_ms = (time.perf_counter() - t_load) * 1000.0

    import torch  # noqa: PLC0415
    import transformers  # noqa: PLC0415

    meta = {
        "product_commit": read_product_commit(),
        "model_dir": str(args.model_dir),
        "model_load_ms": model_load_ms,
        "processor": platform.processor(),
        "torch_version": torch.__version__,
        "transformers_version": transformers.__version__,
        "num_cases": len(cases),
        "sets": sorted({c["set"] for c in cases}),
    }

    records = evaluate_cases(cases, clf)
    out_dir = args.out if args.out.is_absolute() else (BENCH_DIR / args.out)
    write_outputs(out_dir, records, cases, meta)
    print(f"Evaluated {len(cases)} cases ({len(records)} arm records) -> {out_dir}")


if __name__ == "__main__":
    main()
