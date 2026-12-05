# DRY sampler vs first attempt (preset dry08)

Same cases, reps, seeds, grammar and prompts; only the DRY sampler differs. Both sides rescored with the same scorer. 'Token cap' = a turn reached max_tokens (runaway output). 'Repeats a tool' = cases whose expected plan or required lookups use the same tool twice, where DRY can do harm.

## All rows run

| Model | Variant | Rows | Valid first | Valid DRY | Correct first | Correct DRY | Cap hits first | Cap hits DRY | Correct first+retry | Fixed by DRY | Broken by DRY |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| gemma-4-12b | v0_baseline | 450 | 66.9% | 61.3% | 47.8% | 42.4% | 123 | 127 | 50.7% | 3 | 27 |
| gemma-4-12b | v1_small_model | 450 | 84.0% | 72.9% | 73.1% | 61.8% | 3 | 8 | 75.8% | 4 | 55 |
| gemma-4-e4b | v0_baseline | 450 | 71.1% | 62.2% | 60.4% | 52.7% | 0 | 0 | 64.2% | 2 | 37 |
| lfm2.5-2.6b-q8_0 | v0_baseline | 450 | 41.3% | 33.1% | 9.3% | 5.1% | 110 | 186 | 9.3% | 2 | 21 |
| qwen3.5-4b | v0_baseline | 450 | 81.3% | 72.9% | 52.2% | 45.1% | 3 | 1 | 53.6% | 4 | 36 |
| qwen3.5-9b | v0_baseline | 450 | 75.1% | 64.9% | 57.8% | 52.2% | 2 | 3 | 59.6% | 8 | 33 |

## Cases that repeat a tool (harm check)

| Model | Variant | Rows | Valid first | Valid DRY | Correct first | Correct DRY | Cap hits first | Cap hits DRY | Correct first+retry | Fixed by DRY | Broken by DRY |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| gemma-4-12b | v0_baseline | 204 | 53.9% | 42.2% | 34.8% | 26.5% | 82 | 83 | 37.3% | 3 | 20 |
| gemma-4-12b | v1_small_model | 204 | 79.4% | 55.4% | 61.8% | 43.1% | 3 | 8 | 64.7% | 4 | 42 |
| gemma-4-e4b | v0_baseline | 204 | 61.8% | 47.5% | 51.5% | 42.2% | 0 | 0 | 55.4% | 2 | 21 |
| lfm2.5-2.6b-q8_0 | v0_baseline | 204 | 30.9% | 23.0% | 3.4% | 1.5% | 67 | 101 | 3.4% | 0 | 4 |
| qwen3.5-4b | v0_baseline | 204 | 70.6% | 55.4% | 34.3% | 23.5% | 3 | 1 | 36.3% | 3 | 25 |
| qwen3.5-9b | v0_baseline | 204 | 63.2% | 45.6% | 41.7% | 36.3% | 2 | 1 | 45.6% | 8 | 19 |

## Rows where the first attempt hit the token cap (loop check)

| Model | Variant | Rows | Valid first | Valid DRY | Correct first | Correct DRY | Cap hits first | Cap hits DRY | Correct first+retry | Fixed by DRY | Broken by DRY |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| gemma-4-12b | v0_baseline | 123 | 0.0% | 6.5% | 0.0% | 0.0% | 123 | 115 | 0.0% | 0 | 0 |
| gemma-4-12b | v1_small_model | 3 | 0.0% | 0.0% | 0.0% | 0.0% | 3 | 3 | 0.0% | 0 | 0 |
| lfm2.5-2.6b-q8_0 | v0_baseline | 110 | 19.1% | 22.7% | 0.0% | 0.0% | 110 | 103 | 0.0% | 0 | 0 |
| qwen3.5-4b | v0_baseline | 3 | 33.3% | 33.3% | 0.0% | 0.0% | 3 | 1 | 0.0% | 0 | 0 |
| qwen3.5-9b | v0_baseline | 2 | 0.0% | 0.0% | 0.0% | 0.0% | 2 | 0 | 0.0% | 0 | 0 |

## Failure types

| Model | Variant | First attempt | DRY |
|---|---|---|---|
| gemma-4-12b | v0_baseline | parse_error 123, protocol_skipped_lookup 9, static_check:type_mismatch 6, static_check:output_not_parent 5, static_check:grammar 3, static_check:unknown_placeholder 1 | parse_error 127, static_check:grammar 18, protocol_skipped_lookup 9, static_check:type_mismatch 6, static_check:unknown_spender 5, static_check:unknown_placeholder 5 |
| gemma-4-12b | v1_small_model | static_check:arg_type 26, static_check:output_not_parent 20, protocol_skipped_lookup 9, static_check:literal_position 3, static_check:unknown_placeholder 3, static_check:grammar 3 | static_check:grammar 50, static_check:arg_type 14, static_check:unknown_placeholder 12, static_check:output_not_parent 12, static_check:unknown_spender 11, protocol_skipped_lookup 9 |
| gemma-4-e4b | v0_baseline | static_check:output_not_parent 39, static_check:arg_type 31, protocol_skipped_lookup 15, static_check:branch_merge 13, static_check:wallet_to_web 9, static_check:text_output_used 5 | static_check:grammar 55, static_check:output_not_parent 29, static_check:arg_type 23, protocol_skipped_lookup 15, static_check:unknown_placeholder 12, static_check:wallet_to_web 9 |
| lfm2.5-2.6b-q8_0 | v0_baseline | did_not_terminate 149, static_check:unknown_placeholder 37, static_check:arg_type 12, static_check:grammar 12, parse_error 12, static_check:type_mismatch 9 | did_not_terminate 160, static_check:grammar 52, parse_error 23, static_check:unknown_placeholder 16, static_check:arg_type 10, protocol_skipped_lookup 8 |
| qwen3.5-4b | v0_baseline | static_check:output_not_parent 21, static_check:arg_type 16, protocol_skipped_lookup 11, static_check:branch_merge 10, static_check:unknown_placeholder 9, static_check:literal_position 5 | static_check:output_not_parent 23, static_check:arg_type 19, static_check:grammar 18, static_check:unknown_placeholder 17, protocol_skipped_lookup 12, cond_missing_complement 10 |
| qwen3.5-9b | v0_baseline | static_check:output_not_parent 29, static_check:branch_merge 17, static_check:arg_type 16, protocol_skipped_lookup 15, static_check:type_mismatch 10, static_check:unknown_placeholder 8 | static_check:arg_type 28, static_check:output_not_parent 24, static_check:grammar 21, static_check:unknown_placeholder 19, protocol_skipped_lookup 15, static_check:branch_merge 10 |
