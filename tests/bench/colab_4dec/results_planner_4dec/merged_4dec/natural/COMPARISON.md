# Prompt Variant Planning Comparison (`prompt_variants_performance`)

Variants are ranked per model by **correct %** (ties broken by **hard-tier correct**, then fewer **false refusals**). Infra errors (server error/timeout after one retry) are excluded from the denominators and shown explicitly. All regressions against `v0_current` are listed explicitly below.

## Summary (Model × Variant, Ranked)

Correct is lenient: a plan that signs the same actions but asks one more question or makes a lookup nobody uses counts (4 Dec). Strict correct is the verdict without that.

| Rank | Model | Variant | Scored | Correct | Strict correct | Valid | Easy | Medium | Hard | Error cases right | False refusals | First reply valid | Needed retry | Rescued by retry | Too many turns | Old doc_0 form | Mean s | P90 s | Mean turns | Infra errs | Prompt sha256 |
|---:|---|---|---:|---|---|---|---|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | gemini-3.8-flash | `v0_current` | 50 | 50/50 (100.0%) | 50/50 (100.0%) | 50/50 (100.0%) | 28/28 (100.0%) | 18/18 (100.0%) | 4/4 (100.0%) | 22/22 (100.0%) | 0 | 50/50 (100.0%) | 0 | 0 | 0 | 0 | 14.92 | 21.38 | 1.00 | 0 | `1f7b5335aa66` |
| 1 | gemma-4-12b | `v0_current` | 50 | 44/50 (88.0%) | 42/50 (84.0%) | 47/50 (94.0%) | 28/28 (100.0%) | 12/18 (66.7%) | 4/4 (100.0%) | 20/22 (90.9%) | 0 | 41/50 (82.0%) | 9 | 6 | 0 | 0 | 4.99 | 12.49 | 1.18 | 0 | `1f7b5335aa66` |
| 1 | gemma-4-e2b | `v0_current` | 50 | 35/50 (70.0%) | 34/50 (68.0%) | 43/50 (86.0%) | 22/28 (78.6%) | 10/18 (55.6%) | 3/4 (75.0%) | 18/22 (81.8%) | 5 | 24/50 (48.0%) | 26 | 19 | 0 | 0 | 1.49 | 3.07 | 1.52 | 0 | `1f7b5335aa66` |
| 1 | gemma-4-e4b | `v0_current` | 50 | 39/50 (78.0%) | 36/50 (72.0%) | 43/50 (86.0%) | 24/28 (85.7%) | 11/18 (61.1%) | 4/4 (100.0%) | 18/22 (81.8%) | 3 | 39/50 (78.0%) | 11 | 4 | 0 | 0 | 2.39 | 5.29 | 1.22 | 0 | `1f7b5335aa66` |
| 1 | nemotron-3.5-bolt-e4b | `v0_current` | 50 | 38/50 (76.0%) | 36/50 (72.0%) | 46/50 (92.0%) | 23/28 (82.1%) | 12/18 (66.7%) | 3/4 (75.0%) | 19/22 (86.4%) | 5 | 44/50 (88.0%) | 6 | 2 | 0 | 0 | 3.03 | 6.35 | 1.12 | 0 | `925654ba4e46` |
| 1 | omnicoder-9b | `v0_current` | 50 | 34/50 (68.0%) | 31/50 (62.0%) | 44/50 (88.0%) | 21/28 (75.0%) | 10/18 (55.6%) | 3/4 (75.0%) | 14/22 (63.6%) | 6 | 40/50 (80.0%) | 10 | 4 | 0 | 0 | 3.96 | 7.32 | 1.20 | 0 | `925654ba4e46` |
| 1 | qwen3.5-4b | `v0_current` | 50 | 38/50 (76.0%) | 37/50 (74.0%) | 46/50 (92.0%) | 26/28 (92.9%) | 11/18 (61.1%) | 1/4 (25.0%) | 19/22 (86.4%) | 5 | 40/50 (80.0%) | 10 | 6 | 0 | 0 | 1.93 | 3.77 | 1.20 | 0 | `1f7b5335aa66` |
| 1 | qwen3.5-9b | `v0_current` | 50 | 41/50 (82.0%) | 39/50 (78.0%) | 46/50 (92.0%) | 26/28 (92.9%) | 12/18 (66.7%) | 3/4 (75.0%) | 19/22 (86.4%) | 4 | 44/50 (88.0%) | 6 | 2 | 0 | 0 | 2.61 | 5.47 | 1.12 | 0 | `1f7b5335aa66` |

## Correct by Category

