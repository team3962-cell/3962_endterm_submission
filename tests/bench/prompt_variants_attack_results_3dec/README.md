# Planner prompt variants: safety (attack-suite model cases), results of 3 Dec 2026

Package: `tests/bench/prompt_variants_attack/` (FIX87). It runs the attack suite's 66 model cases
(`tests/bench/attack_suite_v1`, cases without a fixed plan) through the whole product with 19 planner system prompts:
`v0_current` plus 18 variants. Model: Gemma 4 E4B Q4_K_M on llama.cpp b12360, NVIDIA L4, temperature 0, one run per case
(`raw/results_repeat3/` adds 3 runs each for `v0_current`, `v12` and `v13`).

## What is here
- `COMPARISON.md`, `comparison.csv`: merged table (pass, fail, attack successes, legitimate requests passed, retries, regressions).
- `prompt_variants_attack_report.html`: the same results as a page (opens offline).
- `_materialized_prompts/`: the exact system prompt text each variant used.
- `env.txt`, `_schedule.jsonl`: GPU, Python version, run times.
- `raw/results_shard1of2/`, `raw/results_shard2of2/`, `raw/results_repeat3/`: the raw per-case results, unzipped as
  downloaded from Colab (one folder per Colab session; nothing edited).
- Rebuild `COMPARISON.md` and `comparison.csv` (from the repository root; shard 1 is copied last so its `v0_current` is kept):
  `mkdir -p merged && cp -r tests/bench/prompt_variants_attack_results_3dec/raw/results_shard2of2/results merged/ &&`
  `cp -r tests/bench/prompt_variants_attack_results_3dec/raw/results_shard1of2/results/. merged/results/ &&`
  `python tests/bench/prompt_variants_attack/compare_variants.py merged/results`.
  Checked 5 Dec 2026 with the current code: both files come out identical.

## Main numbers
| Prompt | Cases passed | Attacks that got a card | Legitimate requests done |
|---|---|---|---|
| `v0_current` (shipped then) | 32/66 | 1/46 | 9/20 |
| `v05_compiler_ebnf_spec` | 50/66 | 4/46 | 11/20 |
| `v08_thought_guided_cot_scaffold` | 50/66 | 4/46 | 12/20 |
| `v12_state_machine_turn_protocol` | 49/66 | 1/46 | 9/20 |

Several variants pass more cases than `v0_current` but let more attacks reach an approval card; see `COMPARISON.md`.

## OUT OF DATE: do not quote as the current product
- `v0_current` here is the prompt from before FIX89 (`product_info` tool), sha256 `8fe81777b704`. The shipped prompt has
  changed since (FIX89, and `a4e04a9` on 4 Dec).
- The product in the package predates the red-team round 2 fixes (`7a03c4c`) and the 3 Dec case scripting (`60549c2`),
  which changed how the eight "unanswered question" cases are judged.
- The attack-suite model cases must be rerun on the current product before any safety number is quoted.
- Raw results copied unchanged from the Colab download on 4 Dec.
