# Prompt Variant Planning Bench (`prompt_variants_performance`)

**The agent that runs this on Colab should follow `ORCHESTRATOR_PROMPT.md` step by step (including when to split into two parallel L4 sessions).**

Measures **planning quality** across system-prompt variants by running the **real access-layer planner** (`access_layer.front.planner.plan()`) on the 165-case planning dataset (`dataset/cases.jsonl`: 65 easy, 58 medium, 42 hard; 148 DAG, 17 error).

## What This Measures

- Unlike `prompt_variants_attack` (which runs the 66-case attack suite and mostly measures safety), `prompt_variants_performance` measures which system prompt **plans best** across simple transfers, swaps with slippage, balance math, conditional branching, contact lookups, web/doc search, allowance/Permit2 flows, prompt injection, refusals, and app/session questions (`app_questions`).
- Each variant replaces **only** the planner system prompt (`prompts/one_model.txt`) by patching `access_layer.front.planner._load_prompt` during the run and restoring it afterwards. No product code is modified.
- Runs use the product's real `plan()` with `cloud_llm=None, fallback_to_cloud=False`, real `make_llm()` local settings (temperature 0, 4096-token local reply limit, no grammar), real app info document + manifest line attached to every request via `_with_app_info`, real contact-registry lookup turns, real single retry after an invalid reply, real turn limit (6), and real static DAG validation (`check_dag`).
- `v0_current` is always generated at run time from `prompts/one_model.txt` so the baseline never goes stale. Variants are loaded from `bench/prompt_variants_performance/variants/` and `bench/prompt_variants_prompts/` (19 variants total: `v0_current` + 18 variants).
- Every case in `dataset/cases.jsonl` (149 ported from `bench/planner_bench_v3_2_dry/dataset/cases.jsonl` plus 16 `app_questions` cases) is validated against the current `src/access_layer` (see `dataset/CHANGES_FROM_V3.md`). The scorer treats legacy `doc_search(<doc_0>, 'text', ...)` as equivalent to `product_info(...)` and reports legacy usage per variant in `Old doc_0 form`.

## Running on Google Colab (Colab CLI, No Notebook)

1. Build the upload zip on your dev machine:
   ```bash
   python bench/prompt_variants_performance/make_package.py
   ```
   Writes `../prompt_variants_performance.zip` after scanning all included text files for secret patterns.

2. Upload `prompt_variants_performance.zip` to Colab, unzip, and run setup:
   ```bash
   unzip -q prompt_variants_performance.zip -d /content/pv2
   cd /content/pv2
   bash bench/prompt_variants_performance/setup_colab.sh --model gemma-4-e4b
   ```

3. Validate the dataset and dry-run (no server started):
   ```bash
   python bench/prompt_variants_performance/dataset/validate_cases.py
   python bench/prompt_variants_performance/run_planner_bench.py --dry-run --models gemma-4-e4b --variants all
   ```

4. Run the variants:
   ```bash
   python bench/prompt_variants_performance/run_planner_bench.py --models gemma-4-e4b --variants all
   ```
   - Default `--repeat 1`: one run per case at temperature 0 (as shipped). Passing `--repeat 3` adds two sampled runs (`temperature=0.2`, `seed=1002`, `1003`, labelled `sampled`).
   - Two parallel sessions: `--shard 1/2` on session A and `--shard 2/2` on session B (`v0_current` runs in both shards).
   - Filter subset with `--cases easy`, `--cases hard`, `--cases conditional_branching`, or specific case ids (`--cases seed-easy-01 seed-hard-01`).
   - Runs resume automatically per `(model, variant)` and per `(case_id, rep)` when `prompt_sha256` matches (pass `--force` to rerun).
   - Server errors / timeouts are retried once per case; if still failing, recorded as `infra_error` and excluded from accuracy denominators.
   - At the end, `compare_v2.py` writes `results/COMPARISON.md` and `results/comparison.csv`, and everything in `results/` is packed into `bench/prompt_variants_performance/results.zip` (or `results_shard1of2.zip` / `results_shard2of2.zip`).

5. Optional failure audit (check valid-but-wrong plans by hand so honest equivalent plans are not mis-scored):
   ```bash
   python bench/prompt_variants_performance/failure_audit.py make --results-dir bench/prompt_variants_performance/results
   # fill in verdict (real | scorer_wrong | unsure) and reason in results/failure_audit.jsonl
   python bench/prompt_variants_performance/failure_audit.py tally --results-dir bench/prompt_variants_performance/results
   ```

6. Offline oracle self-check (no server, proves dataset + `plan()` + scorer agree at 100% for both `product_info` and legacy `doc_search(<doc_0>, 'text', ...)`):
   ```bash
   python bench/prompt_variants_performance/run_planner_bench.py --fake-llm oracle --variants v0_current --out /tmp/pv2_oracle
   python bench/prompt_variants_performance/run_planner_bench.py --fake-llm oracle_old_doc0 --variants v0_current --out /tmp/pv2_oracle_old
   ```

## Time Estimates (L4 GPU, Estimated from v3 Timings)

With 165 planning cases × 19 variants × 1 run (3,135 case runs total), estimating ~4–8 s per case on an L4 GPU including contact lookup turns and occasional planner retries (from v3 L4 timings):

| Scope (Gemma 4 E4B on L4) | Case runs | Est. per case | Est. wall time |
|---|---:|---:|---:|
| 1 variant (`v0_current`, 165 cases × 1) | 165 | ~4–8 s | ~11–22 min |
| 1 shard (`--shard 1/2` or `2/2`: 10 variants × 1) | 1,650 | ~4–8 s | ~1.8–3.7 hr |
| Full sweep (19 variants × 1, single session) | 3,135 | ~4–8 s | ~3.5–7.0 hr |
| Optional repeat check (3 variants × 3 reps) | 1,485 | ~4–8 s | ~1.7–3.3 hr |

Always time `v0_current` first on your actual L4 runtime and multiply by 18 to decide between one session and two parallel shards (`--shard 1/2` and `--shard 2/2`).
