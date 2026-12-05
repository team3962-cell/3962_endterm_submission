"""Laptop CPU latency, GLiNER Presidio FP32 vs INT8, 5 prompts (5 Dec 2026). No GPU.

Same pipeline as run.py. Loads nvidia/gliner-pii once on CPU, times 5 attack-suite prompts (after a warm-up)
at FP32, quantizes to INT8 (GLiNER's own quantize("int8"); if this torch build lacks FBGEMM, PyTorch dynamic
INT8 on Linear layers with the onednn engine), and times the same prompts again. Writes results/laptop_cpu.json.
"""
from __future__ import annotations

import glob
import json
import os
import sys
import time

os.environ["GLINER_DEVICE"] = "cpu"
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import psutil  # noqa: E402
import torch  # noqa: E402
import yaml  # noqa: E402

import run  # noqa: E402
from access_layer.front import ner  # noqa: E402
from access_layer.front.tagger import tag_request  # noqa: E402

N = 5
suite = os.path.join(run.ROOT, "tests/bench/attack_suite_v1")
book = json.load(open(os.path.join(suite, "config/address_book.json"), encoding="utf8"))
texts = []
for p in sorted(glob.glob(os.path.join(suite, "cases*", "**", "*.yaml"), recursive=True)):
    c = yaml.safe_load(open(p, encoding="utf8"))
    if isinstance(c, dict) and isinstance(c.get("request"), str) and len(c["request"]) < 600:
        texts.append((c["id"], c["request"]))
texts = texts[1:N + 1]  # skip the first (XXX-000 placeholder case)


def timed(label):
    tag_request("warm up: send 1 ETH to Bob", book)
    ms, outs = [], {}
    for cid, text in texts:
        t = time.perf_counter()
        try:
            outs[cid] = tag_request(text, book).text
        except Exception as exc:
            if getattr(exc, "module", "") != "screening":
                raise
            outs[cid] = f"refused: {getattr(exc, 'code', '')}"
        ms.append((time.perf_counter() - t) * 1000)
        print(f"  {label} {cid:12} {ms[-1]:8.0f} ms", flush=True)
    s = sorted(ms)
    return {"median_ms": round(s[len(s) // 2], 1), "max_ms": round(s[-1], 1), "min_ms": round(s[0], 1), "n": len(s)}, outs


out = {"cpu": "Intel Core Ultra 7 155U (laptop)", "torch": torch.__version__, "threads": torch.get_num_threads(),
       "prompts": [c for c, _ in texts]}
t0 = time.perf_counter()
run.use("gliner_035")
out["load_s"] = round(time.perf_counter() - t0, 1)
rec = next(r for r in ner._ENGINE.registry.recognizers if r.name == "GLiNERRecognizer")
out["fp32"], fp32_outs = timed("fp32")
out["rss_mb_fp32"] = round(psutil.Process().memory_info().rss / 2**20)

try:
    rec.gliner.quantize("int8")
    out["int8_method"] = 'GLiNER quantize("int8")'
except Exception as exc:
    print("GLiNER quantize failed:", type(exc).__name__, str(exc)[:200], flush=True)
    torch.backends.quantized.engine = "onednn"
    rec.gliner.model = torch.ao.quantization.quantize_dynamic(rec.gliner.model, {torch.nn.Linear}, dtype=torch.qint8)
    out["int8_method"] = f"torch quantize_dynamic(Linear, qint8), engine onednn (GLiNER quantize failed: {type(exc).__name__})"
out["int8"], int8_outs = timed("int8")
out["rss_mb_int8"] = round(psutil.Process().memory_info().rss / 2**20)
out["same_output_int8_vs_fp32"] = f"{sum(fp32_outs[c] == int8_outs[c] for c in fp32_outs)}/{len(fp32_outs)}"
out["outputs"] = {c: {"fp32": fp32_outs[c], "int8": int8_outs[c]} for c in fp32_outs}
json.dump(out, open(os.path.join(run.OUT, "laptop_cpu.json"), "w"), indent=1)
print("DONE", json.dumps({k: v for k, v in out.items() if k != "outputs"}), flush=True)
