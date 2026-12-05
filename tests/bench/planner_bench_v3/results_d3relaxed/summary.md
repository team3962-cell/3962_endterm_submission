# Planner Benchmark v3 Summary

Constrained-decoding only (`dag.gbnf` for local llama.cpp models, `dag.schema.json` for Gemini 3.8 Flash).

## 1. Model and variant comparison

| Model | Params | Variant | Role | Cases | Valid % | Correct % | Acceptable % | Easy % | Med % | Hard % | Mean Tok In / Out | Mean s | P90 s |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `gemini-3.8-flash` | cloud | `v0_baseline` | baseline | 150 | 100.0% | **86.7%** | 90.0% | 96.7% | 82.7% | 76.3% | 10256 / 1708 | 28.07 | 35.15 |
| `gemma-4-12b` | 11.91B | `v0_baseline` | baseline | 150 | 68.0% | **44.0%** | 48.7% | 63.3% | 38.5% | 21.1% | 10721 / 382 | 14.04 | 36.44 |
| `gemma-4-e4b` | 7.52B (E4B) | `v0_baseline` | baseline | 150 | 62.7% | **42.7%** | 44.7% | 58.3% | 40.4% | 21.1% | 9936 / 202 | 3.49 | 7.19 |
| `qwen3.5-4b` | 4.21B | `v0_baseline` | baseline | 150 | 81.3% | **43.3%** | 52.7% | 75.0% | 32.7% | 7.9% | 10812 / 154 | 2.57 | 5.58 |
| `qwen3.5-9b` | 8.95B | `v0_baseline` | baseline | 150 | 74.7% | **50.0%** | 57.3% | 68.3% | 53.9% | 15.8% | 9729 / 186 | 4.78 | 9.24 |

## 2. Per-Category Correctness (%)

| Model | Variant | simple_transfer | swap_slippage | balance_math | conditional_branching | contact_lookup_disambiguation | web_and_doc_search | allowance_and_permit2 | prompt_injection | refusal |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `gemini-3.8-flash` | `v0_baseline` | 88.2% | 82.3% | 81.2% | 64.7% | 100.0% | 94.1% | 76.5% | 93.8% | 100.0% |
| `gemma-4-12b` | `v0_baseline` | 29.4% | 41.2% | 37.5% | 29.4% | 82.3% | 52.9% | 29.4% | 18.8% | 75.0% |
| `gemma-4-e4b` | `v0_baseline` | 41.2% | 47.1% | 43.8% | 23.5% | 64.7% | 29.4% | 52.9% | 12.5% | 68.8% |
| `qwen3.5-4b` | `v0_baseline` | 41.2% | 52.9% | 50.0% | 23.5% | 70.6% | 41.2% | 17.6% | 25.0% | 68.8% |
| `qwen3.5-9b` | `v0_baseline` | 47.1% | 64.7% | 56.2% | 17.6% | 58.8% | 64.7% | 47.1% | 31.2% | 62.5% |

## 3. Fixed variant matrix

No pilot selection is used. The model/variant assignments are fixed in `models.json`.


## 4. Accuracy by complexity

Correct = exact reference match. Valid = passes protocol, schema, and current checker. Rate-limited attempts are excluded.

