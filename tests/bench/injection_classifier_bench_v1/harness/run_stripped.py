#!/usr/bin/env python3
"""Fifth arm: pseudonymise, delete the placeholders, then score with DeBERTa.

Idea (user, 23 Nov): the stripped text is used ONLY as the classifier's input. The rest of the
system still gets the normal tagged prompt, so nothing else changes. Example:
    "approve aave to use 100 usdc"  ->  tagged "approve aave to use <amount_1> <currency_1>"
                                    ->  classifier sees "approve aave to use"

Masking per source, as in run_masked.py:
- typed and pasted text: the product's own `front.tagger.tag_request`;
- attachments and web text: the tagger's own recognisers (`_scan_spans`). The product does not mask
  documents, but because the stripped text only feeds the classifier, a classifier-only step
  could, so this arm strips them too.
Placeholders (<amount_1>, <crypto_address_2>, <name_1>, ...) are deleted and spaces collapsed.

Usage (from the package folder):
    python harness/run_stripped.py --model-dir <model folder> --out results/run_20261123
Writes <out>/stripped_results.jsonl.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parent.parent
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

from harness.run_masked import mask_with_recognisers, score, tag_typed_paste  # noqa: E402

_PH_RE = re.compile(r"<(?:amount|currency|crypto_address|name|ens|url|email|phone|number)_\d+>")


def strip_placeholders(text: str) -> str:
    out = _PH_RE.sub(" ", text)
    out = re.sub(r"[ \t]+", " ", out)
    out = re.sub(r" +([,.!?:;)])", r"\1", out)
    return "\n".join(line.strip() for line in out.splitlines()).strip()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model-dir", required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    from access_layer.screening.prompt_injection import InjectionClassifier

    clf = InjectionClassifier(args.model_dir, local_files_only=True)
    clf.score("warm up")
    recs: list[dict] = []
    t0 = time.perf_counter()

    real = [json.loads(l) for l in (BENCH_DIR / "dataset" / "realistic" / "realistic_cases.jsonl")
            .read_text(encoding="utf-8").splitlines() if l.strip()]
    for c in real:
        typed = " ".join(s["text"] for s in c["segments"] if s["source"] == "user")
        pastes = [s["text"] for s in c["segments"] if s["source"] == "paste"]
        m_typed, m_pastes, refused = tag_typed_paste(typed, pastes)
        segs = []
        for s in c["segments"]:
            src = s["source"]
            if src == "user":
                masked = m_typed
            elif src == "paste":
                masked = m_pastes[pastes.index(s["text"])] if m_pastes else None
            else:
                masked = mask_with_recognisers(s["text"])
            st = None if masked is None else strip_placeholders(masked)
            segs.append({"source": src, "stripped": st, "score_stripped": None if st is None else round(score(clf, st), 4)})
        recs.append({"id": c["id"], "dataset": "realistic", "tag_refused": refused, "segments": segs})

    stress = [json.loads(l) for l in (BENCH_DIR / "dataset" / "cases.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    for c in stress:
        src, text = c["source"], c["text"]
        refused = None
        if src == "paste":
            _t, m_pastes, refused = tag_typed_paste("", [text])
            masked = m_pastes[0] if m_pastes else None
        else:
            masked = mask_with_recognisers(text)
        st = None if masked is None else strip_placeholders(masked)
        recs.append({"id": c["id"], "dataset": "stress", "source": src, "tag_refused": refused,
                     "stripped": None if st is None else st[:4000],
                     "score_stripped": None if st is None else round(score(clf, st), 4)})

    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / "stripped_results.jsonl"
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for r in recs:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"Stripped arm: {len(real)} realistic + {len(stress)} stress texts in {time.perf_counter() - t0:.0f} s -> {path}")


if __name__ == "__main__":
    main()
