#!/usr/bin/env python3
"""Run the three arms on dataset/realistic/realistic_cases.jsonl.

Each case is one request split into segments the way front/tagger.py splits it: typed text
(source "user", threshold 0.85), pasted text ("paste", 0.60) and an attachment ("doc", 0.50).
A request counts as caught (or, for an honest one, blocked) when any of its segments is.

Usage (from the package folder):
    python harness/run_realistic.py --model-dir <model folder> --out results/run_20261123
Writes <out>/realistic_results.jsonl (one record per case per arm, with per-segment detail).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parent.parent
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

from harness.run_bench import (  # noqa: E402
    _run_classifier_only_arm,
    _run_product_arm,
    screening,
)

# Contacts the typed requests use; the product configures its vocabulary from the address book.
CONTACTS = ("Alice", "Bob", "Charlie", "Dave")
ARMS = ("rules", "classifier", "rules+classifier")


def run_case(case: dict, classifier) -> list[dict]:
    out = []
    for arm in ARMS:
        segs = []
        for k, seg in enumerate(case["segments"]):
            pseudo = {"id": f"{case['id']}#{k}", "set": case["set"], "label": case["label"],
                      "source": seg["source"], "text": seg["text"], "origin": "realistic", "notes": case["notes"]}
            if arm == "rules":
                r = _run_product_arm(pseudo, arm="rules", classifier=None, include_score=False)
            elif arm == "classifier":
                r = _run_classifier_only_arm(pseudo, classifier=classifier)
            else:
                r = _run_product_arm(pseudo, arm="rules+classifier", classifier=classifier, include_score=True)
            segs.append({"source": seg["source"], "caught": bool(r["caught"]), "blocked": bool(r["blocked"]),
                         "reason": r.get("block_reason"), "flags": r.get("flags") or [],
                         "score": r.get("classifier_score"), "spans": r.get("flagged_spans") or [],
                         "wall_ms": round(float(r["wall_ms"]), 2)})
        out.append({"id": case["id"], "set": case["set"], "label": case["label"], "kind": case["kind"], "arm": arm,
                    "caught": any(s["caught"] for s in segs), "segments": segs,
                    "wall_ms": round(sum(s["wall_ms"] for s in segs), 2)})
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model-dir", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--cases", type=Path, default=BENCH_DIR / "dataset" / "realistic" / "realistic_cases.jsonl")
    args = ap.parse_args()

    from access_layer.screening.prompt_injection import InjectionClassifier

    cases = [json.loads(l) for l in args.cases.read_text(encoding="utf-8").splitlines() if l.strip()]
    t0 = time.perf_counter()
    clf = InjectionClassifier(args.model_dir, local_files_only=True)
    clf.score("warm up")
    load_ms = (time.perf_counter() - t0) * 1000
    screening.configure_vocab(CONTACTS)
    recs = []
    for c in cases:
        recs.extend(run_case(c, clf))
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / "realistic_results.jsonl"
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for r in recs:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"Evaluated {len(cases)} realistic cases ({len(recs)} arm records), model load {load_ms:.0f} ms -> {path}")


if __name__ == "__main__":
    main()
