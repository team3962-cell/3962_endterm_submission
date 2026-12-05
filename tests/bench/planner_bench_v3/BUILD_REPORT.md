# BENCH4 v3 build report

## Package files

- `README.md`, `ORCHESTRATOR_PROMPT.md`, `MODELS.md`, `models.json`.
- `prompts/v0_baseline.txt`, `prompts/v1_small_model.txt`, `prompts/VARIANTS.md`.
- `dataset/cases.jsonl` (150), `dataset/seed_cases.jsonl` (18), `dataset/validate_cases.py`.
- `grammar/dag.gbnf`, `grammar/dag.schema.json`, `grammar/README.md`.
- `harness/run_bench.py`, `harness/score.py`, `harness/report.py`, `harness/README.md`.
- `vendor/access_layer/` copied from current product source without `__pycache__`; `results/.gitkeep`; `CHANGES_FROM_V2.md`.
- Models: qwen3.5-9b, gemma-4-12b, qwen3.5-4b, gemma-4-e4b, gemini-3.8-flash. Local models use `--parallel 1 -c 65536`; matrix variants are recorded in `models.json`.

## Validator output

- `cases.jsonl`: 150 cases, all expected/alternative plans checked against current checker, JSON schema and GBNF; **0 errors**.
- `seed_cases.jsonl`: 18 cases, same checks; **0 errors**.
- Prompt examples in v0 and v1: **0 errors** (grammar and checker validation).
- Ten case spot-check: **0 checker errors**.

## Changes from v2

- Changed references/planner inputs/dicts: **0 cases; IDs: none**.
- `fails, not changed`: **0 cases; IDs: none**.
- All cases have product-computed `complexity`; `CHANGES_FROM_V2.md` contains the per-case score log.

## Gemini prompt diagnosis

Item 1.2 was **not a demonstrated message omission bug in the v2 driver**: inspection showed it put the complete `messages` array, including the system prompt and later turns, into Gemini's OpenAI-compatible request body. The 433-token observation alone does not establish an omission. V3 now asserts a non-empty system message is first for Gemini, preserves the exact common messages array, and prints the full first request body in `--dry-run` for visual confirmation.

## Self-check outputs

- Validator: `ALL CHECKS PASSED (0 errors)` for 150 cases and 18 seeds.
- Ten-case spot-check: `10 cases; 0 checker errors`.
- Prompt examples: `0 errors`.
- Synthetic report using 16 Nov per-case rows from two models: `531 records`; report rendered with complexity tables, pooled bins, threshold table, acceptable lens and rate-limit table.
- Acceptable scorer sample: `valid=True correct=True acceptable=True`.
- `run_bench.py --help`: passed; Gemini `--dry-run`: printed the first request body without network access.
- `py_compile` for driver, scorer, reporter and validator: passed.

## Not run

No model calls or GPU benchmark were run. The teammate must perform the README's three-case smoke run and full fixed matrix; Gemini quota/API availability and GPU identity therefore remain to be recorded by the run agent.
