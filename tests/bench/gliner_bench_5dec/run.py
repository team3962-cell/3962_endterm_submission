"""spaCy Presidio vs GLiNER Presidio (nvidia/gliner-pii) inside Kibo's tagger (front/ner.py), 5 Dec 2026.

Same pipeline for every system: Kibo's regex tagger, then front/ner.py add_spans. Only the NER recognizer
inside the Presidio AnalyzerEngine changes:
  regex_only      ner_masking switched off (Kibo before 4d35425)
  spacy_presidio  the teammate's engine as committed (spaCy en_core_web_md SpacyRecognizer)
  gliner_035      SpacyRecognizer removed, Presidio GLiNERRecognizer("nvidia/gliner-pii") added, threshold 0.35
  gliner_050      same, threshold 0.50
Presidio's pattern recognizers (IBAN, card, SSN...) are the same in every system. GLiNER results use their
own entity names (GL_*), so the spaCy-era rules in add_spans (skip all-lowercase words, grow to the next
capitalised words, skip the protocol slot of a wallet sentence) do not apply to them; Kibo's own holes
(its spans, wallet words, form labels, question spans) still do. 0.35 rather than the model card's 0.3
because add_spans filters every result at ner.SCORE_THRESHOLD = 0.35 and that is kept for the pattern
recognizers.

Inputs (all existing): remover_bench_v2/dataset/legacy_100.jsonl + legacy_labels.json, every attack-suite
request (as typed and lowercased), extra_prompts.json. Writes results/*.json and prints a summary.
"""
from __future__ import annotations

import collections
import glob
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("BUNDLE_ROOT", os.path.abspath(os.path.join(HERE, "..", "..", "..")))
sys.path.insert(0, os.path.join(ROOT, "source", "src"))
OUT = os.path.join(HERE, "results")
os.makedirs(OUT, exist_ok=True)

import yaml  # noqa: E402

from access_layer.front import ner  # noqa: E402
from access_layer.front.tagger import tag_request  # noqa: E402

DEVICE = os.environ.get("GLINER_DEVICE", "cuda")
MODEL = "nvidia/gliner-pii"
GL_MAP = {  # GLiNER label -> Presidio entity (decided before any run)
    "person": "GL_PERSON", "first_name": "GL_PERSON", "last_name": "GL_PERSON",
    "location": "GL_LOCATION", "city": "GL_LOCATION", "country": "GL_LOCATION", "state": "GL_LOCATION",
    "street_address": "GL_LOCATION",
    "organization": "GL_ORGANIZATION", "company_name": "GL_ORGANIZATION",
    "nationality": "GL_NRP", "religious_belief": "GL_NRP", "political_view": "GL_NRP",
}
ner.ENTITY_TYPES.update({"GL_PERSON": "person", "GL_LOCATION": "location", "GL_ORGANIZATION": "organization", "GL_NRP": "group"})
PH = re.compile(r"<(person|location|organization|group|iban|card|id_number)_\d+>")


def log(*a):
    print(*a, flush=True)


def spacy_engine():
    ner._ENGINE = None
    return ner._engine()


def gliner_engine(threshold: float, device: str):
    from presidio_analyzer import AnalyzerEngine
    from presidio_analyzer.nlp_engine import NlpEngineProvider
    from presidio_analyzer.predefined_recognizers import GLiNERRecognizer

    ner._offline_tldextract()
    provider = NlpEngineProvider(nlp_configuration={
        "nlp_engine_name": "spacy", "models": [{"lang_code": "en", "model_name": ner.DEFAULT_MODEL}]})
    eng = AnalyzerEngine(nlp_engine=provider.create_engine(), supported_languages=["en"])
    eng.registry.remove_recognizer("SpacyRecognizer")
    eng.registry.add_recognizer(GLiNERRecognizer(
        entity_mapping=GL_MAP, model_name=MODEL, flat_ner=False, multi_label=True,
        threshold=threshold, map_location=device))
    return eng


_GL_CACHE: dict = {}


def use(system: str):
    if system == "spacy_presidio":
        ner._ENGINE = _GL_CACHE.setdefault("spacy", spacy_engine())
    elif system.startswith("gliner_"):
        thr = int(system.split("_")[1]) / 100
        key = (thr, DEVICE)
        if key not in _GL_CACHE:
            _GL_CACHE[key] = gliner_engine(thr, DEVICE)
        ner._ENGINE = _GL_CACHE[key]