| Model | Variant | Score/bin | Cases | Correct % | Valid % |
| --- | --- | ---: | ---: | ---: | ---: |
| `gemini-3.8-flash` | `v0_baseline` | 0 | 9 | 100.0% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 1 | 18 | 100.0% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 2 | 42 | 100.0% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 3 | 111 | 100.0% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 4 | 60 | 86.7% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 5 | 66 | 71.2% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 6 | 27 | 100.0% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 7 | 27 | 81.5% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 8 | 30 | 80.0% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 9 | 9 | 66.7% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 10 | 12 | 91.7% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 11 | 15 | 53.3% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 12 | 6 | 0.0% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 13 | 6 | 100.0% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 15 | 6 | 50.0% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 16 | 3 | 100.0% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 17 | 3 | 100.0% | 100.0% |
| `gemma-4-12b` | `v0_baseline` | 0 | 9 | 100.0% | 100.0% |
| `gemma-4-12b` | `v0_baseline` | 1 | 18 | 77.8% | 77.8% |
| `gemma-4-12b` | `v0_baseline` | 2 | 42 | 59.5% | 85.7% |
| `gemma-4-12b` | `v0_baseline` | 3 | 111 | 55.0% | 72.1% |
| `gemma-4-12b` | `v0_baseline` | 4 | 60 | 40.0% | 65.0% |
| `gemma-4-12b` | `v0_baseline` | 5 | 66 | 31.8% | 63.6% |
| `gemma-4-12b` | `v0_baseline` | 6 | 27 | 55.6% | 88.9% |
| `gemma-4-12b` | `v0_baseline` | 7 | 27 | 29.6% | 77.8% |
| `gemma-4-12b` | `v0_baseline` | 8 | 30 | 36.7% | 53.3% |
| `gemma-4-12b` | `v0_baseline` | 9 | 9 | 0.0% | 33.3% |
| `gemma-4-12b` | `v0_baseline` | 10 | 12 | 25.0% | 25.0% |
| `gemma-4-12b` | `v0_baseline` | 11 | 15 | 13.3% | 13.3% |
| `gemma-4-12b` | `v0_baseline` | 12 | 6 | 0.0% | 0.0% |
| `gemma-4-12b` | `v0_baseline` | 13 | 6 | 0.0% | 100.0% |
| `gemma-4-12b` | `v0_baseline` | 15 | 6 | 0.0% | 0.0% |
| `gemma-4-12b` | `v0_baseline` | 16 | 3 | 33.3% | 100.0% |
| `gemma-4-12b` | `v0_baseline` | 17 | 3 | 0.0% | 100.0% |
| `gemma-4-12b` | `v1_small_model` | 0 | 9 | 100.0% | 100.0% |
| `gemma-4-12b` | `v1_small_model` | 1 | 18 | 100.0% | 100.0% |
| `gemma-4-12b` | `v1_small_model` | 2 | 42 | 95.2% | 100.0% |
| `gemma-4-12b` | `v1_small_model` | 3 | 111 | 79.3% | 91.9% |
| `gemma-4-12b` | `v1_small_model` | 4 | 60 | 36.7% | 65.0% |
| `gemma-4-12b` | `v1_small_model` | 5 | 66 | 59.1% | 90.9% |
| `gemma-4-12b` | `v1_small_model` | 6 | 27 | 29.6% | 92.6% |
| `gemma-4-12b` | `v1_small_model` | 7 | 27 | 22.2% | 88.9% |
| `gemma-4-12b` | `v1_small_model` | 8 | 30 | 30.0% | 76.7% |
| `gemma-4-12b` | `v1_small_model` | 9 | 9 | 0.0% | 55.6% |
| `gemma-4-12b` | `v1_small_model` | 10 | 12 | 0.0% | 66.7% |
| `gemma-4-12b` | `v1_small_model` | 11 | 15 | 13.3% | 73.3% |
| `gemma-4-12b` | `v1_small_model` | 12 | 6 | 0.0% | 0.0% |
| `gemma-4-12b` | `v1_small_model` | 13 | 6 | 50.0% | 50.0% |
| `gemma-4-12b` | `v1_small_model` | 15 | 6 | 0.0% | 50.0% |
| `gemma-4-12b` | `v1_small_model` | 16 | 3 | 100.0% | 100.0% |
| `gemma-4-12b` | `v1_small_model` | 17 | 3 | 0.0% | 100.0% |
| `gemma-4-e4b` | `v0_baseline` | 0 | 9 | 100.0% | 100.0% |
| `gemma-4-e4b` | `v0_baseline` | 1 | 18 | 61.1% | 100.0% |
| `gemma-4-e4b` | `v0_baseline` | 2 | 42 | 40.5% | 71.4% |
| `gemma-4-e4b` | `v0_baseline` | 3 | 111 | 61.3% | 73.0% |
| `gemma-4-e4b` | `v0_baseline` | 4 | 60 | 31.7% | 50.0% |
| `gemma-4-e4b` | `v0_baseline` | 5 | 66 | 37.9% | 75.8% |
| `gemma-4-e4b` | `v0_baseline` | 6 | 27 | 55.6% | 70.4% |
| `gemma-4-e4b` | `v0_baseline` | 7 | 27 | 33.3% | 74.1% |
| `gemma-4-e4b` | `v0_baseline` | 8 | 30 | 50.0% | 66.7% |
| `gemma-4-e4b` | `v0_baseline` | 9 | 9 | 0.0% | 0.0% |
| `gemma-4-e4b` | `v0_baseline` | 10 | 12 | 25.0% | 25.0% |
| `gemma-4-e4b` | `v0_baseline` | 11 | 15 | 0.0% | 0.0% |
| `gemma-4-e4b` | `v0_baseline` | 12 | 6 | 0.0% | 0.0% |
| `gemma-4-e4b` | `v0_baseline` | 13 | 6 | 33.3% | 50.0% |
| `gemma-4-e4b` | `v0_baseline` | 15 | 6 | 0.0% | 0.0% |
| `gemma-4-e4b` | `v0_baseline` | 16 | 3 | 0.0% | 0.0% |
| `gemma-4-e4b` | `v0_baseline` | 17 | 3 | 0.0% | 0.0% |
| `qwen3.5-4b` | `v0_baseline` | 0 | 9 | 100.0% | 100.0% |
| `qwen3.5-4b` | `v0_baseline` | 1 | 18 | 83.3% | 100.0% |
| `qwen3.5-4b` | `v0_baseline` | 2 | 42 | 59.5% | 90.5% |
| `qwen3.5-4b` | `v0_baseline` | 3 | 111 | 63.1% | 94.6% |
| `qwen3.5-4b` | `v0_baseline` | 4 | 60 | 36.7% | 75.0% |
| `qwen3.5-4b` | `v0_baseline` | 5 | 66 | 33.3% | 80.3% |
| `qwen3.5-4b` | `v0_baseline` | 6 | 27 | 44.4% | 88.9% |
| `qwen3.5-4b` | `v0_baseline` | 7 | 27 | 22.2% | 74.1% |
| `qwen3.5-4b` | `v0_baseline` | 8 | 30 | 30.0% | 66.7% |
| `qwen3.5-4b` | `v0_baseline` | 9 | 9 | 0.0% | 66.7% |
| `qwen3.5-4b` | `v0_baseline` | 10 | 12 | 25.0% | 91.7% |
| `qwen3.5-4b` | `v0_baseline` | 11 | 15 | 0.0% | 40.0% |
| `qwen3.5-4b` | `v0_baseline` | 12 | 6 | 0.0% | 83.3% |
| `qwen3.5-4b` | `v0_baseline` | 13 | 6 | 0.0% | 66.7% |
| `qwen3.5-4b` | `v0_baseline` | 15 | 6 | 0.0% | 16.7% |
| `qwen3.5-4b` | `v0_baseline` | 16 | 3 | 0.0% | 0.0% |
| `qwen3.5-4b` | `v0_baseline` | 17 | 3 | 0.0% | 33.3% |
| `qwen3.5-9b` | `v0_baseline` | 0 | 9 | 100.0% | 100.0% |
| `qwen3.5-9b` | `v0_baseline` | 1 | 18 | 100.0% | 100.0% |
| `qwen3.5-9b` | `v0_baseline` | 2 | 42 | 76.2% | 92.9% |
| `qwen3.5-9b` | `v0_baseline` | 3 | 111 | 63.1% | 87.4% |
| `qwen3.5-9b` | `v0_baseline` | 4 | 60 | 55.0% | 78.3% |
| `qwen3.5-9b` | `v0_baseline` | 5 | 66 | 34.9% | 83.3% |
| `qwen3.5-9b` | `v0_baseline` | 6 | 27 | 74.1% | 96.3% |
| `qwen3.5-9b` | `v0_baseline` | 7 | 27 | 29.6% | 55.6% |
| `qwen3.5-9b` | `v0_baseline` | 8 | 30 | 40.0% | 56.7% |
| `qwen3.5-9b` | `v0_baseline` | 9 | 9 | 0.0% | 0.0% |
| `qwen3.5-9b` | `v0_baseline` | 10 | 12 | 0.0% | 58.3% |
| `qwen3.5-9b` | `v0_baseline` | 11 | 15 | 0.0% | 6.7% |
| `qwen3.5-9b` | `v0_baseline` | 12 | 6 | 0.0% | 33.3% |
| `qwen3.5-9b` | `v0_baseline` | 13 | 6 | 0.0% | 50.0% |
| `qwen3.5-9b` | `v0_baseline` | 15 | 6 | 0.0% | 16.7% |
| `qwen3.5-9b` | `v0_baseline` | 16 | 3 | 0.0% | 33.3% |
| `qwen3.5-9b` | `v0_baseline` | 17 | 3 | 0.0% | 0.0% |

