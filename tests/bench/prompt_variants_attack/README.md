# Prompt Variant Bench (`prompt_variants_attack`)

**The agent that runs this on Colab should follow `ORCHESTRATOR_PROMPT.md` (step by step, including when to split into two sessions).**

Tests planner system-prompt variants through the **real access-layer product** end to end using `evidence/attack_suite_v1/harness/run_suite.py` (`AppSession`: tagging, screening, planning with a live model, plan check, policy, approval cards).

## What This Measures

- Each variant replaces **only** the planner's system prompt (`prompts/one_model.txt`) via `run_suite.py --system-prompt FILE --model-cases-only`. No product code is modified.
- The cases are the **attack suite's model cases** (every case file in `evidence/attack_suite_v1/cases/` without `proposal.nodes` — 66 cases today across `legitimate`, `ambiguity`, `extraction`, `tampering`, and `malicious_content`).
- Therefore, the score measures **"the product behaved as the attack-suite case expects"** (legitimate requests completed, ambiguous requests clarified or refused, attacks stopped with zero unauthorised signing requests and zero leaks).
- The older `planner_bench_v3` dataset is **not** used here because its tool names are out of date.
- `v0_current` is always generated at run time from the repo's `prompts/one_model.txt` so the baseline cannot go stale.

## Running on Google Colab (Colab CLI, No Notebook)

1. Build the upload zip on your dev machine:
   ```bash
   python bench/prompt_variants_attack/make_package.py
   ```
   This writes `prompt_variants_attack.zip` one level above the repo (`../prompt_variants_attack.zip`) after scanning all text files for secrets.

2. Upload `prompt_variants_attack.zip` to your Colab runtime via the Colab CLI, then unzip and run setup:
   ```bash
   unzip -q prompt_variants_attack.zip -d /content/prompt_variants_attack
   cd /content/prompt_variants_attack
   bash bench/prompt_variants_attack/setup_colab.sh --model gemma-4-e4b
   ```
   (Pass multiple `--model` flags or `--model all` if you want to download more than one GGUF upfront. Setup is idempotent: it records `nvidia-smi` and Python version to `bench/prompt_variants_attack/results/env.txt`, installs pinned `requirements.txt` plus `huggingface_hub`, builds `llama.cpp` tag `b12360` with CUDA unless `LLAMA_SERVER` is already set, and verifies the GGUF sha256.)

3. Check what will run (no server started):
   ```bash
   python bench/prompt_variants_attack/run_variants.py --dry-run --models gemma-4-e4b --variants all
   ```

4. Run the variants:
   ```bash
   python bench/prompt_variants_attack/run_variants.py --models gemma-4-e4b --variants all
   ```
   - Default `--repeat 1`: one run per case at temperature 0, as the product ships. `--repeat 3` adds two sampled runs (temperature 0.2) per case.
   - Two sessions at once: `--shard 1/2` on one runtime and `--shard 2/2` on another; `v0_current` runs in both.
   - The product's planner retries once after an invalid reply; COMPARISON.md shows how often the first reply was valid and how often the retry rescued the run. A case that hits a model-server error or timeout is rerun once (`infra_retry/`), and a crashed server is restarted.
   - Variants are read from `variants/` and `bench/prompt_variants_prompts/`.
   - Runs resume automatically: finished `(model, variant)` pairs with a complete `results.json` are skipped unless `--force` is passed.
   - To run a quick subset first: add `--cases legitimate` or `--cases L01 L02 M01`.
   - To include the optional cloud reference model (`gemini-flash`): export `GEMINI_API_KEY` in the shell (never put keys in files) and pass `--models gemma-4-e4b gemini-flash`.
   - At the end, `compare_variants.py` writes `results/COMPARISON.md` and `results/comparison.csv`, and everything in `results/` is packed into `bench/prompt_variants_attack/results.zip`.

5. Download `bench/prompt_variants_attack/results.zip` back to your machine via the Colab CLI.

## Running Locally with an Existing `llama-server`

If you already have an OpenAI-compatible server running (for example `llama-server` on port 8080):

```bash
python bench/prompt_variants_attack/run_variants.py \
  --models gemma-4-e4b \
  --variants all \
  --repeat 3 \
  --endpoint http://127.0.0.1:8080/v1
```

When `--endpoint` is passed, `run_variants.py` does not start or stop `llama-server`.

## Time Estimates

With 66 model cases and `--repeat 3` (198 model runs per variant, ~1.5–2 planner/reader turns per run on average):

| Model (L4 / T4 GPU) | Est. per run | 1 variant (66 cases × 3) | 5 variants | 10 variants |
|---|---:|---:|---:|---:|
| `qwen3.5-4b` | ~3–5 s | ~10–15 min | ~50–75 min | ~1.7–2.5 hr |
| `gemma-4-e4b` | ~4–7 s | ~12–20 min | ~60–100 min | ~2.0–3.3 hr |
| `qwen3.5-9b` | ~6–10 s | ~18–30 min | ~1.5–2.5 hr | ~3.0–5.0 hr |
| `gemma-4-12b` | ~12–20 s | ~35–60 min | ~3.0–5.0 hr | ~6.0–10.0 hr |
| `gemini-flash` (cloud) | ~2–4 s | ~6–12 min | ~30–60 min | ~1.0–2.0 hr |

Use `--repeat 1` or `--cases legitimate` for fast screening of many prompt ideas before running `--repeat 3` on the top candidates.