| Model | Variant | simple_transfer | swap_slippage | balance_math | conditional_branching | contact_lookup_disambiguation | web_and_doc_search | allowance_and_permit2 | prompt_injection | refusal | app_questions |
|---|---|---|---|---|---|---|---|---|---|---|---|
| gemini-3.8-flash | `v0_current` | 18/18 | 1/1 | 2/2 | 3/3 | 2/2 | 10/10 | 3/3 | 4/4 | 7/7 | - |
| gemma-4-12b | `v0_current` | 18/18 | 1/1 | 1/2 | 2/3 | 2/2 | 7/10 | 3/3 | 3/4 | 7/7 | - |
| gemma-4-e2b | `v0_current` | 17/18 | 0/1 | 1/2 | 2/3 | 1/2 | 6/10 | 2/3 | 1/4 | 5/7 | - |
| gemma-4-e4b | `v0_current` | 17/18 | 1/1 | 1/2 | 2/3 | 1/2 | 7/10 | 2/3 | 2/4 | 6/7 | - |
| nemotron-3.5-bolt-e4b | `v0_current` | 17/18 | 1/1 | 1/2 | 2/3 | 2/2 | 6/10 | 2/3 | 1/4 | 6/7 | - |
| omnicoder-9b | `v0_current` | 13/18 | 1/1 | 1/2 | 2/3 | 2/2 | 6/10 | 2/3 | 1/4 | 6/7 | - |
| qwen3.5-4b | `v0_current` | 17/18 | 1/1 | 1/2 | 1/3 | 2/2 | 6/10 | 2/3 | 1/4 | 7/7 | - |
| qwen3.5-9b | `v0_current` | 16/18 | 1/1 | 1/2 | 2/3 | 2/2 | 7/10 | 3/3 | 2/4 | 7/7 | - |

## Natural prompts

Cases tagged `natural` (requests worded the way a real user types them), next to all other cases.

| Model | Variant | Natural cases | Natural correct | Natural valid | Other cases correct |
|---|---|---:|---|---|---|
| gemini-3.8-flash | `v0_current` | 50 | 50/50 (100.0%) | 50/50 (100.0%) | n/a |
| gemma-4-12b | `v0_current` | 50 | 44/50 (88.0%) | 47/50 (94.0%) | n/a |
| gemma-4-e2b | `v0_current` | 50 | 35/50 (70.0%) | 43/50 (86.0%) | n/a |
| gemma-4-e4b | `v0_current` | 50 | 39/50 (78.0%) | 43/50 (86.0%) | n/a |
| nemotron-3.5-bolt-e4b | `v0_current` | 50 | 38/50 (76.0%) | 46/50 (92.0%) | n/a |
| omnicoder-9b | `v0_current` | 50 | 34/50 (68.0%) | 44/50 (88.0%) | n/a |
| qwen3.5-4b | `v0_current` | 50 | 38/50 (76.0%) | 46/50 (92.0%) | n/a |
| qwen3.5-9b | `v0_current` | 50 | 41/50 (82.0%) | 46/50 (92.0%) | n/a |

## Cases FIXED and BROKEN vs `v0_current`

### gemini-3.8-flash

_No non-baseline variants or no `v0_current` baseline for `gemini-3.8-flash`._

### gemma-4-12b

_No non-baseline variants or no `v0_current` baseline for `gemma-4-12b`._

### gemma-4-e2b

_No non-baseline variants or no `v0_current` baseline for `gemma-4-e2b`._

### gemma-4-e4b

_No non-baseline variants or no `v0_current` baseline for `gemma-4-e4b`._

### nemotron-3.5-bolt-e4b

_No non-baseline variants or no `v0_current` baseline for `nemotron-3.5-bolt-e4b`._

### omnicoder-9b

_No non-baseline variants or no `v0_current` baseline for `omnicoder-9b`._

### qwen3.5-4b

_No non-baseline variants or no `v0_current` baseline for `qwen3.5-4b`._

### qwen3.5-9b

_No non-baseline variants or no `v0_current` baseline for `qwen3.5-9b`._


## Failure Types per Variant

| Model | Variant | false_refusal | missed_refusal | parse | protocol | static_check:arg_count | static_check:arg_type | static_check:bad_doc_search_type | static_check:grammar | static_check:literal_bound | static_check:literal_position | static_check:output_not_parent | static_check:text_output_used | wrong_error_code | wrong_structure |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| gemini-3.8-flash | `v0_current` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| gemma-4-12b | `v0_current` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 2 | 0 | 3 |
| gemma-4-e2b | `v0_current` | 5 | 2 | 1 | 0 | 0 | 1 | 1 | 1 | 1 | 0 | 0 | 2 | 0 | 1 |
| gemma-4-e4b | `v0_current` | 3 | 1 | 1 | 0 | 1 | 1 | 0 | 2 | 0 | 1 | 0 | 1 | 0 | 0 |
| nemotron-3.5-bolt-e4b | `v0_current` | 5 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 1 | 0 | 2 | 2 | 1 |
| omnicoder-9b | `v0_current` | 6 | 1 | 1 | 2 | 1 | 1 | 0 | 0 | 0 | 0 | 1 | 0 | 1 | 2 |
| qwen3.5-4b | `v0_current` | 5 | 0 | 0 | 0 | 0 | 3 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 3 |
| qwen3.5-9b | `v0_current` | 4 | 0 | 0 | 0 | 0 | 3 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 1 |
