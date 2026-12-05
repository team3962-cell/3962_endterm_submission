# Planner: first attempt vs one retry vs DRY sampler (stitched 23 Nov 2026)

These are the GPU results of `planner_bench_v3_1_retry` (single retry) and `planner_bench_v3_2_dry` (the llama.cpp DRY sampler, two presets). Teammates ran both on a Colab L4 and the zips were handed over on 23 Nov. All four settings are joined row by row on (model, variant, case, repeat) and **re-scored with one scorer**: the retry package's `harness/score.py`, which is the repo's scorer after F9 plus stripping of `<think>` blocks (checked by diff; the think-stripping only affects LFM3). 150 cases × 3 repeats = 450 runs per model.

Why one scorer: the DRY package's own scorer adds extra lenient judge rules (yes/no conditions, condition branches), so its "correct" numbers are 0.5 to 1 point higher than the retry package's for the same answers. The table below is the comparable one.

| Model | Variant | Correct: first | + one retry | DRY 0.8 | DRY soft | Valid: first | + retry | DRY 0.8 | Token-cap hits: first | DRY 0.8 | DRY 0.8 fixed / broke |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| gemini-3.8-flash (reference) | v0_baseline | 98.2% | 98.2% | – | – | 99.3% | 99.3% | – | n/a | – | – |
| gemma-4-e4b | v0_baseline | 59.8% | **63.6%** | 52.0% | 59.8% | 71.1% | 77.6% | 62.0% | 0 | 0 | 1 / 36 |
| qwen3.5-9b | v0_baseline | 57.6% | **59.3%** | 48.9% | 57.6% | 75.1% | 78.2% | 64.2% | 2 | 3 | 6 / 45 |
| qwen3.5-4b | v0_baseline | 52.0% | **53.3%** | 43.8% | 52.0% | 81.3% | 85.1% | 72.9% | 3 | 1 | 3 / 40 |
| gemma-4-12b | v0_baseline | 47.8% | **50.7%** | 42.4% | 47.8% | 66.9% | 89.8% | 61.3% | 123 | 127 | 3 / 27 |
| gemma-4-12b | v1_small_model | 72.9% | **75.6%** | 59.6% | 72.7% | 84.0% | 89.1% | 72.9% | 3 | 8 | 4 / 64 |
| lfm3-1.7b-bf16 | v0_baseline | 25.1% | 27.8% | – | – | 30.4% | 34.7% | – | 295 | – | – |
| lfm2.5-2.6b-q8_0 | v0_baseline | 9.3% | 9.3% | 5.1% | 9.3% | 41.3% | 43.8% | 33.1% | 110 | 186 | 2 / 21 |

(Over all 3 repeats. The canonical first-attempt table in `planner_bench_v3_small_models_19nov/` counts repeat 0 only, so its numbers differ slightly. Flash's cap count is not meaningful because its token count includes thinking. LFM3 and Flash were not run with DRY.)

## What it shows
- **One retry helps every model a little:** +1.3 to +3.8 points correct, and much more on valid (Gemma 12B 66.9% to 89.8% valid, but only +2.9 points correct). A retry mostly turns an invalid plan into a valid-but-wrong one. It is the product's existing behaviour, so these "+ one retry" numbers are what the shipped planner actually achieves.
- **DRY 0.8 hurts every model:** 4.3 to 13.3 points lower, and on the 204 cases whose correct plan repeats a tool, worse still. DRY penalises repeated token sequences, and a valid plan repeats tool names, placeholders and YAML keys on purpose. It also does not stop runaway outputs: Gemma 12B still hits the token cap 127 times (123 without DRY), and LFM2.5 goes up from 110 to 186.
- **"DRY soft" ran but barely changed anything:** 2,661 of 2,700 outputs are word-for-word identical to the first attempt. With `dry_allowed_length 6` and sequence breakers on every YAML punctuation mark, almost no repeat is long enough to be penalised. It is not evidence either way.
- **Decision:** keep the single retry (already in the product); do not use DRY.

## Files
- `STITCHED.md`, `stitched_rows.csv`: one row per (model, variant, case, repeat) with first / retry / DRY 0.8 / DRY soft verdicts and cap hits.
- `stitch_retry_dry.py`: the script; run as `python -I stitch_retry_dry.py <retry package> <dry package> <out>`.
- `retry_report/`, `dry_report/`: the teammates' own reports (with their scorers), including the DRY failure audit (every failure checked, 0 judged scorer-wrong).
- The full packages with raw answers are the zips handed over on 23 Nov (`planner_bench_v3_1_retry.zip`, 19 MB; `planner_bench_v3_2_dry.zip`, 42 MB); raw traces are not in git.
