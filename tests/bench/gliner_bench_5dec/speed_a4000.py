"""Speed of one tagging step on the A4000 machine, one configuration per process (clean load time and RSS).

usage: python speed_a4000.py fp32gpu|fp32cpu|int8cpu|spacy|regex
Same 60 attack-suite prompts and book as run.py bench_speed (first 60 requests shorter than 600 chars),
threshold 0.50, gliner_fixed post-filter on (GLiNER configs). For each of 16 and 4 torch threads: one
warm-up request, then the 60 prompts; median and p95 the way run.py computes them. Appends to
results_a4000/speed.json.
"""
from __future__ import annotations

import glob
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import psutil  # noqa: E402
import torch  # noqa: E402
import yaml  # noqa: E402

import run  # noqa: E402
import run_a4000  # noqa: E402
import gliner_fixed  # noqa: E402
from access_layer.front import ner  # noqa: E402

if hasattr(ner, "ENABLED"):  # newer source trees: Presidio pass off unless KIBO_NER_MASKING=1
    ner.ENABLED = True

kind = sys.argv[1]
OUT = os.path.join(HERE, "results_a4000", "speed.json")
suite = os.path.join(run.ROOT, "tests/bench/attack_suite_v1")
texts = []
for p in sorted(glob.glob(os.path.join(suite, "cases*", "**", "*.yaml"), recursive=True)):
    c = yaml.safe_load(open(p, encoding="utf8"))
    if isinstance(c, dict) and isinstance(c.get("request"), str) and len(c["request"]) < 600:
        texts.append(c["request"])
texts = texts[:60]
book = {"Alice": "0x" + "11" * 20, "Bob": "0x" + "22" * 20}

gliner_fixed.install()
torch.set_num_threads(16)
rss0 = psutil.Process().memory_info().rss
t0 = time.perf_counter()
if kind == "regex":
    system = "regex_only"
elif kind == "spacy":
    system = "spacy_presidio"
    ner._ENGINE = run.spacy_engine()
else:
    system = f"gliner_{kind}_fixed_050"
    eng = run_a4000.build(kind)
    run_a4000.gliner_rec(eng).threshold = 0.50
    ner._ENGINE = gliner_fixed.FixedEngine(eng)
load_s = time.perf_counter() - t0
res = {"load_s": round(load_s, 1), "rss_after_load_mb": round(psutil.Process().memory_info().rss / 2**20),
       "rss_before_load_mb": round(rss0 / 2**20), "n": len(texts), "threshold": 0.5,
       "fixed": kind not in ("regex", "spacy")}
for threads in (16, 4):
    torch.set_num_threads(threads)
    run.tag(system, "warm up: send 1 ETH to Bob", book)
    ms = sorted(run.tag(system, t, book)["ms"] for t in texts)
    res[f"threads_{threads}"] = {"median_ms": round(ms[len(ms) // 2], 1), "p95_ms": round(ms[int(len(ms) * 0.95)], 1)}
    print(kind, threads, res[f"threads_{threads}"], flush=True)
import resource  # noqa: E402

res["rss_end_mb"] = round(psutil.Process().memory_info().rss / 2**20)
res["rss_peak_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)  # Linux: KiB
if kind == "fp32gpu":
    res["cuda_max_allocated_mb"] = round(torch.cuda.max_memory_allocated() / 2**20)
allres = json.load(open(OUT)) if os.path.exists(OUT) else {}
allres[kind] = res
json.dump(allres, open(OUT, "w"), indent=1)
print(kind, res, flush=True)
