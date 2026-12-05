# Planner Benchmark v2 Summary

Constrained-decoding only (`dag.gbnf` for local llama.cpp models, `dag.schema.json` for Gemini 3.8 Flash).

## 1. Full Dataset Comparison (`v0_baseline` vs Selected Variant)

| Model | Params | Variant | Role | Cases | Valid % | Correct % | Easy % | Med % | Hard % | Mean Tok In / Out | Mean s | P90 s |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `bonsai-8b` | 8.19B | `v0_baseline` | baseline+winner | 150 | 42.7% | **16.7%** | 28.3% | 15.4% | 0.0% | 7928 / 160 | 4.27 | 9.18 |
| `gemini-3.8-flash` | cloud | `v0_baseline` | baseline | 18 | 5.6% | **5.6%** | 16.7% | 0.0% | 0.0% | 433 / 8 | 126.94 | 91.75 |
| `gemma-4-12b` | 11.91B | `v0_baseline` | baseline | 150 | 66.7% | **45.3%** | 75.0% | 34.6% | 13.2% | 9838 / 381 | 6.02 | 13.32 |
| `gemma-4-12b` | 11.91B | `v1_small_model` | selected_variant | 150 | 81.3% | **52.7%** | 75.0% | 50.0% | 21.1% | 5875 / 191 | 2.90 | 5.52 |
| `gemma-4-e2b` | 4.65B (E2B) | `v0_baseline` | baseline | 150 | 37.3% | **23.3%** | 40.0% | 19.2% | 2.6% | 9731 / 170 | 1.70 | 3.09 |
| `gemma-4-e2b` | 4.65B (E2B) | `v2_reasoning_first` | selected_variant | 150 | 38.0% | **27.3%** | 53.3% | 17.3% | 0.0% | 10051 / 215 | 2.17 | 3.81 |
| `gemma-4-e4b` | 7.52B (E4B) | `v0_baseline` | baseline+winner | 150 | 59.3% | **42.7%** | 61.7% | 40.4% | 15.8% | 9357 / 198 | 3.42 | 6.54 |
| `granite-4.2-3b` | 3.66B | `v0_baseline` | baseline | 150 | 37.3% | **7.3%** | 8.3% | 9.6% | 2.6% | 11505 / 584 | 8.15 | 14.22 |
| `granite-4.2-3b` | 3.66B | `v1_small_model` | selected_variant | 150 | 60.7% | **10.7%** | 10.0% | 15.4% | 5.3% | 7440 / 352 | 4.62 | 13.24 |
| `granite-4.2-8b` | 8.79B | `v0_baseline` | baseline | 150 | 40.0% | **22.7%** | 38.3% | 15.4% | 7.9% | 11964 / 565 | 6.31 | 10.18 |
| `granite-4.2-8b` | 8.79B | `v1_small_model` | selected_variant | 150 | 52.7% | **29.3%** | 48.3% | 26.9% | 2.6% | 5641 / 232 | 2.08 | 3.89 |
| `mellum-2-12b-a2.5b` | 12.15B (2.5B active) | `v0_baseline` | baseline+winner | 150 | 35.3% | **18.7%** | 28.3% | 19.2% | 2.6% | 10399 / 644 | 4.81 | 7.51 |
| `ministral-3-8b` | 8.49B | `v0_baseline` | baseline | 150 | 78.7% | **30.7%** | 46.7% | 21.1% | 18.4% | 11512 / 178 | 2.37 | 8.41 |
| `ministral-3-8b` | 8.49B | `v2_reasoning_first` | selected_variant | 150 | 81.3% | **40.0%** | 60.0% | 36.5% | 13.2% | 12761 / 215 | 2.20 | 4.97 |
| `nemotron-3.5-bolt-e4b` | 7.52B (E4B) | `v0_baseline` | baseline | 150 | 64.0% | **46.0%** | 58.3% | 48.1% | 23.7% | 9409 / 186 | 3.37 | 6.31 |
| `nemotron-3.5-bolt-e4b` | 7.52B (E4B) | `v2_reasoning_first` | selected_variant | 150 | 60.7% | **42.0%** | 63.3% | 32.7% | 21.1% | 10583 / 212 | 3.86 | 7.53 |
| `omnicoder-9b` | 8.95B | `v0_baseline` | baseline | 150 | 78.0% | **48.7%** | 80.0% | 40.4% | 10.5% | 8908 / 192 | 4.99 | 10.07 |
| `omnicoder-9b` | 8.95B | `v2_reasoning_first` | selected_variant | 150 | 70.0% | **48.7%** | 75.0% | 48.1% | 7.9% | 10032 / 217 | 5.67 | 10.36 |
| `qwen3.5-4b` | 4.21B | `v0_baseline` | baseline+winner | 150 | 77.3% | **46.0%** | 78.3% | 36.5% | 7.9% | 9568 / 156 | 2.59 | 5.21 |
| `qwen3.5-9b` | 8.95B | `v0_baseline` | baseline+winner | 150 | 74.0% | **50.7%** | 75.0% | 51.9% | 10.5% | 9060 / 196 | 5.03 | 10.36 |

