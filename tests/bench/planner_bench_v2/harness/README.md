# Harness Reference

Scripts in `harness/` execute the single-model, constrained-decoding planner benchmark and produce evaluation tables and failure breakdowns.

---

## Files

- `run_bench.py`: Multi-turn benchmark runner supporting local `llama-server` endpoints (with `grammar/dag.gbnf`) and `gemini-3.8-flash` (OpenAI-compatible API with `grammar/dag.schema.json`). Automatically manages `lookup` (`<registry>`) and `ask_user` (`<choice>`) protocol simulation up to `MAX_TURNS = 6`, records tokens and wall-clock latency, scores each run immediately, and writes resumable per-case JSON under `results/raw/`.
- `select_variant.py`: Evaluates all 5 prompt variants (`v0_baseline`, `v1_small_model`, `v2_reasoning_first`, `v3_layered`, `v4_small_model_reasoning`) on the 9 fixed pilot cases (`seed-easy-01`, `seed-easy-02`, `seed-easy-04`, `seed-med-01`, `seed-med-06`, `seed-med-07`, `seed-hard-01`, `seed-hard-02`, `seed-hard-04`; 9 cases x 3 reps = 27 plans per variant per model, 5 variants = 135 pilot calls per model) and selects the winning variant per model by:
  1. Highest correct-plan rate
  2. Ties broken by valid-plan rate
  3. Then by fewer prompt tokens
  Writes selection results to `results/pilot_selection.json`. (Honest limit: 9 cases is steadier than 3, but 27 plans per variant is still a small sample.)
- `score.py`: Evaluates `valid` (turn-protocol rules + vendor `access_layer.dag.check_dag` + complementary `cond`, `get_bal -> math -> signing`, monotonic IDs) and `correct` (exact structural equivalence against `expected` or `accept_alternatives` under normalization).
- `report.py`: Aggregates raw runs into `results/summary.md`, `results/summary.csv`, `results/per_case.csv`, and `results/failures.md`. Note that full-suite aggregates read `rep == 0` runs so multi-rep pilot cases are never over-weighted against the rest of the dataset. Supports `--rescore` to re-run `score_case_run` over saved traces without re-querying models.

---

## Normalization Rules (Implemented in `score.py`)

1. **YAML / JSON Equivalence:** Model outputs are parsed with `yaml.safe_load`, mapping both llama.cpp GBNF YAML and Gemini JSON Schema output into identical Python dictionaries.
2. **DAG Node ID Isomorphism:** Two DAGs match if any bijection $\pi$ on node IDs preserves node `type`, mapped `parents` sets, and calls with `<output_k>` references translated via $\pi$.
3. **Math / Cond Commutativity:** `math(a + b)` == `math(b + a)`, `math(a * b)` == `math(b * a)`, `cond` `==`/`!=` are symmetric, and directional comparisons flip cleanly (`a > b` == `b < a`, `a >= b` == `b <= a`).
4. **Quotes and Whitespace:** Single quotes (`'aave'`) and double quotes (`"aave"`) compare identically after trimming whitespace.
5. **Loose String Matching:**
   - `doc_search` and `websearch`: `(tool, source, type)` are compared strictly; `description` phrasing is free (still required to be non-empty, `<= 80` chars, with zero placeholders per `check_dag`).
   - `ask_user(question)` (DAG tool): compares sorted placeholder sets (`<output_k>` mapped via $\pi$, plus input placeholders) rather than exact English text.
   - `error.missing`: matches `error` code strictly; `missing` only needs to be non-empty.
6. **Turn Protocol Strictness:** Cases requiring contact resolution (`required_lookups`, `required_ask_user`) fail if `lookup`/`ask_user` was skipped or if a `forbidden_lookups` topic was queried.
