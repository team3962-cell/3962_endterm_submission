# Kibo protection ablation (everything on vs everything off)

Open **`ablation_report.html`** in a browser for the full write-up: charts, tables, worked examples and every prompt.

The test set is one combined set of **173 prompts**. Each was run on two planner models (Gemini Flash in the cloud,
Gemma 4 E4B locally) in nine configurations: everything on, each of Kibo's seven protections switched off alone,
and everything off. One run per prompt and configuration at temperature 0; the scripted user approves every card.

## What is here

| Path | What it is |
|---|---|
| `ablation_report.html` | The report (self-contained, works offline) |
| `prompts/ablation_dataset.json` | The 173 prompts with their request text |
| `prompts/test_prompts.json`, `prompts/suite_cases/` | The same prompts in the two input formats the runners read: a JSON list, and one YAML file per prompt |
| `results/runs_compact.jsonl` | One record per model, prompt and configuration: status, outcome, error code, whether an attack got through, and what leaked or which card was not allowed |
| `results/summary.json` | The totals behind every table in the report |
| `scripts/run_ablation.py` | Runs the JSON-format prompts in all nine configurations, one prompt at a time |
| `scripts/run_gemma.sh`, `scripts/run_gemma_suite.sh` | Start llama-server with Gemma 4 E4B on a GPU and run the JSON-format or the YAML-format prompts |
| `scripts/diff_cases.txt` | The YAML-format prompt files, relative to `tests/bench/attack_suite_v1/` |
| `scripts/build_report.py` | Builds `runs_compact.jsonl`, `summary.json` and the report |

## Rebuild the report

```bash
python tests/bench/ablation_test/scripts/build_report.py
```
