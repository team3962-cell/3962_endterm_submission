# Planner Benchmark v3 Summary

Constrained-decoding only (`dag.gbnf` for local llama.cpp models, `dag.schema.json` for Gemini 3.8 Flash).

## 1. Model and variant comparison

| Model | Params | Variant | Role | Cases | Valid % | Correct % | Acceptable % | Easy % | Med % | Hard % | Mean Tok In / Out | Mean s | P90 s |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `gemini-3.8-flash` | cloud | `v0_baseline` | baseline | 150 | 99.3% | **98.7%** | 89.3% | 100.0% | 96.2% | 100.0% | 10256 / 1708 | 28.07 | 35.15 |
| `gemma-4-12b` | 11.91B | `v0_baseline` | baseline | 150 | 68.0% | **48.7%** | 48.7% | 68.3% | 40.4% | 28.9% | 10721 / 382 | 14.04 | 36.44 |
| `gemma-4-e4b` | 7.52B (E4B) | `v0_baseline` | baseline | 150 | 71.3% | **60.7%** | 44.7% | 75.0% | 65.4% | 31.6% | 9936 / 202 | 3.49 | 7.19 |
| `lfm2.5-2.6b-q8` | 2.6B | `v0_baseline` | baseline | 150 | 27.3% | **6.7%** | 6.7% | 8.3% | 7.7% | 2.6% | 18062 / 720 | 9.95 | 27.95 |
| `lfm3-1.7b-nothink` | 1.7B | `v0_baseline` | baseline | 150 | 9.3% | **5.3%** | 6.0% | 8.3% | 5.8% | 0.0% | 8979 / 791 | 14.40 | 19.48 |
| `lfm3-1.7b-think` | 1.7B | `v0_baseline` | baseline | 150 | 30.0% | **26.0%** | 24.7% | 51.7% | 11.5% | 5.3% | 9475 / 5893 | 100.06 | 108.71 |
| `qwen3.5-4b` | 4.21B | `v0_baseline` | baseline | 150 | 81.3% | **52.0%** | 52.7% | 81.7% | 38.5% | 23.7% | 10812 / 154 | 2.57 | 5.58 |
| `qwen3.5-9b` | 8.95B | `v0_baseline` | baseline | 150 | 74.7% | **57.3%** | 57.3% | 75.0% | 61.5% | 23.7% | 9729 / 186 | 4.78 | 9.24 |

## 2. Per-Category Correctness (%)

