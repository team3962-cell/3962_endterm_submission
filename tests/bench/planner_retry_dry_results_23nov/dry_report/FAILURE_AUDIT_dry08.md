# Failure audit (preset dry08)

Every row the scorer marked wrong was checked: valid-but-wrong plans and parse errors below the token limit by hand (all of them); rejections by the product's checker by sample; token-limit runs are real by definition. 'Corrected correct %' adds the rows judged scorer_wrong to the scorer's correct count.

| Model | Variant | Side | Rows | Scored correct | Failures | Real | Scorer wrong | Unsure | Not judged | Correct % (scorer) | Correct % (corrected) |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| gemma-4-12b | v0_baseline | dry | 450 | 191 | 259 | 250 | 0 | 1 | 8 | 42.4% | 42.4% |
| gemma-4-12b | v0_baseline | first | 450 | 215 | 235 | 233 | 0 | 2 | 0 | 47.8% | 47.8% |
| gemma-4-12b | v1_small_model | dry | 450 | 278 | 172 | 124 | 0 | 0 | 48 | 61.8% | 61.8% |
| gemma-4-12b | v1_small_model | first | 450 | 329 | 121 | 95 | 0 | 0 | 26 | 73.1% | 73.1% |
| gemma-4-e4b | v0_baseline | dry | 450 | 237 | 213 | 129 | 0 | 0 | 84 | 52.7% | 52.7% |
| gemma-4-e4b | v0_baseline | first | 450 | 272 | 178 | 120 | 0 | 0 | 58 | 60.4% | 60.4% |
| lfm2.5-2.6b-q8_0 | v0_baseline | dry | 450 | 23 | 427 | 355 | 0 | 0 | 72 | 5.1% | 5.1% |
| lfm2.5-2.6b-q8_0 | v0_baseline | first | 450 | 42 | 408 | 313 | 0 | 0 | 95 | 9.3% | 9.3% |
| qwen3.5-4b | v0_baseline | dry | 450 | 203 | 247 | 208 | 0 | 0 | 39 | 45.1% | 45.1% |
| qwen3.5-4b | v0_baseline | first | 450 | 235 | 215 | 197 | 0 | 0 | 18 | 52.2% | 52.2% |
| qwen3.5-9b | v0_baseline | dry | 450 | 235 | 215 | 158 | 0 | 0 | 57 | 52.2% | 52.2% |
| qwen3.5-9b | v0_baseline | first | 450 | 260 | 190 | 153 | 0 | 0 | 37 | 57.8% | 57.8% |

## Rows judged scorer_wrong

- none
