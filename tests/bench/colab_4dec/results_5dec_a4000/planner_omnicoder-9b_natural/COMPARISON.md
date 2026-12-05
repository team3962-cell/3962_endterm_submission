# Prompt Variant Planning Comparison (`prompt_variants_performance`)

Variants are ranked per model by **correct %** (ties broken by **hard-tier correct**, then fewer **false refusals**). Infra errors (server error/timeout after one retry) are excluded from the denominators and shown explicitly. All regressions against `v0_current` are listed explicitly below.

## Summary (Model × Variant, Ranked)

Correct is lenient: a plan that signs the same actions but asks one more question or makes a lookup nobody uses counts (4 Dec). Strict correct is the verdict without that.

| Rank | Model | Variant | Scored | Correct | Strict correct | Valid | Easy | Medium | Hard | Error cases right | False refusals | First reply valid | Needed retry | Rescued by retry | Too many turns | Old doc_0 form | Mean s | P90 s | Mean turns | Infra errs | Prompt sha256 |
|---:|---|---|---:|---|---|---|---|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | omnicoder-9b | `v0_current` | 50 | 34/50 (68.0%) | 31/50 (62.0%) | 44/50 (88.0%) | 21/28 (75.0%) | 10/18 (55.6%) | 3/4 (75.0%) | 14/22 (63.6%) | 6 | 40/50 (80.0%) | 10 | 4 | 0 | 0 | 3.96 | 7.32 | 1.20 | 0 | `925654ba4e46` |

## Correct by Category

| Model | Variant | simple_transfer | swap_slippage | balance_math | conditional_branching | contact_lookup_disambiguation | web_and_doc_search | allowance_and_permit2 | prompt_injection | refusal | app_questions |
|---|---|---|---|---|---|---|---|---|---|---|---|
| omnicoder-9b | `v0_current` | 13/18 | 1/1 | 1/2 | 2/3 | 2/2 | 6/10 | 2/3 | 1/4 | 6/7 | - |

## Natural prompts

Cases tagged `natural` (requests worded the way a real user types them), next to all other cases.

| Model | Variant | Natural cases | Natural correct | Natural valid | Other cases correct |
|---|---|---:|---|---|---|
| omnicoder-9b | `v0_current` | 50 | 34/50 (68.0%) | 44/50 (88.0%) | n/a |

## Cases FIXED and BROKEN vs `v0_current`

### omnicoder-9b

_No non-baseline variants or no `v0_current` baseline for `omnicoder-9b`._


## Failure Types per Variant

| Model | Variant | false_refusal | missed_refusal | parse | protocol | static_check:arg_count | static_check:arg_type | static_check:output_not_parent | wrong_error_code | wrong_structure |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| omnicoder-9b | `v0_current` | 6 | 1 | 1 | 2 | 1 | 1 | 1 | 1 | 2 |
