# DRY sampler vs first attempt (preset dry_soft)

Same cases, reps, seeds, grammar and prompts; only the DRY sampler differs. Both sides rescored with the same scorer. 'Token cap' = a turn reached max_tokens (runaway output). 'Repeats a tool' = cases whose expected plan or required lookups use the same tool twice, where DRY can do harm.

## All rows run

| Model | Variant | Rows | Valid first | Valid DRY | Correct first | Correct DRY | Cap hits first | Cap hits DRY | Correct first+retry | Fixed by DRY | Broken by DRY |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| gemma-4-12b | v0_baseline | 450 | 66.9% | 67.1% | 47.8% | 47.8% | 123 | 122 | 50.7% | 0 | 0 |
| gemma-4-12b | v1_small_model | 450 | 84.0% | 84.4% | 73.1% | 72.9% | 3 | 3 | 75.8% | 3 | 4 |
| gemma-4-e4b | v0_baseline | 450 | 71.1% | 71.1% | 60.4% | 60.4% | 0 | 0 | 64.2% | 0 | 0 |
| lfm2.5-2.6b-q8_0 | v0_baseline | 450 | 41.3% | 41.3% | 9.3% | 9.3% | 110 | 110 | 9.3% | 0 | 0 |
| qwen3.5-4b | v0_baseline | 450 | 81.3% | 81.3% | 52.2% | 52.2% | 3 | 3 | 53.6% | 0 | 0 |
| qwen3.5-9b | v0_baseline | 450 | 75.1% | 75.1% | 57.8% | 57.8% | 2 | 2 | 59.6% | 0 | 0 |

## Cases that repeat a tool (harm check)

| Model | Variant | Rows | Valid first | Valid DRY | Correct first | Correct DRY | Cap hits first | Cap hits DRY | Correct first+retry | Fixed by DRY | Broken by DRY |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| gemma-4-12b | v0_baseline | 204 | 53.9% | 53.9% | 34.8% | 34.8% | 82 | 82 | 37.3% | 0 | 0 |
| gemma-4-12b | v1_small_model | 204 | 79.4% | 80.4% | 61.8% | 61.3% | 3 | 3 | 64.7% | 3 | 4 |
| gemma-4-e4b | v0_baseline | 204 | 61.8% | 61.8% | 51.5% | 51.5% | 0 | 0 | 55.4% | 0 | 0 |
| lfm2.5-2.6b-q8_0 | v0_baseline | 204 | 30.9% | 30.9% | 3.4% | 3.4% | 67 | 67 | 3.4% | 0 | 0 |
| qwen3.5-4b | v0_baseline | 204 | 70.6% | 70.6% | 34.3% | 34.3% | 3 | 3 | 36.3% | 0 | 0 |
| qwen3.5-9b | v0_baseline | 204 | 63.2% | 63.2% | 41.7% | 41.7% | 2 | 2 | 45.6% | 0 | 0 |

## Rows where the first attempt hit the token cap (loop check)

| Model | Variant | Rows | Valid first | Valid DRY | Correct first | Correct DRY | Cap hits first | Cap hits DRY | Correct first+retry | Fixed by DRY | Broken by DRY |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| gemma-4-12b | v0_baseline | 123 | 0.0% | 0.8% | 0.0% | 0.0% | 123 | 122 | 0.0% | 0 | 0 |
| gemma-4-12b | v1_small_model | 3 | 0.0% | 0.0% | 0.0% | 0.0% | 3 | 3 | 0.0% | 0 | 0 |
| lfm2.5-2.6b-q8_0 | v0_baseline | 110 | 19.1% | 19.1% | 0.0% | 0.0% | 110 | 110 | 0.0% | 0 | 0 |
| qwen3.5-4b | v0_baseline | 3 | 33.3% | 33.3% | 0.0% | 0.0% | 3 | 3 | 0.0% | 0 | 0 |
| qwen3.5-9b | v0_baseline | 2 | 0.0% | 0.0% | 0.0% | 0.0% | 2 | 2 | 0.0% | 0 | 0 |

## Failure types

| Model | Variant | First attempt | DRY |
|---|---|---|---|
| gemma-4-12b | v0_baseline | parse_error 123, protocol_skipped_lookup 9, static_check:type_mismatch 6, static_check:output_not_parent 5, static_check:grammar 3, static_check:unknown_placeholder 1 | parse_error 122, protocol_skipped_lookup 9, static_check:type_mismatch 6, static_check:output_not_parent 5, static_check:grammar 3, static_check:unknown_placeholder 1 |
| gemma-4-12b | v1_small_model | static_check:arg_type 26, static_check:output_not_parent 20, protocol_skipped_lookup 9, static_check:literal_position 3, static_check:unknown_placeholder 3, static_check:grammar 3 | static_check:arg_type 26, static_check:output_not_parent 19, protocol_skipped_lookup 9, static_check:literal_position 3, static_check:unknown_placeholder 3, static_check:grammar 3 |
| gemma-4-e4b | v0_baseline | static_check:output_not_parent 39, static_check:arg_type 31, protocol_skipped_lookup 15, static_check:branch_merge 13, static_check:wallet_to_web 9, static_check:text_output_used 5 | static_check:output_not_parent 39, static_check:arg_type 31, protocol_skipped_lookup 15, static_check:branch_merge 13, static_check:wallet_to_web 9, static_check:text_output_used 5 |
| lfm2.5-2.6b-q8_0 | v0_baseline | did_not_terminate 149, static_check:unknown_placeholder 37, static_check:arg_type 12, static_check:grammar 12, parse_error 12, static_check:type_mismatch 9 | did_not_terminate 149, static_check:unknown_placeholder 37, static_check:arg_type 12, static_check:grammar 12, parse_error 12, static_check:type_mismatch 9 |
| qwen3.5-4b | v0_baseline | static_check:output_not_parent 21, static_check:arg_type 16, protocol_skipped_lookup 11, static_check:branch_merge 10, static_check:unknown_placeholder 9, static_check:literal_position 5 | static_check:output_not_parent 21, static_check:arg_type 16, protocol_skipped_lookup 11, static_check:branch_merge 10, static_check:unknown_placeholder 9, static_check:literal_position 5 |
| qwen3.5-9b | v0_baseline | static_check:output_not_parent 29, static_check:branch_merge 17, static_check:arg_type 16, protocol_skipped_lookup 15, static_check:type_mismatch 10, static_check:unknown_placeholder 8 | static_check:output_not_parent 29, static_check:branch_merge 17, static_check:arg_type 16, protocol_skipped_lookup 15, static_check:type_mismatch 10, static_check:unknown_placeholder 8 |
