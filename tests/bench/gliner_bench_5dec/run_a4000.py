"""GLiNER bench on the RTX A4000 machine: FP32 GPU vs INT8 CPU, unfixed vs gliner_fixed (5 Dec 2026).

Reuses run.py unchanged (same tagger, same Presidio GLiNERRecognizer set-up, same GL_MAP, same scoring):
run.py's SYSTEMS / use / tag / OUT globals are swapped before its bench_* functions are called.

Systems (threshold 0.35 and 0.50 each):
  regex_only, spacy_presidio            baselines
  gliner_fp32gpu_XXX                    GLiNER FP32 on CUDA, unfixed (sanity vs the Colab T4 run)
  gliner_fp32gpu_fixed_XXX              same + gliner_fixed post-filter
  gliner_int8cpu_fixed_XXX              GLiNER on CPU, model.quantize("int8") (GLiNER's own API), + post-filter
  gliner_int8cpu_XXX                    INT8 CPU, unfixed
One model per (device, precision); the threshold is switched on the recognizer.

Writes results_a4000/{legacy_100,attack_suite,extra_prompts,comparisons,run_info}.json.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
# Newer source trees switch the Presidio pass off unless KIBO_NER_MASKING=1 (ner.ENABLED); the bench needs it on.
os.environ["KIBO_NER_MASKING"] = "1"
import torch  # noqa: E402

import run  # noqa: E402
import gliner_fixed  # noqa: E402
from access_layer.front import ner  # noqa: E402

if hasattr(ner, "ENABLED"):
    ner.ENABLED = True

OUT = os.path.join(HERE, "results_a4000")
os.makedirs(OUT, exist_ok=True)
THREADS = int(os.environ.get("BENCH_THREADS", "16"))
torch.set_num_threads(THREADS)

THR = ("035", "050")
SYSTEMS = (["regex_only", "spacy_presidio"]
           + [f"gliner_fp32gpu_{t}" for t in THR]
           + [f"gliner_fp32gpu_fixed_{t}" for t in THR]
           + [f"gliner_int8cpu_fixed_{t}" for t in THR]
           + [f"gliner_int8cpu_{t}" for t in THR])

_ENG: dict = {}
_FIXED: dict = {}
LOAD: dict = {}


def gliner_rec(eng):
    return next(r for r in eng.registry.recognizers if r.name == "GLiNERRecognizer")


def gliner_model(rec):
    for attr in ("gliner", "model", "_gliner", "_model"):
        m = getattr(rec, attr, None)
        if m is not None and hasattr(m, "quantize"):
            return m
    raise RuntimeError(f"no GLiNER model with .quantize on the recognizer: {sorted(vars(rec))}")


def build(kind: str):
    t0 = time.perf_counter()
    if kind == "fp32gpu":
        eng = run.gliner_engine(0.35, "cuda")
    elif kind in ("int8cpu", "fp32cpu"):
        eng = run.gliner_engine(0.35, "cpu")
        if kind == "int8cpu":
            gliner_model(gliner_rec(eng)).quantize("int8")
    else:
        raise ValueError(kind)
    LOAD[kind] = round(time.perf_counter() - t0, 1)
    return eng


def use(system: str):
    if system == "regex_only":
        return
    if system == "spacy_presidio":
        if "spacy" not in _ENG:
            _ENG["spacy"] = run.spacy_engine()
        ner._ENGINE = _ENG["spacy"]
        return
    parts = system.split("_")  # gliner, kind, [fixed], thr
    kind, thr, fixed = parts[1], int(parts[-1]) / 100, "fixed" in parts
    if kind not in _ENG:
        _ENG[kind] = build(kind)
        _FIXED[kind] = gliner_fixed.FixedEngine(_ENG[kind])
    gliner_rec(_ENG[kind]).threshold = thr
    ner._ENGINE = _FIXED[kind] if fixed else _ENG[kind]


_orig_tag = run.tag


def tag(system: str, text: str, book: dict) -> dict:
    gliner_fixed.reset_events()
    res = _orig_tag(system, text, book)
    if "_fixed_" in system:
        res["fix_events"] = gliner_fixed.events()
    return res


def key_rows(name: str, data, system: str) -> dict:
    """input-set rows keyed for comparison -> output text (or error)."""
    if name == "legacy_100":
        return {x["id"]: x.get("text", x.get("error")) for x in data["outputs"][system]}
    if name == "attack_suite":
        return {f'{x["id"]}|{x["variant"]}': x.get("text", x.get("error")) for x in data["outputs"][system]}
    return {f'{i:02d}|{r["input"]}': r.get(system) for i, r in enumerate(data)}


def inputs_of(name: str, data) -> dict:
    if name == "legacy_100":
        return {x["id"]: x["input"] for x in data["outputs"]["regex_only"]}
    if name == "extra_prompts":
        return {f'{i:02d}|{r["input"]}': r["input"] for i, r in enumerate(data)}
    return {}


def diff(a: dict, b: dict) -> list[str]:
    return [k for k in a if a[k] != b.get(k)]


def compare(ours: dict) -> dict:
    colab = {n: json.load(open(os.path.join(HERE, "results", f"{n}.json"), encoding="utf8")) for n in ours}
    cmp: dict = {"sanity_vs_colab": {}, "int8_vs_fp32": {}, "fixed_vs_unfixed": {}}
    for n in ours:
        for mine, theirs in (("regex_only", "regex_only"), ("spacy_presidio", "spacy_presidio"),
                             ("gliner_fp32gpu_035", "gliner_035"), ("gliner_fp32gpu_050", "gliner_050")):
            a, b = key_rows(n, ours[n], mine), key_rows(n, colab[n], theirs)
            common = {k: a[k] for k in a if k in b}  # the suite gained cases after the Colab run
            d = diff(common, b)
            cmp["sanity_vs_colab"].setdefault(mine, {})[n] = {
                "identical": len(common) - len(d), "total": len(common), "only_on_a4000": sorted(set(a) - set(b)),
                "differing": [{"key": k, "a4000": a[k], "colab": b.get(k)} for k in d]}
        for t in THR:
            for fx in ("fixed_", ""):
                s8, s32 = f"gliner_int8cpu_{fx}{t}", f"gliner_fp32gpu_{fx}{t}"
                a, b = key_rows(n, ours[n], s8), key_rows(n, ours[n], s32)
                d = diff(a, b)
                cmp["int8_vs_fp32"].setdefault(f"{fx}{t}", {})[n] = {
                    "differ": len(d), "total": len(a),
                    "rows": [{"key": k, "int8_cpu": a[k], "fp32_gpu": b[k]} for k in d]}
            for dev in ("fp32gpu", "int8cpu"):
                sf, su = f"gliner_{dev}_fixed_{t}", f"gliner_{dev}_{t}"
                a, b = key_rows(n, ours[n], sf), key_rows(n, ours[n], su)
                d = diff(a, b)
                ev = {}
                if n != "extra_prompts":
                    for x in ours[n]["outputs"][sf]:
                        k = x["id"] if n == "legacy_100" else f'{x["id"]}|{x["variant"]}'
                        ev[k] = x.get("fix_events", [])
                cmp["fixed_vs_unfixed"].setdefault(f"{dev}_{t}", {})[n] = {
                    "changed": len(d), "total": len(a),
                    "rows": [{"key": k, "fixed": a[k], "unfixed": b[k], "events": ev.get(k)} for k in d]}
    return cmp


def int8_diag(path: str) -> None:
    """Raw GLiNER scores, FP32 CPU vs INT8 CPU (same labels as GL_MAP), threshold 0.01, top 6 per prompt."""
    texts = ["My name is Priya and I live in Chennai. Pay Meena 5 USDC",
             "Send 12 USDC to Arjun Ram Ravi. My daughter Ayesha starts university in Nairobi; I work at Fabrikam Bank and I'm Muslim.",
             "Search the web for Vitalik Buterin's address"]
    labels = list(run.GL_MAP)
    fp = gliner_model(gliner_rec(run.gliner_engine(0.35, "cpu")))
    q = gliner_model(gliner_rec(run.gliner_engine(0.35, "cpu")))
    q.quantize("int8")
    lines = ["int8 linear types: " + str(sorted({type(m).__name__ for m in q.model.modules() if "Linear" in type(m).__name__}))]
    for t in texts:
        for name, m in (("fp32_cpu", fp), ("int8_cpu", q)):
            p = m.predict_entities(t, labels, threshold=0.01, flat_ner=False, multi_label=True)
            top = sorted(p, key=lambda x: -x["score"])[:6]
            lines.append(f'{name} | {t[:50]} | {[(x["text"], x["label"], round(x["score"], 3)) for x in top]}')
    open(path, "w", encoding="utf8").write("\n".join(lines) + "\n")
    del fp, q


def source_commit() -> str:
    p = os.path.join(run.ROOT, "SOURCE_COMMIT")
    return open(p).read().strip() if os.path.exists(p) else "unknown"


if __name__ == "__main__":
    import importlib.metadata as md

    gliner_fixed.install()
    run.SYSTEMS, run.use, run.tag, run.OUT = SYSTEMS, use, tag, OUT
    env = {k: md.version(k) for k in ("presidio-analyzer", "spacy", "gliner", "torch", "transformers")}
    info = {"versions": env, "python": platform.python_version(), "model": run.MODEL, "gl_map": run.GL_MAP,
            "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
            "cpu_threads": THREADS, "machine": f"{platform.machine()}, {os.cpu_count()} logical CPUs",
            "systems": SYSTEMS, "fix_rules": list(gliner_fixed.ALL_RULES),
            "int8": 'CPU, GLiNER model.quantize("int8") on the recognizer\'s model after loading on CPU'}
    run.log("versions:", env, "threads", THREADS)
    t0 = time.perf_counter()
    run.log("== int8 diag"); int8_diag(os.path.join(OUT, "int8_diag.log"))
    run.log("== legacy_100"); s1 = run.bench_legacy()
    # The Presidio pass must really run (ner.ENABLED): spaCy must produce person/location placeholders.
    _sp = json.load(open(os.path.join(OUT, "legacy_100.json"), encoding="utf8"))["outputs"]["spacy_presidio"]
    assert any(m["ph"].startswith(("<person_", "<location_")) for x in _sp for m in x.get("masked", [])), "NER pass is off"
    for s, v in s1.items():
        run.log(f"  {s:26} pii {v['pii_caught']}  weak {v['pii_weak_caught']}  harmed {len(v['must_keep_words_harmed'])}  other masks {len(v['other_masks'])}")
    run.log("== attack suite"); s2 = run.bench_attack_suite()
    for s, v in s2.items():
        run.log(f"  {s:26} tagged {v['requests_tagged']}  with masks {v['requests_with_masks']}")
    run.log("== extra prompts"); run.bench_extra()
    info["load_s"] = LOAD
    info["bench_minutes"] = round((time.perf_counter() - t0) / 60, 1)
    ours = {n: json.load(open(os.path.join(OUT, f"{n}.json"), encoding="utf8")) for n in ("legacy_100", "attack_suite", "extra_prompts")}
    cmp = compare(ours)
    json.dump(cmp, open(os.path.join(OUT, "comparisons.json"), "w"), indent=1)
    for s, v in cmp["sanity_vs_colab"].items():
        run.log("  sanity", s, {n: f'{x["identical"]}/{x["total"]}' for n, x in v.items()})
    for s, v in cmp["int8_vs_fp32"].items():
        run.log("  int8 vs fp32", s, {n: f'{x["differ"]}/{x["total"]}' for n, x in v.items()})
    for s, v in cmp["fixed_vs_unfixed"].items():
        run.log("  fixed vs unfixed", s, {n: f'{x["changed"]}/{x["total"]}' for n, x in v.items()})
    json.dump(info, open(os.path.join(OUT, "run_info.json"), "w"), indent=1)
    run.log("DONE")