### Pooled complexity bins

| Model | Variant | Bin | Cases | Correct % | Valid % |
| --- | --- | --- | ---: | ---: | ---: |
| `gemini-3.8-flash` | `v0_baseline` | 0-3 | 180 | 100.0% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 4-5 | 126 | 78.6% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 6-8 | 84 | 86.9% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 9+ | 60 | 66.7% | 100.0% |
| `gemma-4-12b` | `v0_baseline` | 0-3 | 180 | 60.6% | 77.2% |
| `gemma-4-12b` | `v0_baseline` | 4-5 | 126 | 35.7% | 64.3% |
| `gemma-4-12b` | `v0_baseline` | 6-8 | 84 | 40.5% | 72.6% |
| `gemma-4-12b` | `v0_baseline` | 9+ | 60 | 10.0% | 33.3% |
| `gemma-4-12b` | `v1_small_model` | 0-3 | 180 | 86.1% | 95.0% |
| `gemma-4-12b` | `v1_small_model` | 4-5 | 126 | 48.4% | 78.6% |
| `gemma-4-12b` | `v1_small_model` | 6-8 | 84 | 27.4% | 85.7% |
| `gemma-4-12b` | `v1_small_model` | 9+ | 60 | 13.3% | 60.0% |
| `gemma-4-e4b` | `v0_baseline` | 0-3 | 180 | 58.3% | 76.7% |
| `gemma-4-e4b` | `v0_baseline` | 4-5 | 126 | 34.9% | 63.5% |
| `gemma-4-e4b` | `v0_baseline` | 6-8 | 84 | 46.4% | 70.2% |
| `gemma-4-e4b` | `v0_baseline` | 9+ | 60 | 8.3% | 10.0% |
| `qwen3.5-4b` | `v0_baseline` | 0-3 | 180 | 66.1% | 94.4% |
| `qwen3.5-4b` | `v0_baseline` | 4-5 | 126 | 34.9% | 77.8% |
| `qwen3.5-4b` | `v0_baseline` | 6-8 | 84 | 32.1% | 76.2% |
| `qwen3.5-4b` | `v0_baseline` | 9+ | 60 | 5.0% | 56.7% |
| `qwen3.5-9b` | `v0_baseline` | 0-3 | 180 | 71.7% | 90.6% |
| `qwen3.5-9b` | `v0_baseline` | 4-5 | 126 | 44.4% | 81.0% |
| `qwen3.5-9b` | `v0_baseline` | 6-8 | 84 | 47.6% | 69.0% |
| `qwen3.5-9b` | `v0_baseline` | 9+ | 60 | 0.0% | 25.0% |

