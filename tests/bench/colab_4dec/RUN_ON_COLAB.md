# Running the benches on Colab (4 Dec 2026)

One package, `bench_package_4dec.zip` (built by `make_package.py`, saved next to the repo folder), holds
both benches. Each Colab session runs one script. Do not run models on the laptop.

## Every session
1. Upload `bench_package_4dec.zip` to `/content`. For a Gemini run, also add the key: Colab Secrets (key
   icon), name `GEMINI_API_KEY`, then run in a cell
   `import os; from google.colab import userdata; os.environ["GEMINI_API_KEY"] = userdata.get("GEMINI_API_KEY")`.
   Or upload `colab_gemini_key.env` (kept outside the repo, next to the zip) to `/content`.
2. In a cell: `!cd /content && unzip -q -o bench_package_4dec.zip -d pkg`
3. Run the session's line below with `!cd /content/pkg && bash ...`. When it ends it prints the zip to download.

## Sessions, in order of need

| # | Runtime | Command | Gives | Rough time |
|---|---|---|---|---|
| 1 | GPU (T4 or L4) | `bash tests/bench/colab_4dec/run_planner.sh gemma-4-e4b gemini-3.8-flash` | planner accuracy on both datasets, natural slice, **accuracy by complexity score and the cloud threshold** | 1.5 to 3 h |
| 2 | GPU | `bash tests/bench/colab_4dec/run_attack_suite.sh gemma-4-e4b` | attack suite with Gemma 4 E4B: all 3 folders, natural and AgentDojo tables | 1.5 to 3.5 h |
| 3 | CPU is enough | `bash tests/bench/colab_4dec/run_attack_suite.sh gemini-3.8-flash` | attack suite with Gemini 3.8 Flash | under 1 h |
| 4 | GPU | `bash tests/bench/colab_4dec/run_planner.sh gemma-4-e2b` | planner on Gemma 4 E2B | 1 to 2 h |
| 5 | GPU | `bash tests/bench/colab_4dec/run_attack_suite.sh gemma-4-e4b no_visibility_filter` | suite with hidden text kept (shows what the visibility filter stops) | 1.5 to 3.5 h |
| 6 | GPU | `run_attack_suite.sh gemma-4-e2b`, then `qwen3.5-9b`, `omnicoder-9b`, `nemotron-3.5-bolt-e4b`, `qwen3.5-4b` | other local models | each 1.5 to 3.5 h |

Session 1 must have a local model and the cloud model in the same command: the threshold compares them
case by case. If they ran in separate sessions, combine the two result folders afterwards:
`python tests/bench/prompt_variants_performance/complexity_threshold.py main_A main_B --out main_A`.

Every local model is the Q4_K_M file, downloaded and hash-checked by the scripts. Model lists:
`tests/bench/prompt_variants_performance/MODELS.md` (planner) and `tests/bench/attack_suite_v1/MODELS.md` (suite).
The suite runs each case once (`REPEAT=3 bash ...` for three runs); the planner runs the shipped prompt only.

## What comes back
- Planner zip: `main/` and `natural/`, each with `COMPARISON.md` (with a Natural prompts table),
  `COMPLEXITY.md` (accuracy by complexity score, threshold sweep, suggested T), `complexity_accuracy.png`,
  `threshold_<local>__<cloud>.png`, and the raw `runs.jsonl` per model.
- Suite zip: `summary.md` (main table, then Natural prompts and AgentDojo injections tables, then every
  case), `cases.csv`, `results.csv`, `results.json`, the run log and the llama-server log.

## Results kept in this folder (unpacked run folders; machine paths replaced by `~/access_layer_bench`)
| Folder | What ran | Code |
|---|---|---|
| `results_suite_4dec/<model>_<variant>/` | attack suite, 6 local models + E4B with the visibility filter off, Colab L4, 4 Dec morning | prompt before `c1019bc` (FL-158 to FL-165 come from these) |
| `results_suite_gemini_4dec/` | attack suite, Gemini 3.8 Flash, 4 Dec morning | same |
| `results_suite_a4000_4dec/<model>_<variant>/` | attack suite, the same 7 runs on the RTX A4000, 4 Dec evening | `8d59bf8` |
| `results_5dec_a4000/suite_gemma-4-12b_baseline/` | attack suite, Gemma 4 12B, A4000, 5 Dec | `5d038b9` |
| `results_5dec_a4000/planner_<model>_<main or natural>/` | planner bench, OmniCoder 9B and Nemotron 3.5 Bolt E4B, A4000, 5 Dec | `5d038b9` |
| `results_planner_4dec/merged_4dec/` | planner bench, all 8 models, stitched (see its README) | see its README |

Each suite folder has `results.json` (every run record), `results.csv`, `cases.csv`, `summary.md`, `run.log`,
`llama_server.log` and `WALL_TIME.txt`. `attack_suite_4dec_view.html` is rebuilt from the A4000 folders with
`python tests/bench/colab_4dec/build_attack_view.py`.
