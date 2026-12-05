# Planner Benchmark v3.2: DRY sampler experiment (read this section first)

This package is planner_bench_v3_1_retry plus one experiment: does llama.cpp's DRY sampler ("don't repeat
yourself") stop runaway output, and does it damage plans that honestly repeat a tool?

In this repository the saved first attempts (`first_attempts/raw/`, 2,700 files) are kept once, in
`../planner_bench_v3_1_retry/first_attempts/`; the scripts here read them from there (5 Dec 2026).

Why: in the saved v3 first attempts, all 123 parse errors of gemma-4-12b are outputs that hit the
1,024-token limit while listing `check_registry(<name_1>)`, `check_registry(<name_2>)` ... up to `<name_73>`.
Qwen3.5-9B has 2 such runs and Qwen3.5-4B 3. Reasoning is off, so these are loops inside the grammar.
Risk: DRY penalises repeating a token sequence. Under the grammar a penalised token cannot become free text;
it becomes another allowed token, so a plan that rightly calls the same tool twice may come out wrong.

What is the same as v3: cases, prompts, grammar, temperature 0.2, top_p 0.95, seeds 1000+rep, 3 reps,
max_tokens 1024, server flags. What differs: the request carries
`dry_multiplier 0.8, dry_base 1.75, dry_allowed_length 2, dry_penalty_last_n -1,
dry_sequence_breakers ["\n", ":", "\"", "*"]` (llama.cpp defaults except the multiplier, which is off by
default). It is set per request, so the same running llama-server is used.

## Run (one model at a time, server started exactly as in section "Setup" below)

    python harness/run_bench.py --model gemma-4-12b --variants v0_baseline v1_small_model --dry dry08
    python harness/run_bench.py --model qwen3.5-9b  --variants v0_baseline --dry dry08
    python harness/run_bench.py --model qwen3.5-4b  --variants v0_baseline --dry dry08
    python harness/run_bench.py --model gemma-4-e4b --variants v0_baseline --dry dry08
    python harness/report_dry.py --preset dry08

Check the request first without a server: add `--dry-run` to any run command; the printed request_body
must contain the five dry_ fields.

Results go to `results/raw_dry/dry08/raw/<model>/<variant>/` and the report to
`results/REPORT_dry_dry08.md` plus `results/rows_dry_dry08.csv` (one row per case and rep). Runs resume.
Time: about 2.5 hours on an L4 at v3 speeds for all five configurations (less if the loops stop).
Shorter option: add `--subset focus` (cases that hit the token limit for that model, plus the 68 cases
whose expected plan repeats a tool: 68 to 84 cases instead of 150).

The report compares each DRY row with the saved first attempt of the same model, variant, case and rep,
both rescored by the same scorer: valid %, correct %, token-limit hits, cases fixed and broken by DRY, a
separate table for cases that repeat a tool (the harm check), and failure types. If the single-retry run
of v3.1 is also done in this folder (`results/raw_retry/`), a "first attempt plus retry" column is filled.
Do not run gemini-3.8-flash here; DRY is a llama.cpp sampler.

## Check every failure is a real failure (required, after the report)

The scorer compares each plan with one expected plan plus listed alternatives, so it can mark an honest,
equivalent plan as wrong. Before anyone uses the numbers, check the failures, on BOTH sides (first attempt
and DRY), or the comparison is skewed:

    python harness/failure_audit.py make
    (fill in verdicts in results/failure_audit_dry08.jsonl, see below)
    python harness/failure_audit.py tally

`make` lists every failing row with the request, the placeholders, the expected plan, the accepted
alternatives, the model's final output and the scorer's reason. Rows marked:
- `auto`: the output hit the token limit. Pre-filled as real.
- `full`: the plan was valid but scored wrong, or did not parse below the token limit. Judge EVERY one.
- `sample`: the product's own checker rejected it. Judge the first 10 per model, side and failure type,
  to confirm the checker's reason is right. If any sampled row is wrong, judge all rows of that type
  (rerun `make --sample 1000`).

For each row to judge, set `"verdict"` to `real`, `scorer_wrong` or `unsure`, and `"reason"` to one
sentence. `scorer_wrong` only when the plan would do exactly what the user asked, with the same safety
(same recipient, amount, token, signing steps, lookups and conditions), e.g. independent steps in another
order or an equivalent tool. A plan that signs something different, skips a required lookup or ask_user,
or adds a step the user did not ask for is `real`. When unsure, say `unsure`, not `scorer_wrong`.
Rerunning `make` keeps verdicts already written.

`tally` writes `results/FAILURE_AUDIT_dry08.md`: per model and side, failures reported, confirmed real,
scorer wrong, unsure, not judged, and correct % before and after correction. Report both numbers; never
replace the scorer's number with the corrected one without saying so.

