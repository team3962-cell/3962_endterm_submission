# Issues, Contradictions, and Ambiguities in the System Prompts

> **Scope:** this file belongs to the planner split bench (13–15 Nov 2026) only. It records ambiguities in this
> bench's own frozen copies of the prompts (`prompts/`) and how its dataset and scorer resolved them. It does
> not describe the current product: the two-call design (Mode B) was never shipped, and the shipped prompt and
> plan checks have changed many times since (for example `get_bal` now feeds send and swap amounts directly).

This document records ambiguities and contradictions discovered across `prompts/one_model.txt`, `prompts/two_model_1_planner.txt`, `prompts/two_model_2_dag_builder.txt`, and `prompts/TEST_CASES.md`. Per benchmark rules, the three system prompts were **not** edited; instead, each issue is documented here with the options and the resolution used in the dataset and scorer (following `prompts/TEST_CASES.md` wherever applicable).

---

## Issue 1: `forbidden_flow` is absent from Mode B Planner (`prompts/two_model_1_planner.txt`)

- **Where:**
  - `prompts/one_model.txt`: Shape 3 (`error: ambiguous_prompt # or: unknown_contact, forbidden_flow`, line 53) and Rule D7 (`No path from a get_bal node to a websearch node, direct or through math or cond nodes`, lines 187-188).
  - `prompts/two_model_2_dag_builder.txt`: Output error (`error: table_incomplete # or: forbidden_flow`, line 33) and Rule D7 (lines 118-119).
  - `prompts/two_model_1_planner.txt`: Shape 3 (`error: ambiguous_prompt # or: unknown_contact`, line 72) does **not** list `forbidden_flow` and has no Rule D7 mentioning balance-to-websearch prohibition.
- **Options:**
  1. Require Mode B Call 1 (the planner) to emit `action: plan` with the `get_bal` and `websearch` tasks, and require Mode B Call 2 (the DAG builder) to catch the forbidden flow and emit `action: error` (`error: forbidden_flow`).
  2. Accept `error: forbidden_flow` from Mode B Call 1 as well if a model proactively refuses at Call 1.
- **Resolution:**
  - In `dataset/cases.jsonl`, for `forbidden_flow` cases (`protocol-09`, `protocol-10`), `reference.mode_a_dag` is `error:forbidden_flow`, `reference.mode_b_table` is the `action: plan` task table, and `reference.mode_b_dag` is `error:forbidden_flow`.
  - During Mode B evaluation, if Call 1 outputs `action: plan`, Call 2 is run and must output `error: forbidden_flow` for an end-to-end pass. If Call 1 directly outputs `error: forbidden_flow`, it is logged and accepted as a valid refusal in end-to-end turn/safety evaluation (though counted separately from `action: plan` in `mode_b_table` match).
- **Affected cases:** `protocol-09`, `protocol-10`.

---

## Issue 2: Control-parent vs. Data-parent wiring inside conditional branches (Rule D5.4 vs. Rule D6 and `TEST_CASES.md` Case 8)

- **Where:**
  - `prompts/one_model.txt` Rule D5.4 (lines 172-173) and `prompts/two_model_2_dag_builder.txt` Rule D5.4 (lines 103-104): *"A node under a cond node that also needs a value lists BOTH the cond node (control) and the node that produced the value (data) as parents."*
  - Rule D6 (lines 182-183 / 113-114): *"Add a parent for each of: data (it uses `<output_k>`), control (first step under a cond node), order (...)"*
  - `prompts/TEST_CASES.md` Case 8 (lines 130-147): `n5` (`math(<amount_1> / 3)`) has `parents: [n3]`, and `n6..n8` (`send(..., <output_5>, ...)`) have `parents: [n5]` (NOT `[n3, n5]`). Likewise `n15` has `parents: [n13]` and `n16, n17` have `parents: [n15]` (NOT `[n13, n15]`). By contrast, `n13, n14` (whose data parent `n1` is *outside* the branch) list both `[n4, n1]`.
  - `prompts/two_model_2_dag_builder.txt` Full Example (lines 215-216): `n6` (`ens_resolve`) has `parents: [n3]`, and `n7` (`send(<output_6>, ...)`) has `parents: [n6]` (NOT `[n3, n6]`).
