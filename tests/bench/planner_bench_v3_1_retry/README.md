# Planner Benchmark v3.1 — Single-Retry Evaluation

This self-contained package evaluates the product planner's **one-retry recovery** (`access_layer.front.planner._call_with_retry`) on invalid local-model outputs from `planner_bench_v3`.

In `planner_bench_v3`, each model was scored on its first answer only. In the product, when a reply fails validation, the planner appends the invalid reply as an assistant message and sends a user message:

```text
Your previous output was invalid: <error>. Output EXACTLY ONE valid YAML document matching the protocol.
```

and asks the model once more with the same constrained decoding, sampling, and seed.

## Setup (Colab / Local GPU)

1. Use Python 3.13 (tested; 3.11+ minimum) with `requests` and `PyYAML` installed.
2. Record the GPU before running:
   ```bash
   nvidia-smi
   ```
3. Run **one local model at a time** using `llama.cpp` `b12360` (`llama-server`) with the exact `server_flags` from `models.json`, preserving `--parallel 1 -c 65536` (`--parallel 1` avoids `b12360` multi-turn prompt corruption):
   - `gemma-4-e4b` (`unsloth/gemma-4-E4B-it-GGUF`, `gemma-4-E4B-it-Q4_K_M.gguf`)
   - `qwen3.5-4b` (`unsloth/Qwen3.5-4B-GGUF`, `Qwen3.5-4B-Q4_K_M.gguf`)
   - `qwen3.5-9b` (`unsloth/Qwen3.5-9B-GGUF`, `Qwen3.5-9B-Q4_K_M.gguf`)
   - `gemma-4-12b` (`unsloth/gemma-4-12b-it-GGUF`, `gemma-4-12b-it-Q4_K_M.gguf`)

   Verify each GGUF file against its `sha256` in `models.json`. Do not re-run `gemini-3.8-flash` (its `v0_baseline` results are included in `first_attempts/raw/gemini-3.8-flash/` solely for the routing threshold table).

## 1. Dry Run First (No Server Required)

Inspect the exact rebuilt conversation and retry prompt before sending any requests:

```bash
python harness/run_retry.py --model gemma-4-e4b --dry-run 2
python harness/run_retry.py --model qwen3.5-4b --dry-run 2
python harness/run_retry.py --model qwen3.5-9b --dry-run 2
python harness/run_retry.py --model gemma-4-12b --dry-run 2
```

Verify that the system prompt, prior turns, failed assistant reply, and `Your previous output was invalid: ...` user message match the product.

## 2. Run Retries Per Model

Start `llama-server` for one model on port `8080` (or pass `--endpoint URL`), then run:

```bash
python harness/run_retry.py --model gemma-4-e4b --variant v0_baseline
python harness/run_retry.py --model qwen3.5-4b --variant v0_baseline
python harness/run_retry.py --model qwen3.5-9b --variant v0_baseline
python harness/run_retry.py --model gemma-4-12b --variant v0_baseline
python harness/run_retry.py --model gemma-4-12b --variant v1_small_model
```

Runs are resumable: existing `status == "ok"` files in `results/raw_retry/<model>/<variant>/` are skipped.

## 3. Generate Report

```bash
python harness/report_retry.py
```

Outputs `results/REPORT_retry.md` and `results/summary_retry.csv` (accuracy first-attempt vs with-retry, by complexity score and bins `0-3`, `4-5`, `6-8`, `9+`, rescued/retried/fixed counts, and the routing threshold table for `T = 2..10`).

## Estimated Retry Calls & Time (at v3 Timings)

Counts below are computed directly from `first_attempts/raw/` scored against the current `vendor/access_layer` checker (450 runs per configuration = 150 cases x 3 reps):

| Model | Variant | Retry Calls | Avg Turn Time (v3) | Est. Time |
| --- | --- | ---: | ---: | ---: |
| `gemma-4-e4b` | `v0_baseline` | 137 | 2.91 s | ~6.6 min |
| `qwen3.5-4b` | `v0_baseline` | 74 | 1.85 s | ~2.3 min |
| `qwen3.5-9b` | `v0_baseline` | 112 | 4.03 s | ~7.5 min |
| `gemma-4-12b` | `v0_baseline` | 145 | 10.98 s | ~26.5 min |
| `gemma-4-12b` | `v1_small_model` | 63 | 5.62 s | ~5.9 min |
| **Total** | **5 configurations** | **531** | — | **~48.8 min** |

*(Actual time may be slightly higher if a retried reply issues a `lookup` and continues to a follow-up turn.)*
