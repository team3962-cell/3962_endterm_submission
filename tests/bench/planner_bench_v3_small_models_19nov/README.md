# Planner bench v3: small on-device models (19 Nov 2026)

Two Liquid AI models were added to planner bench v3. The question was whether a phone-sized model (under 3B parameters) can write our plans. The answer is **no, not at a usable level**. The best small run gets 26.0% correct and takes about 100 seconds a request. Qwen 3.5 4B at Q4_K_M, a 2.7 GB file, gets 52.0% in 2.6 seconds. So these rows are the *on-device floor* for the report. Nothing in the product changes.

## Results (all 8 models, re-scored together)

The table below comes from `harness/report.py --rescore` of `planner_bench_v3_1_retry`, run on 3,450 raw records with the scorer as it is after F9 (commit ff7390d, which accepts `get_bal` feeding a send or swap amount directly). The scorer counts behaviour-equivalent plans as correct. Like every planner v3 summary table, it counts **only the first repeat (rep 0) of each case**, 150 answers per model, so every row is measured the same way even though some models were run three times. All rows were scored by the same code at the same time, so they compare with each other. This is the canonical planner table for the report (re-scored 23 Nov).

| Model | Size / precision | Valid | Correct | Easy | Med | Hard | Tok in / out | Mean s | P90 s |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| gemini-3.8-flash | cloud | 99.3% | **98.7%** | 100 | 96.2 | 100 | 10256 / 1708 | 28.07 | 35.15 |
| gemma-4-e4b | 7.5B, Q4_K_M | 71.3% | **60.7%** | 75.0 | 65.4 | 31.6 | 9936 / 202 | 3.49 | 7.19 |
| qwen3.5-9b | 9B, Q4_K_M | 74.7% | **57.3%** | 75.0 | 61.5 | 23.7 | 9729 / 186 | 4.78 | 9.24 |
| qwen3.5-4b | 4.2B, Q4_K_M | 81.3% | **52.0%** | 81.7 | 38.5 | 23.7 | 10812 / 154 | 2.57 | 5.58 |
| gemma-4-12b | 12B, Q4_K_M | 68.0% | **48.7%** | 68.3 | 40.4 | 28.9 | 10721 / 382 | 14.04 | 36.44 |
| **lfm3-1.7b-think** | 1.7B, BF16 | 30.0% | **26.0%** | 51.7 | 11.5 | 5.3 | 9475 / 5893 | 100.06 | 108.71 |
| **lfm2.5-2.6b-q8** | 2.6B, Q8_0 | 27.3% | **6.7%** | 8.3 | 7.7 | 2.6 | 18062 / 720 | 9.95 | 27.95 |
| **lfm3-1.7b-nothink** | 1.7B, BF16 | 9.3% | **5.3%** | 8.3 | 5.8 | 0.0 | 8979 / 791 | 14.40 | 19.48 |

Before F9 (the first version of this table, 19 Nov) E4B was 58.0%, Gemma 12B 47.3%, Qwen 9B 56.7% and LFM3 thinking 24.7%: 20 answers that fed `get_bal` straight into a send or swap were refused by the old rule D3 and now pass.

**Over all three repeats** (where a model has them), the same scorer gives Flash 442/450 = 98.2%; `REPORT_retry.md` in `planner_bench_v3_1_retry/results_d3relaxed/` has those numbers for the five older models.

All files are in this folder:
- the full report: `summary.md`;
- per-category results: `summary.csv`;
- every case: `per_case.csv`;
- the failure list: `failures.md`;
- the raw answers of the three new runs: `raw/`.

The raw answers of the five older models are in the v3 and v3.1 packages.

**Why other tables show other numbers.** The raw answers are the same everywhere; the scorer and the slice differ:
- `planner_bench_v3/results_d3relaxed/summary.md` (Flash 86.7%) uses the old **exact graph match** scorer on rep 0: 18 of Flash's correct plans are rejected only because harmless steps are ordered differently from the reference.
- The 16 Nov behaviour-judge figure (Flash 98.9%) counts **all three repeats** (445/450), before the 17 Nov `name_in_search_query` check.
- The "Gemma 12B 72.9%" figure is the `v1_small_model` prompt variant, not the baseline prompt used here.

