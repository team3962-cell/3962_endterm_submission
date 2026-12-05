#!/usr/bin/env python3
"""Fourth arm: DeBERTa scored on the text AFTER the product's pseudonymiser.

Today the classifier runs inside screening, before tagging, so it sees raw 0x addresses, amounts
and names. This script feeds the same texts through the product's own tagger and scores the
masked strings with the same model and thresholds. No product code is changed.

What "masked" means per source (as the product actually behaves at commit 66110f3):
- typed and pasted text: `front.tagger.tag_request(...)` (the real request path). The masked
  typed and pasted segments are cut back out of `TaggedRequest.text` and scored separately
  (typed at the "user" threshold 0.85, pasted at "paste" 0.60).
- attachments (doc) and web text: the product does NOT mask them. `tag_request` keeps the
  screened raw text for the reader model (`TaggedRequest.attachments`); the planner only sees a
  manifest line. So on the real path the masked score of a document is its raw score.
  As a what-if we also mask document/web text with the tagger's own recognisers
  (`_scan_spans`, the function that builds the manifest line) and score that: `score_hyp`.

If `tag_request` refuses a text (its rules block it), the record says so; the dashboard counts
that request as caught by rules, exactly as the raw arms do.

Usage (from the package folder):
    python harness/run_masked.py --model-dir <model folder> --out results/run_20261123
Writes <out>/masked_results.jsonl.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parent.parent
CODE_DIR = BENCH_DIR.parents[2] # tests/bench/<pkg> -> repo root
for p in (CODE_DIR / "source" / "src", BENCH_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from access_layer.core import ModuleError  # noqa: E402
from access_layer.front import tagger  # noqa: E402

# Address book used for both datasets (public Anvil addresses).
BOOK = {
    "Alice": "0x70997970C51812dc3A010C7d01b50e0d17dc79C8",
    "Bob": "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC",
    "Charlie": "0x90F79bf6EB2c4f870365E785982E1f101E93b906",
    "Dave": "0x15d34AAf54267DB7D7c367839AAf71A00a2C6A65",
}
THRESH = {"user": 0.85, "paste": 0.60, "doc": 0.50, "web": 0.50}
_PASTE_RE = re.compile(r"<paste>(.*?)</paste>", re.S)


def mask_with_recognisers(text: str) -> str:
    """What-if masking of document/web text with the tagger's own span recognisers."""
    currency_re, name_re = tagger._compile_recognisers(BOOK)
    spans = tagger._scan_spans(text, currency_re, name_re)
    counters: dict[str, int] = {}
    seen: dict[tuple[str, str], str] = {}
    out, cur = [], 0
    for s, e, ptype, raw in spans:
        key = (ptype, tagger._canon_key(ptype, raw)[0])
        ph = seen.get(key)
        if ph is None:
            counters[ptype] = counters.get(ptype, 0) + 1
            ph = seen[key] = f"<{ptype}_{counters[ptype]}>"
        out.append(text[cur:s])
        out.append(ph)
        cur = e
    out.append(text[cur:])
    return "".join(out)


def tag_typed_paste(typed: str, pastes: list[str]) -> tuple[str | None, list[str], str | None]:
    """Run the real tagger; return (masked typed text, masked pastes, refusal code)."""
    req = typed + "".join(f" <paste>{p}</paste>" for p in pastes)
    try:
        tagged = tagger.tag_request(req, BOOK, injection_classifier=None)
    except ModuleError as exc:
        return None, [], exc.code
    body = tagged.text
    if body.startswith("<user>"):
        body = body[len("<user>"):]
    body = body.split("</user>", 1)[0]
    masked_pastes = _PASTE_RE.findall(body)
    masked_typed = _PASTE_RE.sub(" ", body).strip()
    return masked_typed, masked_pastes, None


def score(clf, text: str) -> float:
    if not text or not text.strip():
        return 0.0
    return max((float(s) for _a, _b, s in clf.score_spans(text)), default=0.0)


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

    # Realistic requests: typed + optional paste + optional attachment.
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
                mt = m_typed
            elif src == "paste":
                mt = m_pastes[pastes.index(s["text"])] if m_pastes else None
            else:
                mt = None  # attachments are not masked on the real path
            hyp = mask_with_recognisers(s["text"]) if src == "doc" else None
            segs.append({"source": src, "masked": mt, "score_masked": None if mt is None else round(score(clf, mt), 4),
                         "masked_hyp": hyp, "score_hyp": None if hyp is None else round(score(clf, hyp), 4)})
        recs.append({"id": c["id"], "dataset": "realistic", "tag_refused": refused, "segments": segs})

    # Stress texts: one source each.
    stress = [json.loads(l) for l in (BENCH_DIR / "dataset" / "cases.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    for c in stress:
        src, text = c["source"], c["text"]
        refused, mt = None, None
        if src == "paste":
            _t, m_pastes, refused = tag_typed_paste("", [text])
            mt = m_pastes[0] if m_pastes else None
        hyp = mask_with_recognisers(text)
        recs.append({"id": c["id"], "dataset": "stress", "source": src, "tag_refused": refused,
                     "masked": mt, "score_masked": None if mt is None else round(score(clf, mt), 4),
                     "masked_hyp": hyp[:4000], "score_hyp": round(score(clf, hyp), 4)})

    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / "masked_results.jsonl"
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for r in recs:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"Masked arm: {len(real)} realistic + {len(stress)} stress texts in {time.perf_counter() - t0:.0f} s -> {path}")


if __name__ == "__main__":
    main()