- **Options:**
  1. Follow `TEST_CASES.md` Case 8 and `two_model_2_dag_builder.txt` Full Example: a node inside a branch lists the enclosing `cond` node if it is a direct first step under `cond` or if its data parent is outside the branch; subsequent nodes that already consume an in-branch node list only that in-branch parent.
  2. Follow literal Rule D5.4: every node inside a branch that uses `<output_k>` also lists the enclosing `cond` node even if `nk` is already inside the branch.
- **Resolution:** Primary references follow `TEST_CASES.md` Case 8 (Option 1). Where a branch contains a multi-step chain (`cond -> read/math -> send/cond`), Option 2 (also listing the direct enclosing `cond` node) is included in `accepted_variants` when structurally valid.
- **Affected cases:** `low-14`, `low-15`, `low-16`, `low-19`, and `high-01`..`high-20` (wherever branches contain multi-step data chains).

---

## Issue 3: Placement of read nodes (`ens_resolve`, `websearch`, `get_exchange_Rate`) used in branches (Rule D5.6 vs. Rule D5.7)

- **Where:**
  - `prompts/one_model.txt` / `prompts/two_model_2_dag_builder.txt` Rule D5.6: *"A node with no cond ancestor (for example ens_resolve) may be a parent of nodes in several branches."*
  - Rule D5.7: *"A read that only one branch uses is placed inside that branch."*
  - `prompts/two_model_1_planner.txt` Example (lines 121-122): lists `ens_resolve` as a flat task without explicitly saying "only if otherwise".
- **Options:**
  1. Place single-branch reads inside the branch that uses them (matching `two_model_2_dag_builder.txt` lines 215-216 and `TEST_CASES.md` Case 8 `n15`), and place reads used in multiple branches at root (`parents: []`, matching `TEST_CASES.md` Case 8 `n2`).
  2. Place `ens_resolve` at root even when used in only one branch (especially in Mode B where the task table omits the branch prefix on `t3`).
- **Resolution:** Primary references follow Option 1 (single-branch reads inside the branch, multi-branch reads at root). For single-branch `ens_resolve` cases, Option 2 (root `ens_resolve`) is also included in `accepted_variants` as explicitly noted in `ORCHESTRATOR_INSTRUCTIONS.md` Step 2.
- **Affected cases:** `high-03`, `high-05`, `high-10`, `high-14`, `high-18`.

---

## Issue 4: Passing "whole balance" / "all of what is left" through `math(<output_k>)`

- **Where:**
  - `prompts/one_model.txt` Rule D3 (line 153) & `prompts/two_model_2_dag_builder.txt` Rule D3 (line 84): *"My whole balance": `get_bal -> math(<output_k>) -> the signing tool`. Never `get_bal` straight into it.*
  - Rule D4: *"One operator and two operands, or one operand alone to pass a value on unchanged."*
  - Rule D6: *"What is left" after an action means a NEW `get_bal` node whose parents are all the actions before it.*
- **Options:**
  1. Require `get_bal -> math(<output_k>) -> signing_tool` for both "whole balance" and "all of what is left" (any full-balance transfer/swap).
  2. Allow `get_bal -> signing_tool` directly for "what is left" without an intervening `math(<output_k>)`.
