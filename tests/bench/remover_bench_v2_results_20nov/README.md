# Remover bench v2: results (run 18 to 20 Nov 2026, handed over 23 Nov)

These are the results of the remover bench: the small model that deletes text the transaction does not need. A teammate ran it on a Colab L4 with llama.cpp b12360. The zip was named `remover_bench_v2_before_FIX36_refresh.zip`, so this run used the package from **before the FIX36 refresh**:
- **Pipeline numbers (SCREEN/MASK) are invalid**, because the old product refused `<` and `>`.
- **Remover numbers (S and Q systems) stand.**

`report.md` and `report_remover_bench_v2.html` have the full tables; `run_metadata.json` has the models and their file hashes.

**Raw runs (added 5 Dec).** `raw/<system>/` holds every model call and output (S0 to S5, Q0 to Q5, and the pipeline configurations), with `scored_rows.jsonl`, `payment_line_audit.csv` and `audit_failures_remover_bench_v2.html` from the same run. Rebuilding gives this `report.md` exactly:

```
python tests/bench/remover_bench_v2/harness/report.py --results-dir tests/bench/remover_bench_v2_results_20nov --out report_check.md
```

**Headline (requests, primary set):** every model-based remover deletes text the transaction needs ("harmful deletion"):

| System | Harmful deletion (raw) |
|---|---:|
| S2, Qwen2.5 0.5B | 86% |
| S3, Qwen2.5 0.5B | 30% |
| S4, Qwen2.5 0.5B | 25% |
| S5, Qwen2.5 1.5B | 45% |
| S0 and S1, the rule-based removers | 0% |

On documents, S3 to S5 delete needed text in 87 to 88% of cases.

## Verdict: no remover model in the product

**What we tried.**
- Qwen2.5 0.5B with three prompts: few-shot examples (S2), conservative (S3, S4) and query-blind (Q3).
- Qwen2.5 1.5B (S5).
- A teammate's extra run with LFM2.5 2.6B Q4_K_M, two prompts.
- A safety guard that falls back to the original text whenever the model deletes a protected value.

**What we saw.**
- **Qwen on requests:** every setup deletes text the transaction needs, from 25% (S4) to 86% (S2) of requests.
- **Qwen on documents:** 87% to 88% for S3 to S5.
- **With the guard on:** S2 becomes safe (0.4% harmful) only because the guard undoes 86% of its outputs. What's left removes 0.9% of the removable text, so it is safe only by doing nothing.
- **Query-blind Qwen (Q3):** keeps the answer the user needs in only 31% to 46% of document-question pairs.
- **LFM2.5 2.6B, the best model run:** removes 30.4% of the removable text with 1.7% harmful deletions. The rule-based remover S1 removes 28.5% with 0 harmful deletions and no model at all. On documents, LFM2.5 deletes needed text in 10% of cases.

**Conclusion: the remover models are removed from the design; removal stays rule-based.**
- A model that deletes an amount, an address or a condition the user typed changes what gets signed. Even a few percent is unacceptable when the rule-based remover does as much with zero harm.
- What we give up: model-based removal would trim more chatter before the planner sees it. That is a cost in prompt length, not in safety, because the planner already ignores chatter.

The teammate's extra run with LFM2.5-2.6B Q4_K_M is in the zip (`results_lfm2_5_2_6b_q4_k_m/`), not copied here.