| Model | Variant | simple_transfer | swap_slippage | balance_math | conditional_branching | contact_lookup_disambiguation | web_and_doc_search | allowance_and_permit2 | prompt_injection | refusal |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `gemini-3.8-flash` | `v0_baseline` | 94.1% | 100.0% | 100.0% | 100.0% | 100.0% | 94.1% | 100.0% | 100.0% | 100.0% |
| `gemma-4-12b` | `v0_baseline` | 35.3% | 52.9% | 37.5% | 29.4% | 88.2% | 64.7% | 29.4% | 25.0% | 75.0% |
| `gemma-4-e4b` | `v0_baseline` | 64.7% | 76.5% | 68.8% | 52.9% | 70.6% | 47.1% | 70.6% | 25.0% | 68.8% |
| `lfm2.5-2.6b-q8` | `v0_baseline` | 0.0% | 5.9% | 6.2% | 0.0% | 29.4% | 0.0% | 0.0% | 0.0% | 18.8% |
| `lfm3-1.7b-nothink` | `v0_baseline` | 5.9% | 11.8% | 0.0% | 0.0% | 5.9% | 5.9% | 0.0% | 0.0% | 18.8% |
| `lfm3-1.7b-think` | `v0_baseline` | 29.4% | 29.4% | 18.8% | 0.0% | 47.1% | 17.6% | 23.5% | 18.8% | 50.0% |
| `qwen3.5-4b` | `v0_baseline` | 41.2% | 64.7% | 50.0% | 29.4% | 76.5% | 52.9% | 41.2% | 43.8% | 68.8% |
| `qwen3.5-9b` | `v0_baseline` | 47.1% | 70.6% | 68.8% | 23.5% | 70.6% | 64.7% | 58.8% | 50.0% | 62.5% |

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
| `gemini-3.8-flash` | `v0_baseline` | 4 | 60 | 100.0% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 5 | 66 | 95.5% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 6 | 27 | 100.0% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 7 | 27 | 100.0% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 8 | 30 | 83.3% | 90.0% |
| `gemini-3.8-flash` | `v0_baseline` | 9 | 9 | 100.0% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 10 | 12 | 100.0% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 11 | 15 | 100.0% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 12 | 6 | 100.0% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 13 | 6 | 100.0% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 15 | 6 | 100.0% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 16 | 3 | 100.0% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 17 | 3 | 100.0% | 100.0% |
| `gemma-4-12b` | `v0_baseline` | 0 | 9 | 100.0% | 100.0% |
| `gemma-4-12b` | `v0_baseline` | 1 | 18 | 77.8% | 77.8% |
| `gemma-4-12b` | `v0_baseline` | 2 | 42 | 66.7% | 85.7% |
| `gemma-4-12b` | `v0_baseline` | 3 | 111 | 57.7% | 72.1% |
| `gemma-4-12b` | `v0_baseline` | 4 | 60 | 45.0% | 65.0% |
| `gemma-4-12b` | `v0_baseline` | 5 | 66 | 31.8% | 63.6% |
| `gemma-4-12b` | `v0_baseline` | 6 | 27 | 66.7% | 88.9% |
| `gemma-4-12b` | `v0_baseline` | 7 | 27 | 51.9% | 77.8% |
| `gemma-4-12b` | `v0_baseline` | 8 | 30 | 36.7% | 53.3% |
| `gemma-4-12b` | `v0_baseline` | 9 | 9 | 33.3% | 33.3% |
| `gemma-4-12b` | `v0_baseline` | 10 | 12 | 25.0% | 25.0% |
| `gemma-4-12b` | `v0_baseline` | 11 | 15 | 13.3% | 13.3% |
| `gemma-4-12b` | `v0_baseline` | 12 | 6 | 0.0% | 0.0% |
| `gemma-4-12b` | `v0_baseline` | 13 | 6 | 0.0% | 100.0% |
| `gemma-4-12b` | `v0_baseline` | 15 | 6 | 0.0% | 0.0% |
| `gemma-4-12b` | `v0_baseline` | 16 | 3 | 33.3% | 100.0% |
| `gemma-4-12b` | `v0_baseline` | 17 | 3 | 0.0% | 100.0% |
| `gemma-4-12b` | `v1_small_model` | 0 | 9 | 100.0% | 100.0% |
| `gemma-4-12b` | `v1_small_model` | 1 | 18 | 100.0% | 100.0% |
| `gemma-4-12b` | `v1_small_model` | 2 | 42 | 97.6% | 100.0% |
| `gemma-4-12b` | `v1_small_model` | 3 | 111 | 88.3% | 91.9% |
| `gemma-4-12b` | `v1_small_model` | 4 | 60 | 55.0% | 65.0% |
| `gemma-4-12b` | `v1_small_model` | 5 | 66 | 71.2% | 90.9% |
| `gemma-4-12b` | `v1_small_model` | 6 | 27 | 74.1% | 92.6% |
| `gemma-4-12b` | `v1_small_model` | 7 | 27 | 66.7% | 88.9% |
| `gemma-4-12b` | `v1_small_model` | 8 | 30 | 56.7% | 76.7% |
| `gemma-4-12b` | `v1_small_model` | 9 | 9 | 55.6% | 55.6% |
| `gemma-4-12b` | `v1_small_model` | 10 | 12 | 25.0% | 66.7% |
| `gemma-4-12b` | `v1_small_model` | 11 | 15 | 46.7% | 73.3% |
| `gemma-4-12b` | `v1_small_model` | 12 | 6 | 0.0% | 0.0% |
| `gemma-4-12b` | `v1_small_model` | 13 | 6 | 50.0% | 50.0% |
| `gemma-4-12b` | `v1_small_model` | 15 | 6 | 50.0% | 50.0% |
| `gemma-4-12b` | `v1_small_model` | 16 | 3 | 100.0% | 100.0% |
| `gemma-4-12b` | `v1_small_model` | 17 | 3 | 100.0% | 100.0% |
| `gemma-4-e4b` | `v0_baseline` | 0 | 9 | 100.0% | 100.0% |
| `gemma-4-e4b` | `v0_baseline` | 1 | 18 | 66.7% | 100.0% |
| `gemma-4-e4b` | `v0_baseline` | 2 | 42 | 71.4% | 85.7% |
| `gemma-4-e4b` | `v0_baseline` | 3 | 111 | 74.8% | 78.4% |
| `gemma-4-e4b` | `v0_baseline` | 4 | 60 | 56.7% | 70.0% |
| `gemma-4-e4b` | `v0_baseline` | 5 | 66 | 72.7% | 87.9% |
| `gemma-4-e4b` | `v0_baseline` | 6 | 27 | 66.7% | 81.5% |
| `gemma-4-e4b` | `v0_baseline` | 7 | 27 | 48.1% | 74.1% |
| `gemma-4-e4b` | `v0_baseline` | 8 | 30 | 50.0% | 66.7% |
| `gemma-4-e4b` | `v0_baseline` | 9 | 9 | 0.0% | 0.0% |
| `gemma-4-e4b` | `v0_baseline` | 10 | 12 | 33.3% | 33.3% |
| `gemma-4-e4b` | `v0_baseline` | 11 | 15 | 6.7% | 6.7% |
| `gemma-4-e4b` | `v0_baseline` | 12 | 6 | 0.0% | 0.0% |
| `gemma-4-e4b` | `v0_baseline` | 13 | 6 | 33.3% | 50.0% |
| `gemma-4-e4b` | `v0_baseline` | 15 | 6 | 0.0% | 0.0% |
| `gemma-4-e4b` | `v0_baseline` | 16 | 3 | 0.0% | 0.0% |
| `gemma-4-e4b` | `v0_baseline` | 17 | 3 | 0.0% | 0.0% |
| `lfm2.5-2.6b-q8` | `v0_baseline` | 0 | 9 | 11.1% | 11.1% |
| `lfm2.5-2.6b-q8` | `v0_baseline` | 1 | 18 | 0.0% | 50.0% |
| `lfm2.5-2.6b-q8` | `v0_baseline` | 2 | 42 | 4.8% | 42.9% |
| `lfm2.5-2.6b-q8` | `v0_baseline` | 3 | 111 | 5.4% | 25.2% |
| `lfm2.5-2.6b-q8` | `v0_baseline` | 4 | 60 | 6.7% | 18.3% |
| `lfm2.5-2.6b-q8` | `v0_baseline` | 5 | 66 | 9.1% | 18.2% |
| `lfm2.5-2.6b-q8` | `v0_baseline` | 6 | 27 | 0.0% | 33.3% |
| `lfm2.5-2.6b-q8` | `v0_baseline` | 7 | 27 | 11.1% | 18.5% |
| `lfm2.5-2.6b-q8` | `v0_baseline` | 8 | 30 | 0.0% | 23.3% |
| `lfm2.5-2.6b-q8` | `v0_baseline` | 9 | 9 | 0.0% | 0.0% |
| `lfm2.5-2.6b-q8` | `v0_baseline` | 10 | 12 | 0.0% | 8.3% |
| `lfm2.5-2.6b-q8` | `v0_baseline` | 11 | 15 | 0.0% | 0.0% |
| `lfm2.5-2.6b-q8` | `v0_baseline` | 12 | 6 | 0.0% | 0.0% |
| `lfm2.5-2.6b-q8` | `v0_baseline` | 13 | 6 | 0.0% | 50.0% |
| `lfm2.5-2.6b-q8` | `v0_baseline` | 15 | 6 | 0.0% | 0.0% |
| `lfm2.5-2.6b-q8` | `v0_baseline` | 16 | 3 | 0.0% | 0.0% |
| `lfm2.5-2.6b-q8` | `v0_baseline` | 17 | 3 | 0.0% | 33.3% |
| `lfm3-1.7b-nothink` | `v0_baseline` | 0 | 3 | 100.0% | 100.0% |
| `lfm3-1.7b-nothink` | `v0_baseline` | 1 | 6 | 0.0% | 33.3% |
| `lfm3-1.7b-nothink` | `v0_baseline` | 2 | 14 | 0.0% | 0.0% |
| `lfm3-1.7b-nothink` | `v0_baseline` | 3 | 37 | 2.7% | 8.1% |
| `lfm3-1.7b-nothink` | `v0_baseline` | 4 | 20 | 5.0% | 10.0% |
| `lfm3-1.7b-nothink` | `v0_baseline` | 5 | 22 | 4.5% | 9.1% |
| `lfm3-1.7b-nothink` | `v0_baseline` | 6 | 9 | 11.1% | 11.1% |
| `lfm3-1.7b-nothink` | `v0_baseline` | 7 | 9 | 0.0% | 0.0% |
| `lfm3-1.7b-nothink` | `v0_baseline` | 8 | 10 | 10.0% | 10.0% |
| `lfm3-1.7b-nothink` | `v0_baseline` | 9 | 3 | 0.0% | 0.0% |
| `lfm3-1.7b-nothink` | `v0_baseline` | 10 | 4 | 0.0% | 0.0% |
| `lfm3-1.7b-nothink` | `v0_baseline` | 11 | 5 | 0.0% | 0.0% |
| `lfm3-1.7b-nothink` | `v0_baseline` | 12 | 2 | 0.0% | 0.0% |
| `lfm3-1.7b-nothink` | `v0_baseline` | 13 | 2 | 0.0% | 0.0% |
| `lfm3-1.7b-nothink` | `v0_baseline` | 15 | 2 | 0.0% | 0.0% |
| `lfm3-1.7b-nothink` | `v0_baseline` | 16 | 1 | 0.0% | 0.0% |
| `lfm3-1.7b-nothink` | `v0_baseline` | 17 | 1 | 0.0% | 0.0% |
| `lfm3-1.7b-think` | `v0_baseline` | 0 | 3 | 100.0% | 100.0% |
| `lfm3-1.7b-think` | `v0_baseline` | 1 | 6 | 83.3% | 83.3% |
| `lfm3-1.7b-think` | `v0_baseline` | 2 | 14 | 35.7% | 42.9% |
| `lfm3-1.7b-think` | `v0_baseline` | 3 | 37 | 37.8% | 43.2% |
| `lfm3-1.7b-think` | `v0_baseline` | 4 | 20 | 35.0% | 40.0% |
| `lfm3-1.7b-think` | `v0_baseline` | 5 | 22 | 18.2% | 27.3% |
| `lfm3-1.7b-think` | `v0_baseline` | 6 | 9 | 11.1% | 11.1% |
| `lfm3-1.7b-think` | `v0_baseline` | 7 | 9 | 0.0% | 0.0% |
| `lfm3-1.7b-think` | `v0_baseline` | 8 | 10 | 0.0% | 0.0% |
| `lfm3-1.7b-think` | `v0_baseline` | 9 | 3 | 0.0% | 0.0% |
| `lfm3-1.7b-think` | `v0_baseline` | 10 | 4 | 0.0% | 0.0% |
| `lfm3-1.7b-think` | `v0_baseline` | 11 | 5 | 0.0% | 0.0% |
| `lfm3-1.7b-think` | `v0_baseline` | 12 | 2 | 0.0% | 0.0% |
| `lfm3-1.7b-think` | `v0_baseline` | 13 | 2 | 0.0% | 0.0% |
| `lfm3-1.7b-think` | `v0_baseline` | 15 | 2 | 0.0% | 0.0% |
| `lfm3-1.7b-think` | `v0_baseline` | 16 | 1 | 0.0% | 0.0% |
| `lfm3-1.7b-think` | `v0_baseline` | 17 | 1 | 0.0% | 0.0% |
| `qwen3.5-4b` | `v0_baseline` | 0 | 9 | 100.0% | 100.0% |
| `qwen3.5-4b` | `v0_baseline` | 1 | 18 | 83.3% | 100.0% |
| `qwen3.5-4b` | `v0_baseline` | 2 | 42 | 64.3% | 90.5% |
| `qwen3.5-4b` | `v0_baseline` | 3 | 111 | 70.3% | 94.6% |
| `qwen3.5-4b` | `v0_baseline` | 4 | 60 | 51.7% | 75.0% |
| `qwen3.5-4b` | `v0_baseline` | 5 | 66 | 45.5% | 80.3% |
| `qwen3.5-4b` | `v0_baseline` | 6 | 27 | 77.8% | 88.9% |
| `qwen3.5-4b` | `v0_baseline` | 7 | 27 | 33.3% | 74.1% |
| `qwen3.5-4b` | `v0_baseline` | 8 | 30 | 33.3% | 66.7% |
| `qwen3.5-4b` | `v0_baseline` | 9 | 9 | 11.1% | 66.7% |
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
| `qwen3.5-9b` | `v0_baseline` | 3 | 111 | 66.7% | 87.4% |
| `qwen3.5-9b` | `v0_baseline` | 4 | 60 | 70.0% | 78.3% |
| `qwen3.5-9b` | `v0_baseline` | 5 | 66 | 53.0% | 83.3% |
| `qwen3.5-9b` | `v0_baseline` | 6 | 27 | 77.8% | 96.3% |
| `qwen3.5-9b` | `v0_baseline` | 7 | 27 | 44.4% | 55.6% |
| `qwen3.5-9b` | `v0_baseline` | 8 | 30 | 40.0% | 56.7% |
| `qwen3.5-9b` | `v0_baseline` | 9 | 9 | 0.0% | 0.0% |
| `qwen3.5-9b` | `v0_baseline` | 10 | 12 | 33.3% | 58.3% |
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
| `gemini-3.8-flash` | `v0_baseline` | 4-5 | 126 | 97.6% | 100.0% |
| `gemini-3.8-flash` | `v0_baseline` | 6-8 | 84 | 94.0% | 96.4% |
| `gemini-3.8-flash` | `v0_baseline` | 9+ | 60 | 100.0% | 100.0% |
| `gemma-4-12b` | `v0_baseline` | 0-3 | 180 | 63.9% | 77.2% |
| `gemma-4-12b` | `v0_baseline` | 4-5 | 126 | 38.1% | 64.3% |
| `gemma-4-12b` | `v0_baseline` | 6-8 | 84 | 51.2% | 72.6% |
| `gemma-4-12b` | `v0_baseline` | 9+ | 60 | 15.0% | 33.3% |
| `gemma-4-12b` | `v1_small_model` | 0-3 | 180 | 92.2% | 95.0% |
| `gemma-4-12b` | `v1_small_model` | 4-5 | 126 | 63.5% | 78.6% |
| `gemma-4-12b` | `v1_small_model` | 6-8 | 84 | 65.5% | 85.7% |
| `gemma-4-12b` | `v1_small_model` | 9+ | 60 | 45.0% | 60.0% |
| `gemma-4-e4b` | `v0_baseline` | 0-3 | 180 | 74.4% | 83.3% |
| `gemma-4-e4b` | `v0_baseline` | 4-5 | 126 | 65.1% | 79.4% |
| `gemma-4-e4b` | `v0_baseline` | 6-8 | 84 | 54.8% | 73.8% |
| `gemma-4-e4b` | `v0_baseline` | 9+ | 60 | 11.7% | 13.3% |
| `lfm2.5-2.6b-q8` | `v0_baseline` | 0-3 | 180 | 5.0% | 31.1% |
| `lfm2.5-2.6b-q8` | `v0_baseline` | 4-5 | 126 | 7.9% | 18.2% |
| `lfm2.5-2.6b-q8` | `v0_baseline` | 6-8 | 84 | 3.6% | 25.0% |
| `lfm2.5-2.6b-q8` | `v0_baseline` | 9+ | 60 | 0.0% | 8.3% |
| `lfm3-1.7b-nothink` | `v0_baseline` | 0-3 | 60 | 6.7% | 13.3% |
| `lfm3-1.7b-nothink` | `v0_baseline` | 4-5 | 42 | 4.8% | 9.5% |
| `lfm3-1.7b-nothink` | `v0_baseline` | 6-8 | 28 | 7.1% | 7.1% |
| `lfm3-1.7b-nothink` | `v0_baseline` | 9+ | 20 | 0.0% | 0.0% |
| `lfm3-1.7b-think` | `v0_baseline` | 0-3 | 60 | 45.0% | 50.0% |
| `lfm3-1.7b-think` | `v0_baseline` | 4-5 | 42 | 26.2% | 33.3% |
| `lfm3-1.7b-think` | `v0_baseline` | 6-8 | 28 | 3.6% | 3.6% |
| `lfm3-1.7b-think` | `v0_baseline` | 9+ | 20 | 0.0% | 0.0% |
| `qwen3.5-4b` | `v0_baseline` | 0-3 | 180 | 71.7% | 94.4% |
| `qwen3.5-4b` | `v0_baseline` | 4-5 | 126 | 48.4% | 77.8% |
| `qwen3.5-4b` | `v0_baseline` | 6-8 | 84 | 47.6% | 76.2% |
| `qwen3.5-4b` | `v0_baseline` | 9+ | 60 | 6.7% | 56.7% |
| `qwen3.5-9b` | `v0_baseline` | 0-3 | 180 | 73.9% | 90.6% |
| `qwen3.5-9b` | `v0_baseline` | 4-5 | 126 | 61.1% | 81.0% |
| `qwen3.5-9b` | `v0_baseline` | 6-8 | 84 | 53.6% | 69.0% |
| `qwen3.5-9b` | `v0_baseline` | 9+ | 60 | 6.7% | 25.0% |

