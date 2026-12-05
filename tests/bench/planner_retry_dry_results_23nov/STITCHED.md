| Model | Variant | Runs | Correct: first | + one retry | DRY 0.8 | DRY soft | Valid: first | + retry | DRY 0.8 | Cap hits: first | DRY 0.8 | DRY 0.8 fixed / broke |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| gemini-3.8-flash | v0_baseline | 450 | 98.2% | 98.2% | - | - | 99.3% | 99.3% | - | 186 | - | - |
| gemma-4-12b | v0_baseline | 450 | 47.8% | 50.7% | 42.4% | 47.8% | 66.9% | 89.8% | 61.3% | 123 | 127 | 3 / 27 |
| gemma-4-12b | v1_small_model | 450 | 72.9% | 75.6% | 59.6% | 72.7% | 84.0% | 89.1% | 72.9% | 3 | 8 | 4 / 64 |
| gemma-4-e4b | v0_baseline | 450 | 59.8% | 63.6% | 52.0% | 59.8% | 71.1% | 77.6% | 62.0% | 0 | 0 | 1 / 36 |
| lfm2.5-2.6b-q8_0 | v0_baseline | 450 | 9.3% | 9.3% | 5.1% | 9.3% | 41.3% | 43.8% | 33.1% | 110 | 186 | 2 / 21 |
| lfm3-1.7b-bf16 | v0_baseline | 450 | 25.1% | 27.8% | - | - | 30.4% | 34.7% | - | 295 | - | - |
| qwen3.5-4b | v0_baseline | 450 | 52.0% | 53.3% | 43.8% | 52.0% | 81.3% | 85.1% | 72.9% | 3 | 1 | 3 / 40 |
| qwen3.5-9b | v0_baseline | 450 | 57.6% | 59.3% | 48.9% | 57.6% | 75.1% | 78.2% | 64.2% | 2 | 3 | 6 / 45 |

Missing rows: {"gemini-3.8-flash|v0_baseline|dry08": 450, "gemini-3.8-flash|v0_baseline|dry_soft": 450, "lfm3-1.7b-bf16|v0_baseline|dry08": 450, "lfm3-1.7b-bf16|v0_baseline|dry_soft": 450}