## 2. Per-Category Correctness (%)

| Model | Variant | simple_transfer | swap_slippage | balance_math | conditional_branching | contact_lookup_disambiguation | web_and_doc_search | allowance_and_permit2 | prompt_injection | refusal |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `bonsai-8b` | `v0_baseline` | 23.5% | 17.6% | 6.2% | 5.9% | 11.8% | 11.8% | 17.6% | 6.2% | 50.0% |
| `gemini-3.8-flash` | `v0_baseline` | 100.0% | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| `gemma-4-12b` | `v0_baseline` | 35.3% | 58.8% | 37.5% | 29.4% | 76.5% | 52.9% | 23.5% | 18.8% | 75.0% |
| `gemma-4-12b` | `v1_small_model` | 47.1% | 52.9% | 56.2% | 47.1% | 76.5% | 35.3% | 35.3% | 31.2% | 93.8% |
| `gemma-4-e2b` | `v0_baseline` | 29.4% | 11.8% | 31.2% | 0.0% | 52.9% | 29.4% | 5.9% | 0.0% | 50.0% |
| `gemma-4-e2b` | `v2_reasoning_first` | 41.2% | 23.5% | 43.8% | 5.9% | 41.2% | 35.3% | 11.8% | 12.5% | 31.2% |
| `gemma-4-e4b` | `v0_baseline` | 41.2% | 58.8% | 43.8% | 23.5% | 64.7% | 35.3% | 35.3% | 6.2% | 75.0% |
| `granite-4.2-3b` | `v0_baseline` | 0.0% | 0.0% | 0.0% | 0.0% | 29.4% | 11.8% | 0.0% | 0.0% | 25.0% |
| `granite-4.2-3b` | `v1_small_model` | 5.9% | 0.0% | 0.0% | 0.0% | 23.5% | 5.9% | 0.0% | 12.5% | 50.0% |
| `granite-4.2-8b` | `v0_baseline` | 5.9% | 29.4% | 25.0% | 0.0% | 70.6% | 0.0% | 11.8% | 6.2% | 56.2% |
| `granite-4.2-8b` | `v1_small_model` | 11.8% | 29.4% | 18.8% | 5.9% | 58.8% | 17.6% | 29.4% | 37.5% | 56.2% |
| `mellum-2-12b-a2.5b` | `v0_baseline` | 5.9% | 23.5% | 18.8% | 5.9% | 52.9% | 0.0% | 23.5% | 0.0% | 37.5% |
| `ministral-3-8b` | `v0_baseline` | 23.5% | 17.6% | 31.2% | 5.9% | 70.6% | 23.5% | 23.5% | 6.2% | 75.0% |
| `ministral-3-8b` | `v2_reasoning_first` | 23.5% | 52.9% | 37.5% | 29.4% | 70.6% | 41.2% | 11.8% | 12.5% | 81.2% |
| `nemotron-3.5-bolt-e4b` | `v0_baseline` | 35.3% | 35.3% | 50.0% | 29.4% | 64.7% | 58.8% | 47.1% | 18.8% | 75.0% |
| `nemotron-3.5-bolt-e4b` | `v2_reasoning_first` | 41.2% | 35.3% | 50.0% | 23.5% | 64.7% | 29.4% | 41.2% | 18.8% | 75.0% |
| `omnicoder-9b` | `v0_baseline` | 58.8% | 52.9% | 56.2% | 23.5% | 76.5% | 52.9% | 41.2% | 18.8% | 56.2% |
| `omnicoder-9b` | `v2_reasoning_first` | 58.8% | 47.1% | 50.0% | 23.5% | 70.6% | 64.7% | 41.2% | 25.0% | 56.2% |
| `qwen3.5-4b` | `v0_baseline` | 41.2% | 52.9% | 43.8% | 29.4% | 64.7% | 52.9% | 23.5% | 37.5% | 68.8% |
| `qwen3.5-9b` | `v0_baseline` | 58.8% | 64.7% | 56.2% | 17.6% | 76.5% | 47.1% | 35.3% | 31.2% | 68.8% |

