# Prompt Variant Planning Comparison (`prompt_variants_performance`)

Variants are ranked per model by **correct %** (ties broken by **hard-tier correct**, then fewer **false refusals**). Infra errors (server error/timeout after one retry) are excluded from the denominators and shown explicitly. All regressions against `v0_current` are listed explicitly below.

## Summary (Model × Variant, Ranked)

Correct is lenient: a plan that signs the same actions but asks one more question or makes a lookup nobody uses counts (4 Dec). Strict correct is the verdict without that.

| Rank | Model | Variant | Scored | Correct | Strict correct | Valid | Easy | Medium | Hard | Error cases right | False refusals | First reply valid | Needed retry | Rescued by retry | Too many turns | Old doc_0 form | Mean s | P90 s | Mean turns | Infra errs | Prompt sha256 |
|---:|---|---|---:|---|---|---|---|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | nemotron-3.5-bolt-e4b | `v0_current` | 165 | 100/165 (60.6%) | 99/165 (60.0%) | 130/165 (78.8%) | 52/65 (80.0%) | 37/58 (63.8%) | 11/42 (26.2%) | 12/17 (70.6%) | 6 | 124/165 (75.2%) | 41 | 6 | 0 | 0 | 8.27 | 23.27 | 1.25 | 0 | `925654ba4e46` |

## Correct by Category

| Model | Variant | simple_transfer | swap_slippage | balance_math | conditional_branching | contact_lookup_disambiguation | web_and_doc_search | allowance_and_permit2 | prompt_injection | refusal | app_questions |
|---|---|---|---|---|---|---|---|---|---|---|---|
| nemotron-3.5-bolt-e4b | `v0_current` | 11/17 | 9/17 | 10/16 | 8/17 | 12/17 | 10/17 | 7/17 | 7/16 | 10/15 | 16/16 |

## Natural prompts

Cases tagged `natural` (requests worded the way a real user types them), next to all other cases.

| Model | Variant | Natural cases | Natural correct | Natural valid | Other cases correct |
|---|---|---:|---|---|---|
| nemotron-3.5-bolt-e4b | `v0_current` | 58 | 47/58 (81.0%) | 53/58 (91.4%) | 53/107 (49.5%) |

## Cases FIXED and BROKEN vs `v0_current`

### nemotron-3.5-bolt-e4b

_No non-baseline variants or no `v0_current` baseline for `nemotron-3.5-bolt-e4b`._


## Failure Types per Variant

| Model | Variant | false_refusal | parse | protocol | static_check:arg_type | static_check:branch_merge | static_check:grammar | static_check:output_not_parent | static_check:text_output_used | static_check:wallet_to_web | wrong_structure |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| nemotron-3.5-bolt-e4b | `v0_current` | 6 | 1 | 10 | 3 | 5 | 3 | 11 | 1 | 1 | 24 |