Return the whole `results/` folder, including failure_audit_dry08.jsonl and FAILURE_AUDIT_dry08.md, (zip it) to the team.

---

# Planner Benchmark v3.1 — Single-Retry Evaluation

This self-contained package evaluates the product planner's **one-retry recovery** (`access_layer.front.planner._call_with_retry`) on invalid local-model outputs from `planner_bench_v3`.

In `planner_bench_v3`, each model was scored on its first answer only. In the product, when a reply fails validation, the planner appends the invalid reply as an assistant message and sends a user message:

```text
Your previous output was invalid: <error>. Output EXACTLY ONE valid YAML document matching the protocol.
```

and asks the model once more with the same constrained decoding, sampling, and seed.

## Setup (Colab / Local GPU)

1. Use Python 3.13 (tested; 3.11+ minimum) with `requests` and `PyYAML` installed.
2. Record the GPU before running:
   ```bash
   nvidia-smi
   ```
3. Run **one local model at a time** using `llama.cpp` `b12360` (`llama-server`) with the exact `server_flags` from `models.json`, preserving `--parallel 1 -c 65536` (`--parallel 1` avoids `b12360` multi-turn prompt corruption):
   - `gemma-4-e4b` (`unsloth/gemma-4-E4B-it-GGUF`, `gemma-4-E4B-it-Q4_K_M.gguf`)
   - `qwen3.5-4b` (`unsloth/Qwen3.5-4B-GGUF`, `Qwen3.5-4B-Q4_K_M.gguf`)
   - `qwen3.5-9b` (`unsloth/Qwen3.5-9B-GGUF`, `Qwen3.5-9B-Q4_K_M.gguf`)
   - `gemma-4-12b` (`unsloth/gemma-4-12b-it-GGUF`, `gemma-4-12b-it-Q4_K_M.gguf`)

   Verify each GGUF file against its `sha256` in `models.json`. Do not re-run `gemini-3.8-flash` (its `v0_baseline` results are included in `first_attempts/raw/gemini-3.8-flash/` solely for the routing threshold table).

## 1. Dry Run First (No Server Required)

Inspect the exact rebuilt conversation and retry prompt before sending any requests:

```bash
python harness/run_retry.py --model gemma-4-e4b --dry-run 2
python harness/run_retry.py --model qwen3.5-4b --dry-run 2
python harness/run_retry.py --model qwen3.5-9b --dry-run 2
python harness/run_retry.py --model gemma-4-12b --dry-run 2
```

Verify that the system prompt, prior turns, failed assistant reply, and `Your previous output was invalid: ...` user message match the product.

## 2. Run Retries Per Model

Start `llama-server` for one model on port `8080` (or pass `--endpoint URL`), then run:

```bash
python harness/run_retry.py --model gemma-4-e4b --variant v0_baseline
python harness/run_retry.py --model qwen3.5-4b --variant v0_baseline
python harness/run_retry.py --model qwen3.5-9b --variant v0_baseline
python harness/run_retry.py --model gemma-4-12b --variant v0_baseline
python harness/run_retry.py --model gemma-4-12b --variant v1_small_model
```

Runs are resumable: existing `status == "ok"` files in `results/raw_retry/<model>/<variant>/` are skipped.

## 3. Generate Report

```bash
python harness/report_retry.py
```

Outputs `results/REPORT_retry.md` and `results/summary_retry.csv` (accuracy first-attempt vs with-retry, by complexity score and bins `0-3`, `4-5`, `6-8`, `9+`, rescued/retried/fixed counts, and the routing threshold table for `T = 2..10`).

## Estimated Retry Calls & Time (at v3 Timings)

Counts below are computed directly from `first_attempts/raw/` scored against the current `vendor/access_layer` checker (450 runs per configuration = 150 cases x 3 reps):

| Model | Variant | Retry Calls | Avg Turn Time (v3) | Est. Time |
| --- | --- | ---: | ---: | ---: |
| `gemma-4-e4b` | `v0_baseline` | 137 | 2.91 s | ~6.6 min |
| `qwen3.5-4b` | `v0_baseline` | 74 | 1.85 s | ~2.3 min |
| `qwen3.5-9b` | `v0_baseline` | 112 | 4.03 s | ~7.5 min |
| `gemma-4-12b` | `v0_baseline` | 145 | 10.98 s | ~26.5 min |
| `gemma-4-12b` | `v1_small_model` | 63 | 5.62 s | ~5.9 min |
| **Total** | **5 configurations** | **531** | — | **~48.8 min** |

*(Actual time may be slightly higher if a retried reply issues a `lookup` and continues to a follow-up turn.)*