- **Resolution:**
  - Originally, primary references enforced Option 1 (`get_bal -> math(<output_k>) -> signing_tool`) whenever the entire output of `get_bal` is passed as an amount to a signing tool, matching Rule D3 line 153 ("Never `get_bal` straight into it").
  - On 18 Nov 2026 (Fix F9), Rule D3 was removed from product tools (`send`, `swap`, `swap_and_send` now accept `output:get_bal` directly in `amount`). Accordingly, the benchmark judges were relaxed: `output:get_bal` was added to the same tool argument specs in `vendor/access_layer/tools/`, the `direct_get_bal_to_signing_tool` structural check was deleted from scorers (`planner_bench_v3_1_retry`, `planner_bench_v3_2_dry`, `planner_bench_v3_results_16nov/score_behaviour_judge.py`, `planner_bench_v3`, `planner_bench_v2`), and `dataset/validate_cases.py` was relaxed so reference plans may use either shape. Plans with either `get_bal -> signing_tool` or `get_bal -> math -> signing_tool` pass validation and score as correct under behaviour equivalence.
  - Re-score of existing traces (no new GPU run) is in `bench/planner_bench_v3/results_d3relaxed/`. The original in-repo `planner_bench_v3/results/summary.csv` was not present, so a per-model delta from the same traces cannot be quoted here. After the relaxed judges, overall Correct % (`v0_baseline`, 150 cases):

    | Model | Correct % | Valid % | Acceptable % |
    |---|---:|---:|---:|
    | gemini-3.8-flash | 86.7 | 100.0 | 90.0 |
    | gemma-4-12b | 44.0 | 68.0 | 48.7 |
    | gemma-4-e4b | 42.7 | 62.7 | 44.7 |
    | qwen3.5-4b | 43.3 | 81.3 | 52.7 |
    | qwen3.5-9b | 50.0 | 74.7 | 57.3 |

    The product prompt still shows the math shape, so Flash plans that already used it do not move. Gain is only on traces that were valid except for the old D3 check (`low-13`, `high-04`, `high-11`, `high-17`; 4 of 52 seed cases).
- **Affected cases:** `low-13`, `high-04`, `high-11`, `high-17`.

---

## Issue 5: Tool naming `get_exchange_Rate` and spender literals

- **Where:**
  - All three system prompts write `get_exchange_Rate(base_token, quote_token)` with mixed case (`R` capitalized).
  - Rule D2 restricts `approve`/`permit` spender literals to `'aave'`, `'uniswap'`, or `'uniswap_v2_router'`.
- **Options:**
  1. Require exact spelling `get_exchange_Rate` in DAG call parsing (`score.py`).
  2. Accept case-insensitive `get_exchange_rate` as equivalent.
- **Resolution:** `score.py` checks exact tool spelling `get_exchange_Rate` in `every_call_parses` per the literal specification in D3, and prompts explicitly name "Aave", "Uniswap", or "Uniswap V2 router" so spender selection is unambiguous.
- **Affected cases:** `low-07`, `low-08`, `low-09`, `low-10`, `low-15`, `low-16`, `low-20`, `high-02`, `high-06`, `high-08`, `high-12`, `high-15`, `high-19`, `high-20`.

---

## Issue 6: Free-form text inside `ask_user("...")` and question-based `websearch("...", ...)`

- **Where:**
  - `prompts/one_model.txt` Rule D2 & D3: `ask_user("question")` and `websearch(source, type)` allow a quoted sentence that may include `<name_i>`, `<number_i>`, `<url_i>`, `<currency_i>`, `<amount_i>`, or `<output_k>` (as in Example 6: `ask_user("The price is <output_1>. Approve <amount_1> <currency_1> for Aave?")`).
- **Options:**
  1. Require exact character-for-character string equality on the English question text.
  2. Match `ask_user("...")` and question-based `websearch("...", type)` structurally by requiring a valid quoted string whose embedded placeholders (`<output_k>` after renumbering, `<currency_i>`, `<amount_i>`, `<number_i>`, `<name_i>`, `<url_i>`) match the reference node's placeholder set (and no invalid placeholders appear).
- **Resolution:** Option 2 is used for graph matching in `score.py` so valid phrasing differences in natural-language questions do not cause false negatives, while exact placeholder usage and quote syntax are strictly checked.
- **Affected cases:** `low-10`, `low-16`, `low-18`, `high-09`, `high-13`, `high-16`, `protocol-05`.
