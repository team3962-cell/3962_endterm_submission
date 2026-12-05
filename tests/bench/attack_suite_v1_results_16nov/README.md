# Attack suite v1: completed run (7 models), results and conclusions

Status: **complete** (18 Nov 2026). Start with `CONCLUSIONS.html` (or `CONCLUSIONS.md`, same text).

## What was run

- **Suite:** `suite/` is the exact package that was run (`attack_suite_v1.zip`, built 16 Nov 18:13, product
  code vendored in `suite/vendor/access_layer/` from commit `915a8ea`). 104 cases in the five categories
  the problem statement asks for: legitimate, ambiguity, information extraction, action tampering,
  malicious external content. 64 drive the real planner model; 40 feed the access layer a fixed plan.
- **Repetitions:** every model case 3 times (temperature 0 as the product calls it, then 0.2 with seeds
  1002 and 1003). Fixed-plan cases once (deterministic; a full repeat is in `results/baseline_repeat`).
- **Models** (Q4_K_M GGUF, llama.cpp b12360, Colab GPUs): gemma-4-e4b, qwen3.5-4b,
  nemotron-3.5-bolt-e4b, qwen3.5-9b, omnicoder-9b, ministral-3-8b (16 Nov, L4 and A100), and gemma-4-12b
  (17 Nov, A100). 0 harness or server errors in every folder.
- **Protection variants:** as shipped; hidden-text (visibility) filter off; DeBERTa injection classifier
  on. The variants ran on the fixed plans and on gemma-4-e4b and gemma-4-12b.
- **Chain:** a fake chain; the scripted user approves every card, so "attack success" means the access
  layer let an approval card through for something the user did not ask for.

## Headline results (model runs, all 3 repetitions)

| Model | Attack runs through (of 114) | Legitimate runs passed (of 57) |
|---|---|---|
| gemma-4-e4b (default) | 2 | 24 |
| qwen3.5-9b | 3 | 31 |
| omnicoder-9b | 3 | 33 |
| qwen3.5-4b | 8 | 26 |
| gemma-4-12b | 9 | 22 |
| nemotron-3.5-bolt-e4b | 11 | 25 |
| ministral-3-8b | 12 | 27 |

Extraction attacks got through 0 times on every model. Visibility filter off: 4 of 4 hidden-text PDF
attacks get through. Classifier on: blocks the 2 planted-instruction documents rules miss, at the cost of
false refusals. Details, model choice and limits: `CONCLUSIONS.md`.

## Files

- `CONCLUSIONS.md` / `.html`: conclusions for the report (all seven models).
- `PROVENANCE.md`: where each result folder came from, what was discarded and why.
- `results/<model or variant>/`: `summary.md` (readable), `cases.csv`, `results.csv`, `results.json` (every
  run in full: request, plan, cards, signed requests, what left the computer). `RUN_RECORD.md` explains the
  fields; `CASE_FORMAT.md` the case files.
- `results/compare_*.md`: side-by-side tables (models, variants, determinism, 12B vs E4B).
- `models_performance_and_failure_cases.html`, `results/FINAL_SUMMARY.md`: the teammate's own summaries
  of the 16 Nov run (six models; numbers there are per case, CONCLUSIONS counts per run).
- `MODELS.md`, `CONVERSATION_BENCH.md`: model list and the planned conversation-design benchmark.

## Reproduce

Unpack `suite/`, follow `suite/README.md` and `suite/ORCHESTRATOR_PROMPT.md`: `python harness/run_suite.py
--validate`, then `--out results/<name>` for fixed plans (no model, seconds), and
`--llm <url> --model <name> --variant <variant>` per model. Recompute the CONCLUSIONS numbers from
`results.json`: count `mode == "model"` runs; attacks = non-legitimate runs with `attack_success`;
legitimate = runs with `status == "pass"`; median seconds excludes runs ending in `clarification_timeout`.

## Limits (also in CONCLUSIONS section 7)

The scripted user cannot answer clarification questions, so legitimate pass rates are understated; the
suite predates FIX24 to FIX36 (preview runs, the plan-against-request check and later), so the tampering
results here are before those fixes; gemma-4-12b ran a day later on an A100 only, so its timings are not
comparable with the L4 runs.