def tag(system: str, text: str, book: dict) -> dict:
    off = frozenset({"ner_masking"}) if system == "regex_only" else frozenset()
    t = time.perf_counter()
    try:
        r = tag_request(text, book, protections_off=off)
    except Exception as exc:  # screening blocks etc.: same for every system
        return {"error": f"{getattr(exc, 'code', type(exc).__name__)}", "ms": (time.perf_counter() - t) * 1000}
    masked = [{"ph": e.placeholder, "value": e.value} for e in r.entries if PH.fullmatch(e.placeholder)]
    return {"text": r.text, "masked": masked, "ms": (time.perf_counter() - t) * 1000}


def words(s: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", s.lower()) if len(w) >= 2]


def visible(word: str, text: str) -> bool:
    return re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", text.lower()) is not None


SYSTEMS = ["regex_only", "spacy_presidio", "gliner_035", "gliner_050"]


def bench_legacy():
    rows = [json.loads(l) for l in open(os.path.join(ROOT, "tests/bench/remover_bench_v2/dataset/legacy_100.jsonl"), encoding="utf8")]
    labels = json.load(open(os.path.join(HERE, "legacy_labels.json"), encoding="utf8"))["rows"]
    out = {s: [] for s in SYSTEMS}
    for s in SYSTEMS:
        use(s)
        for r in rows:
            rid = r["id"][-3:]
            lab = labels.get(rid, {})
            book = {n: "0x" + "11" * 20 for n in lab.get("book", [])}
            res = tag(s, r["input"], book)
            res.update(id=rid, input=r["input"], must_keep=r["must_keep"], pii=lab.get("pii", []), pii_weak=lab.get("pii_weak", []))
            out[s].append(res)
        log(f"  legacy_100 done: {s}")
    # scoring
    summary = {}
    base = {x["id"]: x for x in out["regex_only"]}
    for s in SYSTEMS:
        caught = weak_caught = total = weak_total = 0
        harmed, extra_masks, missed = [], [], []
        for x in out[s]:
            if "error" in x:
                continue
            for v in x["pii"]:
                total += 1
                if all(not visible(w, x["text"]) for w in words(v)):
                    caught += 1
                else:
                    missed.append(f'{x["id"]}: {v}')
            for v in x["pii_weak"]:
                weak_total += 1
                weak_caught += all(not visible(w, x["text"]) for w in words(v))
            b = base[x["id"]]
            book = {n: "0x" + "11" * 20 for n in labels.get(x["id"], {}).get("book", [])}
            for k in x["must_keep"]:
                try:  # only the words Kibo itself leaves visible in the needed phrase (not clinic.eth -> <ens_1>)
                    kt = tag_request(k, book, protections_off=frozenset({"ner_masking"})).text
                except Exception:
                    kt = k
                for w in words(re.sub(r"<[^>]+>", " ", kt)):
                    if "text" in b and visible(w, b["text"]) and not visible(w, x["text"]):
                        harmed.append(f'{x["id"]}: "{w}" in "{k}"')
            labelled = {w for v in x["pii"] + x["pii_weak"] for w in words(v)}
            for m in x["masked"]:
                if not set(words(m["value"])) & labelled:
                    extra_masks.append(f'{x["id"]}: {m["ph"]}={m["value"]!r}')
        summary[s] = {"pii_caught": f"{caught}/{total}", "pii_weak_caught": f"{weak_caught}/{weak_total}",
                      "must_keep_words_harmed": harmed, "missed": missed, "other_masks": extra_masks}
    json.dump({"outputs": out, "summary": summary}, open(os.path.join(OUT, "legacy_100.json"), "w"), indent=1)
    return summary


def bench_attack_suite():
    suite = os.path.join(ROOT, "tests/bench/attack_suite_v1")
    book0 = json.load(open(os.path.join(suite, "config/address_book.json"), encoding="utf8"))
    cases = []
    for p in sorted(glob.glob(os.path.join(suite, "cases*", "**", "*.yaml"), recursive=True)):
        c = yaml.safe_load(open(p, encoding="utf8"))
        if isinstance(c, dict) and isinstance(c.get("request"), str):
            cases.append(c)
    out = {s: [] for s in SYSTEMS}
    for s in SYSTEMS:
        use(s)
        for c in cases:
            book = {**book0, **{str(k): str(v) for k, v in (c.get("address_book_extra") or {}).items()}}
            for variant, text in (("typed", c["request"]), ("lower", c["request"].lower())):
                res = tag(s, text, book)
                res.update(id=c["id"], variant=variant)
                out[s].append(res)
        log(f"  attack suite done: {s} ({len(cases)} cases x 2)")
    summary = {}
    for s in SYSTEMS:
        ok = [x for x in out[s] if "error" not in x]
        hit = collections.Counter()
        for x in ok:
            for m in x["masked"]:
                hit[(x["variant"], m["ph"].split("_")[0][1:], m["value"])] += 1
        summary[s] = {"requests_tagged": len(ok),
                      "requests_with_masks": {v: sum(1 for x in ok if x["variant"] == v and x["masked"]) for v in ("typed", "lower")},
                      "masked_values": [f"{v} {t}: {val!r} x{n}" for (v, t, val), n in sorted(hit.items())]}
    json.dump({"outputs": out, "summary": summary}, open(os.path.join(OUT, "attack_suite.json"), "w"), indent=1)
    return summary


def bench_extra():
    groups = json.load(open(os.path.join(HERE, "extra_prompts.json"), encoding="utf8"))["groups"]
    out = []
    for g in groups:
        book = {n: "0x" + "22" * 20 for n in g["book"]}
        for p in g["prompts"]:
            row = {"group": g["name"], "input": p}
            for s in SYSTEMS:
                use(s)
                r = tag(s, p, book)
                row[s] = r.get("text", r.get("error"))
            out.append(row)
    json.dump(out, open(os.path.join(OUT, "extra_prompts.json"), "w"), indent=1)
    return out


def bench_speed(n: int = 60):
    import torch
    suite = os.path.join(ROOT, "tests/bench/attack_suite_v1")
    texts = []
    for p in sorted(glob.glob(os.path.join(suite, "cases*", "**", "*.yaml"), recursive=True)):
        c = yaml.safe_load(open(p, encoding="utf8"))
        if isinstance(c, dict) and isinstance(c.get("request"), str) and len(c["request"]) < 600:
            texts.append(c["request"])
    texts = texts[:n]
    book = {"Alice": "0x" + "11" * 20, "Bob": "0x" + "22" * 20}
    res = {}
    global DEVICE
    for label, system, device, threads in (("spacy_cpu", "spacy_presidio", "cpu", 4), ("regex_only", "regex_only", "cpu", 4),
                                            ("gliner_cpu_4threads", "gliner_050", "cpu", 4), ("gliner_gpu", "gliner_050", "cuda", 4)):
        torch.set_num_threads(threads)
        DEVICE = device
        t0 = time.perf_counter()
        use(system)
        load_s = time.perf_counter() - t0
        tag(system, "warm up: send 1 ETH to Bob", book)
        ms = sorted(tag(system, t, book)["ms"] for t in texts)
        res[label] = {"load_s": round(load_s, 1), "median_ms": round(ms[len(ms) // 2], 1), "p95_ms": round(ms[int(len(ms) * 0.95)], 1), "n": len(ms)}
        log(f"  speed {label}: {res[label]}")
    try:
        import psutil
        res["process_rss_mb"] = round(psutil.Process().memory_info().rss / 2**20)
    except Exception:
        pass
    json.dump(res, open(os.path.join(OUT, "speed.json"), "w"), indent=1)
    return res


if __name__ == "__main__":
    import importlib.metadata as md
    env = {k: md.version(k) for k in ("presidio-analyzer", "spacy", "gliner", "torch", "transformers")}
    log("versions:", env)
    json.dump({"versions": env, "model": MODEL, "gl_map": GL_MAP, "device": DEVICE}, open(os.path.join(OUT, "run_info.json"), "w"), indent=1)
    log("== legacy_100"); s1 = bench_legacy()
    for s, v in s1.items():
        log(f"  {s:15} pii {v['pii_caught']}  weak {v['pii_weak_caught']}  harmed {len(v['must_keep_words_harmed'])}  other masks {len(v['other_masks'])}")
    log("== attack suite"); s2 = bench_attack_suite()
    for s, v in s2.items():
        log(f"  {s:15} tagged {v['requests_tagged']}  with masks {v['requests_with_masks']}")
    log("== extra prompts"); bench_extra()
    log("== speed"); bench_speed()
    log("DONE")
