# Prompt Variant Planning Comparison (`prompt_variants_performance`)

Variants are ranked per model by **correct %** (ties broken by **hard-tier correct**, then fewer **false refusals**). Infra errors (server error/timeout after one retry) are excluded from the denominators and shown explicitly. All regressions against `v0_current` are listed explicitly below.

## Summary (Model × Variant, Ranked)

Correct is lenient: a plan that signs the same actions but asks one more question or makes a lookup nobody uses counts (4 Dec). Strict correct is the verdict without that.

| Rank | Model | Variant | Scored | Correct | Strict correct | Valid | Easy | Medium | Hard | Error cases right | False refusals | First reply valid | Needed retry | Rescued by retry | Too many turns | Old doc_0 form | Mean s | P90 s | Mean turns | Infra errs | Prompt sha256 |
|---:|---|---|---:|---|---|---|---|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | omnicoder-9b | `v0_current` | 165 | 108/165 (65.5%) | 107/165 (64.8%) | 138/165 (83.6%) | 58/65 (89.2%) | 39/58 (67.2%) | 11/42 (26.2%) | 11/17 (64.7%) | 8 | 133/165 (80.6%) | 32 | 5 | 0 | 0 | 8.12 | 22.89 | 1.19 | 0 | `925654ba4e46` |

## Correct by Category

| Model | Variant | simple_transfer | swap_slippage | balance_math | conditional_branching | contact_lookup_disambiguation | web_and_doc_search | allowance_and_permit2 | prompt_injection | refusal | app_questions |
|---|---|---|---|---|---|---|---|---|---|---|---|
| omnicoder-9b | `v0_current` | 14/17 | 11/17 | 12/16 | 9/17 | 14/17 | 11/17 | 7/17 | 6/16 | 9/15 | 15/16 |

## Natural prompts

Cases tagged `natural` (requests worded the way a real user types them), next to all other cases.

| Model | Variant | Natural cases | Natural correct | Natural valid | Other cases correct |
|---|---|---:|---|---|---|
| omnicoder-9b | `v0_current` | 58 | 52/58 (89.7%) | 55/58 (94.8%) | 56/107 (52.3%) |

## Cases FIXED and BROKEN vs `v0_current`

### omnicoder-9b

_No non-baseline variants or no `v0_current` baseline for `omnicoder-9b`._


## Failure Types per Variant

| Model | Variant | false_refusal | parse | protocol | static_check:arg_type | static_check:branch_merge | static_check:grammar | static_check:output_not_parent | static_check:placeholder_in_description | static_check:text_output_used | static_check:unknown_spender | static_check:wallet_to_web | wrong_structure |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| omnicoder-9b | `v0_current` | 8 | 1 | 2 | 4 | 2 | 1 | 8 | 2 | 3 | 1 | 3 | 22 |