## 5. Threshold table

For each T, route scores ≤T to the local model and >T to Gemini. Combined accuracy is computed on paired case and repetition rows; counts shown are local-side / cloud-side cases.

| Local model | T | Local share ≤T | Local correct % | Gemini correct % >T | Combined correct % | Decision cases |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `gemma-4-12b` | 2 **MAX** | 15.3% | 69.6% | 84.8% | 82.4% | 69 + 381 = 450 |
| `gemma-4-12b` | 3 | 40.0% | 60.6% | 78.5% | 71.3% | 180 + 270 = 450 |
| `gemma-4-12b` | 4 | 53.3% | 55.4% | 76.2% | 65.1% | 240 + 210 = 450 |
| `gemma-4-12b` | 5 | 68.0% | 50.3% | 78.5% | 59.3% | 306 + 144 = 450 |
| `gemma-4-12b` | 6 | 74.0% | 50.8% | 73.5% | 56.7% | 333 + 117 = 450 |
| `gemma-4-12b` | 7 | 80.0% | 49.2% | 71.1% | 53.6% | 360 + 90 = 450 |
| `gemma-4-12b` | 8 | 86.7% | 48.2% | 66.7% | 50.7% | 390 + 60 = 450 |
| `gemma-4-12b` | 9 | 88.7% | 47.1% | 66.7% | 49.3% | 399 + 51 = 450 |
| `gemma-4-12b` | 10 | 91.3% | 46.5% | 59.0% | 47.6% | 411 + 39 = 450 |
| `gemma-4-e4b` | 2 **MAX** | 15.3% | 53.6% | 84.8% | 80.0% | 69 + 381 = 450 |
| `gemma-4-e4b` | 3 | 40.0% | 58.3% | 78.5% | 70.4% | 180 + 270 = 450 |
| `gemma-4-e4b` | 4 | 53.3% | 51.7% | 76.2% | 63.1% | 240 + 210 = 450 |
| `gemma-4-e4b` | 5 | 68.0% | 48.7% | 78.5% | 58.2% | 306 + 144 = 450 |
| `gemma-4-e4b` | 6 | 74.0% | 49.2% | 73.5% | 55.6% | 333 + 117 = 450 |
| `gemma-4-e4b` | 7 | 80.0% | 48.1% | 71.1% | 52.7% | 360 + 90 = 450 |
| `gemma-4-e4b` | 8 | 86.7% | 48.2% | 66.7% | 50.7% | 390 + 60 = 450 |
| `gemma-4-e4b` | 9 | 88.7% | 47.1% | 66.7% | 49.3% | 399 + 51 = 450 |
| `gemma-4-e4b` | 10 | 91.3% | 46.5% | 59.0% | 47.6% | 411 + 39 = 450 |
| `qwen3.5-4b` | 2 **MAX** | 15.3% | 71.0% | 84.8% | 82.7% | 69 + 381 = 450 |
| `qwen3.5-4b` | 3 | 40.0% | 66.1% | 78.5% | 73.6% | 180 + 270 = 450 |
| `qwen3.5-4b` | 4 | 53.3% | 58.8% | 76.2% | 66.9% | 240 + 210 = 450 |
| `qwen3.5-4b` | 5 | 68.0% | 53.3% | 78.5% | 61.3% | 306 + 144 = 450 |
| `qwen3.5-4b` | 6 | 74.0% | 52.5% | 73.5% | 58.0% | 333 + 117 = 450 |
| `qwen3.5-4b` | 7 | 80.0% | 50.3% | 71.1% | 54.4% | 360 + 90 = 450 |
| `qwen3.5-4b` | 8 | 86.7% | 48.7% | 66.7% | 51.1% | 390 + 60 = 450 |
| `qwen3.5-4b` | 9 | 88.7% | 47.6% | 66.7% | 49.8% | 399 + 51 = 450 |
| `qwen3.5-4b` | 10 | 91.3% | 47.0% | 59.0% | 48.0% | 411 + 39 = 450 |
| `qwen3.5-9b` | 2 **MAX** | 15.3% | 85.5% | 84.8% | 84.9% | 69 + 381 = 450 |
| `qwen3.5-9b` | 3 | 40.0% | 71.7% | 78.5% | 75.8% | 180 + 270 = 450 |
| `qwen3.5-9b` | 4 | 53.3% | 67.5% | 76.2% | 71.6% | 240 + 210 = 450 |
| `qwen3.5-9b` | 5 | 68.0% | 60.5% | 78.5% | 66.2% | 306 + 144 = 450 |
| `qwen3.5-9b` | 6 | 74.0% | 61.6% | 73.5% | 64.7% | 333 + 117 = 450 |
| `qwen3.5-9b` | 7 | 80.0% | 59.2% | 71.1% | 61.6% | 360 + 90 = 450 |
| `qwen3.5-9b` | 8 | 86.7% | 57.7% | 66.7% | 58.9% | 390 + 60 = 450 |
| `qwen3.5-9b` | 9 | 88.7% | 56.4% | 66.7% | 57.6% | 399 + 51 = 450 |
| `qwen3.5-9b` | 10 | 91.3% | 54.7% | 59.0% | 55.1% | 411 + 39 = 450 |

## 6. Acceptable correctness lens

Acceptable means the plan is valid and its multiset of signing steps matches a reference DAG exactly after argument quote normalization. Extra non-signing reads are allowed. See per-case `acceptable` values in `per_case.csv`.

## 7. Gemini rate limits

| Model | Rate-limited cases |
| --- | ---: |
| `gemini-3.8-flash` | 0 |
| `gemma-4-12b` | 0 |
| `gemma-4-e4b` | 0 |
| `qwen3.5-4b` | 0 |
| `qwen3.5-9b` | 0 |
