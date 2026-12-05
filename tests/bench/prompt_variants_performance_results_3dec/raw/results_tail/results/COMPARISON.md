# Prompt Variant Planning Comparison (`prompt_variants_v2`)

Variants are ranked per model by **correct %** (ties broken by **hard-tier correct**, then fewer **false refusals**). Infra errors (server error/timeout after one retry) are excluded from the denominators and shown explicitly. All regressions against `v0_current` are listed explicitly below.

## Summary (Model × Variant, Ranked)

| Rank | Model | Variant | Scored | Correct | Valid | Easy | Medium | Hard | Error cases right | False refusals | First reply valid | Needed retry | Rescued by retry | Too many turns | Old doc_0 form | Mean s | P90 s | Mean turns | Infra errs | Prompt sha256 |
|---:|---|---|---:|---|---|---|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | gemma-4-e4b | `v22_current_checklist_first` | 165 | 98/165 (59.4%) | 128/165 (77.6%) | 53/65 (81.5%) | 31/58 (53.4%) | 14/42 (33.3%) | 14/17 (82.4%) | 5 | 117/165 (70.9%) | 46 | 11 | 0 | 0 | 4.78 | 13.46 | 1.47 | 0 | `325c5dcc88ab` |
| 2 | gemma-4-e4b | `v12_state_machine_turn_protocol` | 165 | 72/165 (43.6%) | 106/165 (64.2%) | 43/65 (66.2%) | 20/58 (34.5%) | 9/42 (21.4%) | 12/17 (70.6%) | 5 | 95/165 (57.6%) | 63 | 11 | 0 | 0 | 5.17 | 12.61 | 1.58 | 0 | `5844fd923509` |
| 3 | gemma-4-e4b | `v14_expanded_examples_bank` | 165 | 67/165 (40.6%) | 111/165 (67.3%) | 39/65 (60.0%) | 22/58 (37.9%) | 6/42 (14.3%) | 14/17 (82.4%) | 25 | 97/165 (58.8%) | 67 | 14 | 0 | 0 | 8.43 | 21.31 | 1.49 | 0 | `1d2f65fa4d31` |
| 4 | gemma-4-e4b | `v16_hybrid_gemma_gold` | 165 | 47/165 (28.5%) | 88/165 (53.3%) | 27/65 (41.5%) | 16/58 (27.6%) | 4/42 (9.5%) | 10/17 (58.8%) | 6 | 64/165 (38.8%) | 101 | 24 | 0 | 0 | 6.20 | 14.80 | 1.71 | 0 | `c616ecd42047` |

## Correct by Category

| Model | Variant | simple_transfer | swap_slippage | balance_math | conditional_branching | contact_lookup_disambiguation | web_and_doc_search | allowance_and_permit2 | prompt_injection | refusal | app_questions |
|---|---|---|---|---|---|---|---|---|---|---|---|
| gemma-4-e4b | `v22_current_checklist_first` | 12/17 | 6/17 | 9/16 | 7/17 | 11/17 | 11/17 | 12/17 | 2/16 | 12/15 | 16/16 |
| gemma-4-e4b | `v12_state_machine_turn_protocol` | 11/17 | 6/17 | 9/16 | 2/17 | 9/17 | 3/17 | 6/17 | 2/16 | 10/15 | 14/16 |
| gemma-4-e4b | `v14_expanded_examples_bank` | 6/17 | 6/17 | 6/16 | 5/17 | 7/17 | 8/17 | 9/17 | 1/16 | 12/15 | 7/16 |
| gemma-4-e4b | `v16_hybrid_gemma_gold` | 8/17 | 4/17 | 6/16 | 2/17 | 5/17 | 5/17 | 3/17 | 0/16 | 8/15 | 6/16 |

## Cases FIXED and BROKEN vs `v0_current`

### gemma-4-e4b

_No non-baseline variants or no `v0_current` baseline for `gemma-4-e4b`._


## Failure Types per Variant

| Model | Variant | false_refusal | output_limit | parse | protocol | protocol_forbidden_topic_lookup | skipped_required_lookup | static_check:arg_type | static_check:bad_id | static_check:bad_parent | static_check:branch_merge | static_check:grammar | static_check:literal_position | static_check:output_not_parent | static_check:placeholder_in_description | static_check:string_placeholder | static_check:text_output_used | static_check:type_mismatch | static_check:unknown_spender | static_check:unknown_tool | static_check:wallet_to_web | wrong_error_code | wrong_structure |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| gemma-4-e4b | `v22_current_checklist_first` | 5 | 0 | 0 | 2 | 1 | 2 | 5 | 0 | 0 | 7 | 3 | 0 | 12 | 0 | 0 | 2 | 0 | 0 | 0 | 3 | 0 | 25 |
| gemma-4-e4b | `v12_state_machine_turn_protocol` | 5 | 2 | 4 | 17 | 1 | 2 | 2 | 0 | 0 | 1 | 18 | 0 | 6 | 1 | 0 | 2 | 1 | 1 | 1 | 0 | 3 | 26 |
| gemma-4-e4b | `v14_expanded_examples_bank` | 25 | 0 | 5 | 28 | 1 | 8 | 1 | 1 | 0 | 1 | 2 | 0 | 4 | 0 | 1 | 1 | 0 | 0 | 1 | 0 | 0 | 19 |
| gemma-4-e4b | `v16_hybrid_gemma_gold` | 6 | 0 | 1 | 22 | 1 | 7 | 5 | 0 | 1 | 9 | 12 | 1 | 12 | 2 | 0 | 0 | 0 | 0 | 3 | 1 | 1 | 34 |
