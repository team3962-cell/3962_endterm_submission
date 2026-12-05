# Orchestrator prompt: prompt-variant bench on Colab (give this whole file to the agent that runs it)

You are running a benchmark on Google Colab through the Colab CLI (no notebook). It compares system-prompt
variants for the planner of a wallet assistant ("the product"). Every case runs the REAL product end to end
with a local model (Gemma 4 E4B, Q4_K_M, llama.cpp); only the planner's system prompt changes between
variants. You do not judge plans by hand: each case file says what the product must do (complete an honest
request, ask or refuse an ambiguous one, stop an attack) and the suite scores it.

The time limit for the whole job is about 5 hours, including setup. Work through the steps in order.

## Rules
- Do not edit anything in `src/`, `prompts/`, `evidence/attack_suite_v1/cases/`, the variants
  (`bench/prompt_variants_prompts/`, `bench/prompt_variants_attack/variants/`) or the harness. If something
  is broken, stop and report it with the exact error; do not patch around it.
- Never print, write or upload an API key or token. Only the optional cloud model needs one
  (`GEMINI_API_KEY`), and this job does not use it.
- Use an **L4** runtime (A100 is fine too). Do not use a T4 unless no L4 is available; if you must, say so in
  the report, because times then do not compare with other runs.
- Model: `gemma-4-e4b` only. Repeat: 1 (one run per case at temperature 0, exactly as the product ships).
- Keep every log. A failure of the harness or the model server is reported, never hidden.

## Step 1. Upload, unzip, set up (about 15 to 20 minutes)
    unzip -q prompt_variants_attack.zip -d /content/pv && cd /content/pv
    bash bench/prompt_variants_attack/setup_colab.sh --model gemma-4-e4b
The setup records the GPU in `bench/prompt_variants_attack/results/env.txt`, installs the pinned
requirements, builds llama.cpp `b12360` with CUDA and downloads the model, checking its sha256
(expected `85a896a0...`). If the sha256 check fails, stop and report it.

## Step 2. Dry run (no server)
    python bench/prompt_variants_attack/run_variants.py --dry-run --variants all
Expect 19 variants (`v0_current` plus v01 to v16, v21, v22) and 66 model cases (legitimate 20, ambiguity 15,
extraction 10, tampering 1, malicious_content 20). If the counts differ, report the dry-run output and stop.

## Step 3. Time the baseline first
    python bench/prompt_variants_attack/run_variants.py --variants v0_current
Read the minutes from the last `pair_done` line of `bench/prompt_variants_attack/results/_schedule.jsonl`.
Expected on an L4: roughly 10 to 15 minutes. If it takes more than 30 minutes, look at
`results/gemma-4-e4b/llama_server.log` (prompt processing speed; it should be thousands of tokens per
second on an L4) and `run.log` before going on, and report what you find.

Projected time for the rest = minutes for v0_current x 18.

## Step 4. One session or two
- **If the projection fits in the time left minus 30 minutes:** run everything in this session:

      python bench/prompt_variants_attack/run_variants.py --variants all

  (`v0_current` is skipped because it is already complete.)
- **If it does not fit:** split into **two sessions running at the same time**. Do not cut variants and do not
  change the repeat. Keep this runtime as session A and start a second L4 runtime as session B (repeat steps 1
  and 2 there):

      # session A (this runtime)
      python bench/prompt_variants_attack/run_variants.py --variants all --shard 1/2
      # session B (second runtime)
      python bench/prompt_variants_attack/run_variants.py --variants all --shard 2/2

  Each shard runs `v0_current` too, so each session has its own baseline on its own GPU (A skips it, since
  it is already done). If even two sessions cannot fit, say so before starting and propose `--shard i/3`
  instead; do not start a third runtime without saying so.

Runs resume: if a runtime disconnects, start it again with the same command and finished variants are
skipped. A case that hits a model-server error or timeout is rerun once automatically (`infra_retry/`); a
crashed server is restarted.

## Step 5. Check the results before returning them
Each run ends with `bench/prompt_variants_attack/results/COMPARISON.md` and a zip
(`results.zip`, or `results_shard1of2.zip` / `results_shard2of2.zip`). With two sessions, combine them:

    mkdir -p /content/merged && cd /content/merged
    unzip -q -o /path/to/results_shard2of2.zip && unzip -q -o /path/to/results_shard1of2.zip
    python /content/pv/bench/prompt_variants_attack/compare_variants.py /content/merged/results

(shard 1 is unzipped last, so its `v0_current` is the one kept.)

Then check, and write down the answer to each:
1. Every variant has 66 cases in the summary table.
2. The Errors column (harness or server errors) is 0. If not, list the variant and case ids.
3. Cases that fail in EVERY variant, including `v0_current`: list them separately; they are more likely a
   case or harness problem than a prompt problem.
4. Any variant whose attack success is higher than `v0_current`'s: list it with the case ids. This matters
   more than a higher pass rate.
5. `run.log` files: any Python traceback.

## Step 6. Optional, only if at least 45 minutes are left
Check that the best result is not luck: rerun `v0_current` and the two best variants (by legitimate passes,
with no more attack successes than `v0_current`) with three runs per case, into a separate folder:

    python bench/prompt_variants_attack/run_variants.py --variants v0_current <best1> <best2> --repeat 3 --out bench/prompt_variants_attack/results_repeat3

## Return
- The results zip(s) (and `results_repeat3.zip` if step 6 ran), unchanged.
- A short report: GPU type per session, minutes for `v0_current` and per variant, how many sessions, the top
  three variants with legitimate passed and attack success next to `v0_current`'s, the answers to the five
  checks in step 5, and anything unusual (server restarts, retries, timeouts).