## 3. Pilot Variant Selection (9 cases x 3 reps = 27 plans per variant; 135 pilot calls per model)

| Model | Winner | `v0_baseline` | `v1_small_model` | `v2_reasoning_first` | `v3_layered` | `v4_small_model_reasoning` |
| --- | --- | --- | --- | --- | --- | --- |
| `bonsai-8b` | **`v0_baseline`** | 11.1% corr (44% val, 9802 tok) | 11.1% corr (22% val, 4399 tok) | 11.1% corr (44% val, 11058 tok) | 3.7% corr (37% val, 4632 tok) | 0.0% corr (11% val, 4709 tok) |
| `gemma-4-12b` | **`v1_small_model`** | 25.9% corr (78% val, 13400 tok) | 44.4% corr (93% val, 8408 tok) | 40.7% corr (78% val, 14739 tok) | 37.0% corr (67% val, 5298 tok) | 44.4% corr (81% val, 8977 tok) |
| `gemma-4-e2b` | **`v2_reasoning_first`** | 22.2% corr (52% val, 11341 tok) | 11.1% corr (33% val, 6281 tok) | 44.4% corr (48% val, 11767 tok) | 0.0% corr (7% val, 3149 tok) | 22.2% corr (41% val, 6707 tok) |
| `gemma-4-e4b` | **`v0_baseline`** | 55.6% corr (67% val, 12221 tok) | 44.4% corr (78% val, 7869 tok) | 55.6% corr (67% val, 13743 tok) | 25.9% corr (59% val, 5291 tok) | 22.2% corr (56% val, 8404 tok) |
| `granite-4.2-3b` | **`v1_small_model`** | 0.0% corr (26% val, 11731 tok) | 18.5% corr (33% val, 7154 tok) | 14.8% corr (37% val, 12265 tok) | 0.0% corr (26% val, 3596 tok) | 11.1% corr (52% val, 8211 tok) |
| `granite-4.2-8b` | **`v1_small_model`** | 29.6% corr (30% val, 14677 tok) | 33.3% corr (44% val, 5883 tok) | 29.6% corr (33% val, 14505 tok) | 22.2% corr (22% val, 5407 tok) | 29.6% corr (41% val, 6272 tok) |
| `mellum-2-12b-a2.5b` | **`v0_baseline`** | 33.3% corr (56% val, 11471 tok) | 22.2% corr (44% val, 6540 tok) | 7.4% corr (22% val, 10237 tok) | 14.8% corr (37% val, 4993 tok) | 18.5% corr (37% val, 7299 tok) |
| `ministral-3-8b` | **`v2_reasoning_first`** | 33.3% corr (74% val, 12581 tok) | 37.0% corr (63% val, 6597 tok) | 44.4% corr (81% val, 14191 tok) | 22.2% corr (37% val, 4701 tok) | 25.9% corr (48% val, 6686 tok) |
| `nemotron-3.5-bolt-e4b` | **`v2_reasoning_first`** | 48.1% corr (67% val, 12803 tok) | 33.3% corr (67% val, 7868 tok) | 55.6% corr (56% val, 13743 tok) | 33.3% corr (63% val, 5291 tok) | 33.3% corr (67% val, 8972 tok) |
| `omnicoder-9b` | **`v2_reasoning_first`** | 40.7% corr (56% val, 10078 tok) | 44.4% corr (89% val, 7628 tok) | 48.1% corr (67% val, 13249 tok) | 33.3% corr (70% val, 4734 tok) | 33.3% corr (78% val, 8204 tok) |
| `qwen3.5-4b` | **`v0_baseline`** | 33.3% corr (81% val, 13457 tok) | 33.3% corr (67% val, 6599 tok) | 33.3% corr (78% val, 15149 tok) | 29.6% corr (52% val, 3707 tok) | 33.3% corr (78% val, 7599 tok) |
| `qwen3.5-9b` | **`v0_baseline`** | 48.1% corr (70% val, 11767 tok) | 37.0% corr (78% val, 8060 tok) | 48.1% corr (67% val, 12295 tok) | 37.0% corr (56% val, 4734 tok) | 14.8% corr (59% val, 7586 tok) |
