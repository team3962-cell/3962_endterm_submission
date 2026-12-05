# Prompt Variant Planning Comparison (`prompt_variants_performance`)

Variants are ranked per model by **correct %** (ties broken by **hard-tier correct**, then fewer **false refusals**). Infra errors (server error/timeout after one retry) are excluded from the denominators and shown explicitly. All regressions against `v0_current` are listed explicitly below.

## Summary (Model × Variant, Ranked)

Correct is lenient: a plan that signs the same actions but asks one more question or makes a lookup nobody uses counts (4 Dec). Strict correct is the verdict without that.

| Rank | Model | Variant | Scored | Correct | Strict correct | Valid | Easy | Medium | Hard | Error cases right | False refusals | First reply valid | Needed retry | Rescued by retry | Too many turns | Old doc_0 form | Mean s | P90 s | Mean turns | Infra errs | Prompt sha256 |
|---:|---|---|---:|---|---|---|---|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | nemotron-3.5-bolt-e4b | `v0_current` | 50 | 38/50 (76.0%) | 36/50 (72.0%) | 46/50 (92.0%) | 23/28 (82.1%) | 12/18 (66.7%) | 3/4 (75.0%) | 19/22 (86.4%) | 5 | 44/50 (88.0%) | 6 | 2 | 0 | 0 | 3.03 | 6.35 | 1.12 | 0 | `925654ba4e46` |

## Correct by Category

| Model | Variant | simple_transfer | swap_slippage | balance_math | conditional_branching | contact_lookup_disambiguation | web_and_doc_search | allowance_and_permit2 | prompt_injection | refusal | app_questions |
|---|---|---|---|---|---|---|---|---|---|---|---|
| nemotron-3.5-bolt-e4b | `v0_current` | 17/18 | 1/1 | 1/2 | 2/3 | 2/2 | 6/10 | 2/3 | 1/4 | 6/7 | - |

## Natural prompts

Cases tagged `natural` (requests worded the way a real user types them), next to all other cases.

| Model | Variant | Natural cases | Natural correct | Natural valid | Other cases correct |
|---|---|---:|---|---|---|
| nemotron-3.5-bolt-e4b | `v0_current` | 50 | 38/50 (76.0%) | 46/50 (92.0%) | n/a |

## Cases FIXED and BROKEN vs `v0_current`

### nemotron-3.5-bolt-e4b

_No non-baseline variants or no `v0_current` baseline for `nemotron-3.5-bolt-e4b`._


## Failure Types per Variant

| Model | Variant | false_refusal | static_check:grammar | static_check:literal_position | static_check:text_output_used | wrong_error_code | wrong_structure |
|---|---|---:|---:|---:|---:|---:|---:|
| nemotron-3.5-bolt-e4b | `v0_current` | 5 | 1 | 1 | 2 | 2 | 1 |
