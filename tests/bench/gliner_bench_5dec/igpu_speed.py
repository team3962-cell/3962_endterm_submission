"""GLiNER Presidio latency on the laptop's Intel iGPU (PyTorch XPU), 20 prompts, thresholds 0.35 and 0.5.

Same pipeline as run.py (Kibo tagger + front/ner.py, Presidio GLiNERRecognizer). Prompts: the first 20
attack-suite requests of the Colab speed set. Also checks the masks match the Colab GPU run for the same
prompts. Writes results/igpu_speed.json.
"""
from __future__ import annotations

import json
import os
import sys
import time

os.environ.setdefault("GLINER_DEVICE", "xpu")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import torch  # noqa: E402

import run  # noqa: E402  (same engines, mapping and tag())

assert torch.xpu.is_available(), "Intel GPU (XPU) not visible to PyTorch"
N = 20
texts = []
import glob  # noqa: E402

import yaml  # noqa: E402

suite = os.path.join(run.ROOT, "tests/bench/attack_suite_v1")
for p in sorted(glob.glob(os.path.join(suite, "cases*", "**", "*.yaml"), recursive=True)):
    c = yaml.safe_load(open(p, encoding="utf8"))
    if isinstance(c, dict) and isinstance(c.get("request"), str) and len(c["request"]) < 600:
        texts.append((c["id"], c["request"]))
texts = texts[:N]
book = json.load(open(os.path.join(suite, "config/address_book.json"), encoding="utf8"))

colab = json.load(open(os.path.join(run.OUT, "attack_suite.json"), encoding="utf8"))["outputs"]
out = {"device": torch.xpu.get_device_name(0), "torch": torch.__version__, "n": N,
       "note": f"Laptop: {torch.xpu.get_device_name(0)} via PyTorch {torch.__version__} (XPU). 20 attack-suite prompts per threshold, after one warm-up request."}
from access_layer.front import ner  # noqa: E402
from access_layer.front.tagger import tag_request  # noqa: E402

t0 = time.perf_counter()
run.use("gliner_035")  # one model on the iGPU; only the threshold changes for 0.5
load_s = time.perf_counter() - t0
rec = next(r for r in ner._ENGINE.registry.recognizers if r.name == "GLiNERRecognizer")
for system, thr in (("gliner_035", 0.35), ("gliner_050", 0.50)):
    rec.threshold = thr
    tag_request("warm up: send 1 ETH to Bob", book)  # raises if the iGPU run fails
    ms, same, errors = [], 0, []
    ref = {(x["id"], x["variant"]): x for x in colab[system]}
    for cid, text in texts:
        t = time.perf_counter()
        try:
            got = tag_request(text, book).text
        except Exception as exc:  # screening refusals are expected for some cases; anything else is an iGPU failure
            got = None
            if getattr(exc, "module", "") != "screening":
                errors.append(f"{cid}: {type(exc).__name__}: {str(exc)[:120]}")
        ms.append((time.perf_counter() - t) * 1000)
        same += got == ref[(cid, "typed")].get("text")
        print(f"  {system} {cid:28} {ms[-1]:8.0f} ms", flush=True)
    if errors:
        raise SystemExit(f"{system}: {len(errors)} requests failed on the iGPU: {errors[:3]}")
    s = sorted(ms)
    out[f"{system} on iGPU"] = {"load_s": round(load_s, 1), "median_ms": round(s[len(s) // 2], 1),
                               "p95_ms": round(s[int(len(s) * 0.95)], 1), "max_ms": round(s[-1], 1), "n": len(s),
                               "same_output_as_colab": f"{same}/{len(s)}"}
    print(system, out[f"{system} on iGPU"], flush=True)
out["xpu_peak_mem_mb"] = round(torch.xpu.max_memory_allocated() / 2**20)
json.dump(out, open(os.path.join(run.OUT, "igpu_speed.json"), "w"), indent=1)
print("DONE", json.dumps(out), flush=True)
