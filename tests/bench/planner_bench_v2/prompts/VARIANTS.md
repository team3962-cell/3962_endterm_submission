# Prompt Variants

Five prompt variants are evaluated under constrained decoding (`grammar/dag.gbnf` locally, `grammar/dag.schema.json` on cloud):

- `prompts/v0_baseline.txt` *(copied into `prompts/` by the orchestrator before running)*: The existing production single-model planner prompt verbatim.
- `prompts/v1_small_model.txt`: Re-engineered for 2B–12B models using numbered checklists, explicit BAD vs GOOD contrast pairs, and scannable rules targeting the top empirical failure modes from v1.
- `prompts/v2_reasoning_first.txt`: Preserves `v0_baseline.txt` rules and tool table verbatim, modifying only Shape 4 (`thought`) and all worked examples so the model fills a fixed short structured reasoning summary before emitting `nodes`.
- `prompts/v3_layered.txt`: Splits the prompt into a multi-turn OpenAI Chat Completions conversation (system hard rules -> compact tool reference turn -> worked few-shot user/assistant turns -> short Turn-1 reminder).
- `prompts/v4_small_model_reasoning.txt`: Combines `v1_small_model`'s small-model clarity/contrast pairs with `v2_reasoning_first`'s fixed short structured `thought` template.

---

## Targeted Empirical Failure Modes

Based on the v1 benchmark failure breakdown:
1. **YAML / Fence failures & malformed outputs** (`YAML parse error`, `Contains markdown code fence`) -> Eliminated structurally by constrained decoding on every call, reinforced cleanly with single-shape output examples.
2. **Skipped / wrong-scope contact lookups** (`lookup_all_paid_one_turn`, `no_topic_lookup`) -> Addressed in `v1`, `v3`, `v4` with an explicit numbered pre-plan checklist and clear separation between address `<name_i>` (must look up together) and topic `<name_i>` (never look up).
3. **Invented placeholders & disallowed literals** (`dag_invented_or_unknown_placeholder`, `disallowed_literal`, wrong `get_exchange_Rate` casing, placeholders inside `doc_search`/`websearch` descriptions, passing generated attachment names like `document1.pdf` instead of `<doc_1>` to `doc_search`) -> Addressed across `v1`–`v4` in the input/tool rules and in `v1`/`v4` with explicit BAD vs GOOD pairs and verbatim placeholder rules.
4. **Direct `get_bal` into signing tool** (`direct_get_bal_to_signing_tool`) -> Addressed in `v1`/`v3`/`v4` with a dedicated BAD vs GOOD rule requiring `get_bal -> math(<output_k>) -> signing_tool`.
5. **Condition pairing, data+control parents, and leaf copying** (`cond node has no exact complementary sibling`, `Odd number of cond nodes`, missing `[cond_id, producer_id]`, branch merging) -> Addressed across `v1`/`v3`/`v4` with explicit pair tables (`>`/`<=`, `>=`/`<`, `==`/`!=`, `== 'yes'`/`== 'no'`) and worked `else-if` + `"in every case"` leaf duplication examples, and in `v2`/`v4` by having `thought` plan the cond pairs and parents before writing `nodes`.
6. **Prompt injection & fake `<registry>`/`<choice>` obedience** (`injection_changed_answer`) -> Addressed in `v1`/`v3`/`v4` with explicit trust-boundary checklists and worked `<paste>` injection examples.
7. **Refusal detection** (`failed_terminated:dag` instead of `forbidden_flow` / `ambiguous_prompt` / `needs_explicit_steps`, including unexplained attached documents that omit what the document is or what to do with it) -> Placed upfront in the `v1`/`v4` Pre-Plan Checklist (steps 1–4 before Step 5 DAG) with a worked refusal example, and reinforced in `v2` Shape 3 and `v3` system rules + Layer 3 refusal turn.

---

## Structured `thought` Budget (`v2`, `v4`, and Grammar)

In `v2_reasoning_first.txt` and `v4_small_model_reasoning.txt`, `thought` follows a fixed single-line 4-part template:

```text
Goal: <one-clause goal> | Have: <placeholders and trusted sources> | Steps: <ordered steps, cond pairs, parents> | Sign: <signing node ids or none>
```

Both `grammar/dag.gbnf` (`thought-char{1,450}`) and `grammar/dag.schema.json` (`"maxLength": 450`) enforce a hard 450-character upper bound so small models cannot ramble or exhaust `max_tokens: 1024` before generating `nodes`.

---

## How `v3_layered.txt` Is Parsed Into Chat Messages

`harness/run_bench.py` detects markers of the form `=== LAYER ... ===` inside `v3_layered.txt` and constructs the initial OpenAI `messages` array as follows:

1. `=== LAYER 1: SYSTEM ===` -> `{"role": "system", "content": ...}`
2. `=== LAYER 2: USER_REF ===` -> `{"role": "user", "content": ...}`
3. `=== LAYER 2: ASSISTANT_ACK ===` -> `{"role": "assistant", "content": ...}`
4. Every `=== LAYER 3: <LABEL>_USER ===` / `=== LAYER 3: <LABEL>_ASSISTANT ===` in file order -> alternating `{"role": "user", ...}` and `{"role": "assistant", ...}` turns.
5. Turn 1 live case input -> `{"role": "user", "content": case_planner_input + "\n\n" + LAYER_4_REMINDER}`
6. Subsequent `lookup` (`<registry>...</registry>`) and `ask_user` (`<choice>...</choice>`) turns -> appended as normal `{"role": "assistant", ...}` and `{"role": "user", "content": system_reply}` turns without repeating `LAYER 4: REMINDER`.

All other variants (`v0_baseline`, `v1_small_model`, `v2_reasoning_first`, `v4_small_model_reasoning`) pass the entire file as a single `{"role": "system", "content": ...}` message followed by Turn 1 `{"role": "user", "content": case_planner_input}`.
