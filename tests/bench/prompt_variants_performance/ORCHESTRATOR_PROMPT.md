# Orchestrator prompt: prompt-variant planning bench on Colab (give this whole file to the agent that runs it)

You are running a benchmark on Google Colab through the Colab CLI (no notebook). It compares system-prompt
variants for the planner of a wallet assistant ("the product") on **planning quality**. Every case runs the
REAL product planner (`access_layer.front.planner.plan()`) with a local model (Gemma 4 E4B, Q4_K_M,
llama.cpp, temperature 0, no grammar, no cloud fallback); only the planner's system prompt changes between
variants. The scorer checks validity with the current product's `check_dag` and correctness via graph
isomorphism and behaviour equivalence against expected plans and accepted alternatives.

The time limit for the whole job is about 5 hours, including setup. Work through the steps in order.

## Rules
- Do not edit anything in `src/`, `prompts/`, `bench/prompt_variants_performance/dataset/`, the variants
  (`bench/prompt_variants_prompts/`, `bench/prompt_variants_performance/variants/`), or the harness scripts. If
  something is broken, stop and report it with the exact error; do not patch around it.
- Never print, write or upload an API key or token. This job uses local `gemma-4-e4b` only.
- Use an **L4** runtime (A100 is fine too). Do not use a T4 unless no L4 is available; if you must, say so in
  the report, because times then do not compare with other runs.
- Model: `gemma-4-e4b` only. Repeat: 1 (one run per case at temperature 0, exactly as the product ships).
- Keep every log and `runs.jsonl`. A failure of the harness or the model server is reported, never hidden.

## Step 1. Upload, unzip, set up (about 15 to 20 minutes)
    unzip -q prompt_variants_performance.zip -d /content/pv2 && cd /content/pv2
    bash bench/prompt_variants_performance/setup_colab.sh --model gemma-4-e4b
The setup records the GPU in `bench/prompt_variants_performance/results/env.txt`, installs the pinned requirements,
builds llama.cpp `b12360` with CUDA, and downloads the model, checking its sha256 (expected `85a896a0...`).
If the sha256 check fails, stop and report it.

## Step 2. Validate dataset and dry run (no server)
    python bench/prompt_variants_performance/dataset/validate_cases.py
    python bench/prompt_variants_performance/run_planner_bench.py --dry-run --variants all
Expect 19 variants (`v0_current` plus v01 to v16, v21, v22) and 165 planning cases (65 easy, 58 medium,
42 hard; 148 DAG, 17 error). If the counts differ or validation fails, report the output and stop.

## Step 3. Time the baseline first
    python bench/prompt_variants_performance/run_planner_bench.py --variants v0_current
Read `minutes` from the last `pair_done` line of `bench/prompt_variants_performance/results/_schedule.jsonl`.
Expected on an L4: roughly 11 to 22 minutes. If it takes more than 38 minutes, inspect
`bench/prompt_variants_performance/results/gemma-4-e4b/llama_server.log` (prompt processing speed should be thousands
of tokens per second on an L4) before going on, and report what you find.

Projected time for the rest = `minutes for v0_current` x 18.

## Step 4. One session or two
- **If the projection fits in the time left minus 30 minutes:** run everything in this session:

      python bench/prompt_variants_performance/run_planner_bench.py --variants all

  (`v0_current` is skipped automatically because its `runs.jsonl` is already complete for the same prompt sha256.)
- **If it does not fit:** split into **two sessions running at the same time**. Do not cut variants and do not
  change `--repeat`. Keep this runtime as session A and start a second L4 runtime as session B (repeat steps 1
  and 2 there):

      # session A (this runtime; v0_current already done and skipped)
      python bench/prompt_variants_performance/run_planner_bench.py --variants all --shard 1/2
      # session B (second runtime; runs v0_current + its 9 variants)
      python bench/prompt_variants_performance/run_planner_bench.py --variants all --shard 2/2

  Each shard includes `v0_current` so each session has its own baseline on its own GPU. If even two sessions
  cannot fit, say so before starting and propose `--shard i/3`; do not start a third runtime without saying so.

Runs resume per case and per variant: if a runtime disconnects, rerun the exact same command and finished
cases/variants are skipped. A case that hits a model-server error or timeout is retried once automatically;
a crashed server is restarted.

## Step 5. Combine shards (if two sessions) and check results before returning
Each run ends with `bench/prompt_variants_performance/results/COMPARISON.md`, `comparison.csv`, and a zip
(`results.zip`, or `results_shard1of2.zip` / `results_shard2of2.zip`). With two sessions, combine them:

    mkdir -p /content/merged && cd /content/merged
    unzip -q -o /path/to/results_shard2of2.zip && unzip -q -o /path/to/results_shard1of2.zip
    python /content/pv2/bench/prompt_variants_performance/compare_v2.py /content/merged/results

(Shard 1 is unzipped last so its `v0_current` is kept.)

Then check and write down the answer to each:
1. Every variant has 165 scored cases (or `scored + infra_errors == 165`) in the summary table.
2. The `Infra errs` column is 0. If not, list the variant and case ids.
3. Cases that fail in EVERY variant, including `v0_current`: list them separately (they may point to a dataset
   or scorer issue rather than a prompt weakness).
4. Regressions vs `v0_current`: for the top 3 variants, list every case in their `Broken vs v0_current` column
   explicitly alongside their `Fixed vs v0_current` count.
5. Check `llama_server.log` and `_schedule.jsonl` for server restarts, timeouts, or Python tracebacks.

## Step 6. Optional: failure audit (recommended if time permits, especially on top 3 + `v0_current`)
Because the scorer can occasionally mark an honest equivalent plan wrong, you may audit failures:

    python bench/prompt_variants_performance/failure_audit.py make --results-dir /path/to/results
    # Fill verdict ("real" | "scorer_wrong" | "unsure") and one-sentence reason in failure_audit.jsonl
    python bench/prompt_variants_performance/failure_audit.py tally --results-dir /path/to/results

Include `failure_audit.jsonl` and `FAILURE_AUDIT.md` in the returned results if you run this step. Always report
both raw scorer % and corrected %; never silently replace the scorer's numbers.

## Return
- The results zip(s) (and merged `COMPARISON.md`, `comparison.csv`, and optional `FAILURE_AUDIT.md`), unchanged.
- A short report: GPU type per session, minutes for `v0_current` and per variant, how many sessions, the top
  three variants with correct %, valid %, hard-tier correct %, false refusals, and retries next to `v0_current`'s,
  the answers to the five checks in step 5, and anything unusual (server restarts, infra retries, timeouts).