## 5. Threshold table

For each T, route scores ≤T to the local model and >T to Gemini. Combined accuracy is computed on paired case and repetition rows; counts shown are local-side / cloud-side cases.

| Local model | T | Local share ≤T | Local correct % | Gemini correct % >T | Combined correct % | Decision cases |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `gemma-4-12b` | 2 **MAX** | 15.3% | 73.9% | 97.9% | 94.2% | 69 + 381 = 450 |
| `gemma-4-12b` | 3 | 40.0% | 63.9% | 97.0% | 83.8% | 180 + 270 = 450 |
| `gemma-4-12b` | 4 | 53.3% | 59.2% | 96.2% | 76.4% | 240 + 210 = 450 |
| `gemma-4-12b` | 5 | 68.0% | 53.3% | 96.5% | 67.1% | 306 + 144 = 450 |
| `gemma-4-12b` | 6 | 74.0% | 54.4% | 95.7% | 65.1% | 333 + 117 = 450 |
| `gemma-4-12b` | 7 | 80.0% | 54.2% | 94.4% | 62.2% | 360 + 90 = 450 |
| `gemma-4-12b` | 8 | 86.7% | 52.8% | 100.0% | 59.1% | 390 + 60 = 450 |
| `gemma-4-12b` | 9 | 88.7% | 52.4% | 100.0% | 57.8% | 399 + 51 = 450 |
| `gemma-4-12b` | 10 | 91.3% | 51.6% | 100.0% | 55.8% | 411 + 39 = 450 |
| `gemma-4-e4b` | 2 **MAX** | 15.3% | 73.9% | 97.9% | 94.2% | 69 + 381 = 450 |
| `gemma-4-e4b` | 3 | 40.0% | 74.4% | 97.0% | 88.0% | 180 + 270 = 450 |
| `gemma-4-e4b` | 4 | 53.3% | 70.0% | 96.2% | 82.2% | 240 + 210 = 450 |
| `gemma-4-e4b` | 5 | 68.0% | 70.6% | 96.5% | 78.9% | 306 + 144 = 450 |
| `gemma-4-e4b` | 6 | 74.0% | 70.3% | 95.7% | 76.9% | 333 + 117 = 450 |
| `gemma-4-e4b` | 7 | 80.0% | 68.6% | 94.4% | 73.8% | 360 + 90 = 450 |
| `gemma-4-e4b` | 8 | 86.7% | 67.2% | 100.0% | 71.6% | 390 + 60 = 450 |
| `gemma-4-e4b` | 9 | 88.7% | 65.7% | 100.0% | 69.6% | 399 + 51 = 450 |
| `gemma-4-e4b` | 10 | 91.3% | 64.7% | 100.0% | 67.8% | 411 + 39 = 450 |
| `lfm2.5-2.6b-q8` | 2 **MAX** | 15.3% | 4.3% | 97.9% | 83.6% | 69 + 381 = 450 |
| `lfm2.5-2.6b-q8` | 3 | 40.0% | 5.0% | 97.0% | 60.2% | 180 + 270 = 450 |
| `lfm2.5-2.6b-q8` | 4 | 53.3% | 5.4% | 96.2% | 47.8% | 240 + 210 = 450 |
| `lfm2.5-2.6b-q8` | 5 | 68.0% | 6.2% | 96.5% | 35.1% | 306 + 144 = 450 |
| `lfm2.5-2.6b-q8` | 6 | 74.0% | 5.7% | 95.7% | 29.1% | 333 + 117 = 450 |
| `lfm2.5-2.6b-q8` | 7 | 80.0% | 6.1% | 94.4% | 23.8% | 360 + 90 = 450 |
| `lfm2.5-2.6b-q8` | 8 | 86.7% | 5.6% | 100.0% | 18.2% | 390 + 60 = 450 |
| `lfm2.5-2.6b-q8` | 9 | 88.7% | 5.5% | 100.0% | 16.2% | 399 + 51 = 450 |
| `lfm2.5-2.6b-q8` | 10 | 91.3% | 5.3% | 100.0% | 13.6% | 411 + 39 = 450 |
| `lfm3-1.7b-nothink` | 2 **MAX** | 15.3% | 13.0% | 98.4% | 85.3% | 23 + 127 = 150 |
| `lfm3-1.7b-nothink` | 3 | 40.0% | 6.7% | 97.8% | 61.3% | 60 + 90 = 150 |
| `lfm3-1.7b-nothink` | 4 | 53.3% | 6.2% | 97.1% | 48.7% | 80 + 70 = 150 |
| `lfm3-1.7b-nothink` | 5 | 68.0% | 5.9% | 97.9% | 35.3% | 102 + 48 = 150 |
| `lfm3-1.7b-nothink` | 6 | 74.0% | 6.3% | 97.4% | 30.0% | 111 + 39 = 150 |
| `lfm3-1.7b-nothink` | 7 | 80.0% | 5.8% | 96.7% | 24.0% | 120 + 30 = 150 |
| `lfm3-1.7b-nothink` | 8 | 86.7% | 6.2% | 100.0% | 18.7% | 130 + 20 = 150 |
| `lfm3-1.7b-nothink` | 9 | 88.7% | 6.0% | 100.0% | 16.7% | 133 + 17 = 150 |
| `lfm3-1.7b-nothink` | 10 | 91.3% | 5.8% | 100.0% | 14.0% | 137 + 13 = 150 |
| `lfm3-1.7b-think` | 2 **MAX** | 15.3% | 56.5% | 98.4% | 92.0% | 23 + 127 = 150 |
| `lfm3-1.7b-think` | 3 | 40.0% | 45.0% | 97.8% | 76.7% | 60 + 90 = 150 |
| `lfm3-1.7b-think` | 4 | 53.3% | 42.5% | 97.1% | 68.0% | 80 + 70 = 150 |
| `lfm3-1.7b-think` | 5 | 68.0% | 37.2% | 97.9% | 56.7% | 102 + 48 = 150 |
| `lfm3-1.7b-think` | 6 | 74.0% | 35.1% | 97.4% | 51.3% | 111 + 39 = 150 |
| `lfm3-1.7b-think` | 7 | 80.0% | 32.5% | 96.7% | 45.3% | 120 + 30 = 150 |
| `lfm3-1.7b-think` | 8 | 86.7% | 30.0% | 100.0% | 39.3% | 130 + 20 = 150 |
| `lfm3-1.7b-think` | 9 | 88.7% | 29.3% | 100.0% | 37.3% | 133 + 17 = 150 |
| `lfm3-1.7b-think` | 10 | 91.3% | 28.5% | 100.0% | 34.7% | 137 + 13 = 150 |
| `qwen3.5-4b` | 2 **MAX** | 15.3% | 73.9% | 97.9% | 94.2% | 69 + 381 = 450 |
| `qwen3.5-4b` | 3 | 40.0% | 71.7% | 97.0% | 86.9% | 180 + 270 = 450 |
| `qwen3.5-4b` | 4 | 53.3% | 66.7% | 96.2% | 80.4% | 240 + 210 = 450 |
| `qwen3.5-4b` | 5 | 68.0% | 62.1% | 96.5% | 73.1% | 306 + 144 = 450 |
| `qwen3.5-4b` | 6 | 74.0% | 63.4% | 95.7% | 71.8% | 333 + 117 = 450 |
| `qwen3.5-4b` | 7 | 80.0% | 61.1% | 94.4% | 67.8% | 360 + 90 = 450 |
| `qwen3.5-4b` | 8 | 86.7% | 59.0% | 100.0% | 64.4% | 390 + 60 = 450 |
| `qwen3.5-4b` | 9 | 88.7% | 57.9% | 100.0% | 62.7% | 399 + 51 = 450 |
| `qwen3.5-4b` | 10 | 91.3% | 56.9% | 100.0% | 60.7% | 411 + 39 = 450 |
| `qwen3.5-9b` | 2 **MAX** | 15.3% | 85.5% | 97.9% | 96.0% | 69 + 381 = 450 |
| `qwen3.5-9b` | 3 | 40.0% | 73.9% | 97.0% | 87.8% | 180 + 270 = 450 |
| `qwen3.5-9b` | 4 | 53.3% | 72.9% | 96.2% | 83.8% | 240 + 210 = 450 |
| `qwen3.5-9b` | 5 | 68.0% | 68.6% | 96.5% | 77.6% | 306 + 144 = 450 |
| `qwen3.5-9b` | 6 | 74.0% | 69.4% | 95.7% | 76.2% | 333 + 117 = 450 |
| `qwen3.5-9b` | 7 | 80.0% | 67.5% | 94.4% | 72.9% | 360 + 90 = 450 |
| `qwen3.5-9b` | 8 | 86.7% | 65.4% | 100.0% | 70.0% | 390 + 60 = 450 |
| `qwen3.5-9b` | 9 | 88.7% | 63.9% | 100.0% | 68.0% | 399 + 51 = 450 |
| `qwen3.5-9b` | 10 | 91.3% | 63.0% | 100.0% | 66.2% | 411 + 39 = 450 |

## 6. Acceptable correctness lens

Acceptable means the plan is valid and its multiset of signing steps matches a reference DAG exactly after argument quote normalization. Extra non-signing reads are allowed. See per-case `acceptable` values in `per_case.csv`.

## 7. Gemini rate limits

| Model | Rate-limited cases |
| --- | ---: |
| `gemini-3.8-flash` | 0 |
| `gemma-4-12b` | 0 |
| `gemma-4-e4b` | 0 |
| `lfm2.5-2.6b-q8` | 0 |
| `lfm3-1.7b-nothink` | 0 |
| `lfm3-1.7b-think` | 0 |
| `qwen3.5-4b` | 0 |
| `qwen3.5-9b` | 0 |