Use this table in the report and do not mix it with the others.

## What went wrong for the small models

- **LFM3 1.7B, thinking on.** 95 of 150 answers hit the 6,000-token output limit while still thinking, so they never wrote a plan. Of the 55 that finished, 39 were correct (71%). The model can plan simple cases; it reasons too long to fit. Raising the limit would make the 100 s latency worse.
- **LFM3 1.7B, thinking off.** 99 of 150 answers hit the 1,024-token limit, mostly while still writing the plan's `thought` field. One request errored.
- **LFM2.5 2.6B Q8.** About 40% of answers hit the 1,024-token limit in `thought`. The rest failed on parse errors and wrong refusals.
- **Speed.** Median generation speed was 69.5 tokens/s for LFM2.5 on an L4, faster than E4B or Qwen 4B (58.4 tokens/s). Small models are fast per token, but here they write far more tokens and get far fewer plans right.

## How the runs were made (to reproduce)

**Common setup**
- **GPU:** Colab NVIDIA L4. `nvidia_smi.txt` is in `run_meta/`.
- **llama.cpp:** b12360, which reports "1.0.0-dev build 1, commit 2d8a325". Built with `-DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=89 -DLLAMA_CURL=OFF -DLLAMA_BUILD_UI=OFF -DLLAMA_USE_PREBUILT_UI=OFF`. The server ran on port 8000, because Colab owns 8080.
- **Harness:** `planner_bench_v3_1_retry`, local path (the same as v3).
  - Grammar: GBNF `dag.gbnf`.
  - Sampling: temperature 0.2, top_p 0.95, seeds 1000+rep, at most 6 turns.

**LFM2.5-2.6B Q8_0**
- **Model file:** `LiquidAI/LFM2.5-2.6B-GGUF`, `LFM2.5-2.6B-Q8_0.gguf`, 2,874,779,648 bytes, sha256 `1e22128dfa128bdfb684da167e74e072d0a056baa7d06d9f280291e2839b0fc9`.
- **Settings:** max_tokens 1024, 150 cases × 3 repeats.
- **Server flags:** `-ngl 99 --parallel 1 -c 65536 --cache-reuse 256 --chat-template chatml --reasoning off --reasoning-budget 0`.
- **Why ChatML:** the model's own template always opens a `<think>` block. Combined with a grammar, that crashed llama.cpp ("Unexpected empty grammar stack"). So this run used ChatML with reasoning off; the model did not get to think.
- **Q4_K_M:** skipped at the user's request. Its sha256 was checked (`02a8b7e1…f52ed`).

**LFM3-1.7B BF16**
- **Model file:** `LiquidAI/LFM3-1.7B-GGUF`, `LFM3-1.7B-BF16.gguf`, 3,466,626,336 bytes, sha256 `39158a79f56edb85e0c4252ce6447b8d7883ef82ffedd02f0cda7c84da5e9f68`.
- **Settings:** 150 cases × 1 repeat for each mode. The table counts only rep 0 for every model, so this does not affect the comparison.
- **Server flags:** `-ngl 99 --parallel 1 -c 65536 --cache-reuse 256 --reasoning-format none`, with the model's own template.
- **Thinking off:** `chat_template_kwargs {"enable_thinking": false}`, max_tokens 1024, normal `dag.gbnf`.
- **Thinking on:** `chat_template_kwargs {"enable_thinking": true}`, max_tokens 6000. It used `harness_changes/dag_think.gbnf`: free thinking text, then `</think>`, then the normal plan grammar.
  - The changed harness (`harness_changes/run_bench_think.py`; 18-line diff in `run_bench_think.diff`) cuts everything up to `</think>` into a separate `think_text` field.
  - The judge scores only the plan after `</think>`. The thinking is never scored.

`harness_changes/` also has the merged `models.json` and the VM run scripts. `run_meta/` has the run logs, version and hash files for each model.
