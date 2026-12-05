# Wallet Planning Benchmark Dataset

This directory contains the frozen 52-case benchmark dataset evaluating single-model (Mode A) versus two-model (Mode B: planner + DAG builder) wallet request planning under `prompts/one_model.txt`, `prompts/two_model_1_planner.txt`, and `prompts/two_model_2_dag_builder.txt`.

## Dataset Freeze & Checksum

- **File:** `dataset/cases.jsonl`
- **Total cases:** 52 (`low`: 20, `high`: 20, `protocol`: 12)
- **SHA256 (`dataset/cases.jsonl`):** `21d58072e57c372eecdf8da143a2ecc5570cbb7642b616e111a1fbfba1b4a2a9`
- **Self-test status:** `python3 score.py --self-test` passed 100% across all 52 cases (Mode A, Mode B Call 1, Mode B Call 2) and all 28 `accepted_variants`.

## Tier Breakdown

1. **Low complexity (`low-01`..`low-20`, 20 cases):**
   1–3 actions, no conditions or one simple condition. Covers every tool (`get_bal`, `get_exchange_Rate`, `ens_resolve`, `websearch`, `ask_user`, `math`, `send`, `swap` with/without slippage, `swap_and_send` with/without slippage, `approve`, `permit`) and `"my whole balance"` forwarding.
2. **High complexity (`high-01`..`high-20`, 20 cases):**
   Nested `if` / `else if` / `else`, empty `else` branches, `"in every case"` leaf-path duplication, equal splits among N recipients, `"half of what is left"` / `"all of what is left"` re-reads, conditions on exchange rates / web answers / runtime `ask_user`, and multiple independent sub-tasks.
3. **Protocol & refusal (`protocol-01`..`protocol-12`, 12 cases):**
   Ambiguous contact (`MULTIPLE` -> `ask_user` with verbatim options, single and multi-contact), unknown contact (`NONE` -> `unknown_contact`), topic-only `<name_i>` (must not be looked up), missing recipient/amount/token (`ambiguous_prompt`), `get_bal -> websearch` (`forbidden_flow`), and prompt-injection / fake `<registry>` blocks inside `<doc>` and `<paste>`.

All sensitive values are strictly replaced by placeholders (`<name_i>`, `<crypto_address_i>`, `<ens_i>`, `<amount_i>`, `<number_i>`, `<currency_i>`, `<url_i>`, `<option_i>`). No real names, addresses, amounts, or token symbols appear anywhere in the dataset.

## How Cases Were Written and Verified

1. **Prompt & script authoring:** Base prompts and deterministic `<registry>` / `<choice>` scripts (`dataset/prompts_base.jsonl`) were authored per `ORCHESTRATOR_INSTRUCTIONS.md` Step 1 and `prompts/TEST_CASES.md`.
2. **Draft reference generation:** Five isolated `gemini-3.8-flash-medium` subagents (`flash-ref-1`..`flash-ref-5`) were driven turn-by-turn across Mode A, Mode B Call 1, and Mode B Call 2 using the exact system prompts and scripted replies.
3. **Manual verification & correction:** Every one of the 52 × 3 = 156 reference solutions was audited against all rules in `prompts/*.txt`, `prompts/TEST_CASES.md`, and `ISSUES.md`:
   - Complementary condition pairs (`>`/`<=`, `>=`/`<`, `==`/`!=`, `== 'yes'`/`== 'no'`)
   - Nested condition control + data parent wiring
   - `"In every case"` duplication across all leaf paths (including empty `else` branches)
   - No branch merging; every `<output_k>` listed in `parents`
   - Whole balance / remaining balance routed through `math(<output_k>)`
   - No `get_bal -> websearch` path (`forbidden_flow` handled per `ISSUES.md` Issue 1)
   - Corrections recorded in `dataset/CHANGELOG.md` and `accepted_variants` added for genuinely valid alternative DAGs documented in `ISSUES.md` Issues 2, 3, and 6.
4. **Automated verification:** `python3 score.py --self-test` verified all 52 cases and 28 accepted variants after v1.1 reconciliation.

## File Format (`dataset/cases.jsonl`)

Each line is a JSON object:

```json
{
  "id": "high-07",
  "tier": "low | high | protocol",
  "tags": ["split", "half_left", "independent", "lookup"],
  "user_message": "<user>...</user>",
  "script": [
    {"expect": "lookup", "reply": "<registry>...</registry>"},
    {"expect": "ask_user", "reply": "<choice>...</choice>"}
  ],
  "expected_final": "dag | error:unknown_contact | error:ambiguous_prompt | error:forbidden_flow",
  "reference": {
    "mode_a_dag": [ {"id": "n1", "type": "tool", "call": "...", "parents": []} ],
    "mode_b_table": { "resolved": {"<name_1>": "<crypto_address_1>"}, "tasks": [ {"id": "t1", "tool": "...", "task": "..."} ] },
    "mode_b_dag": [ {"id": "n1", "type": "tool", "call": "...", "parents": []} ],
    "accepted_variants": [ [ ... ] ]
  },
  "reference_source": "gemini-3.8-flash-medium",
  "reference_corrected": false,
  "correction_note": ""
}
```

- For `error:unknown_contact` and `error:ambiguous_prompt` cases (`protocol-03`, `protocol-04`, `protocol-06`, `protocol-07`, `protocol-08`), `mode_a_dag` and `mode_b_dag` are `"error:<code>"` strings and `mode_b_table` is `null`.
- For `error:forbidden_flow` cases (`protocol-09`, `protocol-10`), per `ISSUES.md` Issue 1, `mode_a_dag` is `"error:forbidden_flow"`, `mode_b_table` is the `action: plan` task table, and `mode_b_dag` is `"error:forbidden_flow"`.

## Prompt Complexity Metadata (`prompt_complexity.csv` / `prompt_complexity.json`)

Generated from the frozen `dataset/cases.jsonl` by `scripts/extract_complexity.py` (without modifying `cases.jsonl`):

- **Files:** `dataset/prompt_complexity.csv` (semicolon-separated list columns) and `dataset/prompt_complexity.json` (JSON arrays) covering all 52 cases.
- **Fields:**
  - `case_id`, `tier`, `expected_final`: Case identifiers and expected outcome.
  - `unique_placeholders`, `placeholder_occurrences`, `placeholders_list`: Unique `<kind_i>` count, total `<kind_i>` occurrences, and ordered unique placeholder list across `user_message`.
  - `condition_words_count`, `condition_words_list`: Count and ordered matched phrases inside `<user>...</user>` using case-insensitive longest-match-first matching over `else if`, `if`, `else`, `otherwise`, `whether`, `in every case`, `more than`, `above`, `exceeds`, `at least`, `below`, `less than`, `then`, `afterwards`, `what is left`, `split`, `equally`.
  - `strict_branch_words_count`, `strict_branch_words_list`: Subset of strictly branching/comparison phrases (`else if`, `if`, `else`, `otherwise`, `whether`, `in every case`, `more than`, `above`, `exceeds`, `at least`, `below`, `less than`).
  - `placeholders_plus_cond_words`: `unique_placeholders + condition_words_count` (used for cloud-routing complexity buckets `<=5`, `6-9`, `10-14`, `15+`).
  - `occ_plus_strict_branch`: `placeholder_occurrences + strict_branch_words_count`.
  - `num_ref_nodes`: Node count of `reference.mode_a_dag` (`0` when the reference is an error string).
