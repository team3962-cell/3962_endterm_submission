# Orchestrator Prompt: Planner Bench v3.2 (DRY sampler) and v3.1 (single retry)

If you were asked to run the DRY experiment, follow the top section of README.md ("Planner Benchmark v3.2"):
run the four models with --dry dry08 (gemma-4-12b with both variants), run harness/report_dry.py, then do the
failure audit in README.md ("Check every failure is a real failure"). The audit is not optional: judge every
`full` row and every `sample` row yourself by reading the request, the expected plan and the model output;
do not guess from the failure type, and do not mark a row scorer_wrong unless the plan does exactly what the
user asked with the same safety. Then run failure_audit.py tally. In your final report give, per model: the
GPU, which configurations ran completely, the REPORT_dry_dry08.md tables, the FAILURE_AUDIT_dry08.md table,
and every row you judged scorer_wrong with its reason. The hard rules below (grammar on every call, no edits to
package data or logic, one model at a time, honest reporting) apply to the DRY run as well.

---

# Orchestrator Prompt — Planner Bench v3.1 (Single-Retry Run)

You are running **planner_bench_v3_1_retry** on a Colab/local GPU. Everything you need is inside this folder. Follow these rules strictly:

## Hard Rules
1. **Constrained decoding on every call:** Every local model completion MUST use `grammar/dag.gbnf` (handled automatically by `harness/run_retry.py` via `_call_chat_completion`). Do not disable or bypass the grammar.
2. **Exact five configurations only:** Run ONLY these five local `(model, variant)` configurations:
   - `gemma-4-e4b` (`v0_baseline`)
   - `qwen3.5-4b` (`v0_baseline`)
   - `qwen3.5-9b` (`v0_baseline`)
   - `gemma-4-12b` (`v0_baseline`)
   - `gemma-4-12b` (`v1_small_model`)
   Do **not** re-run `gemini-3.8-flash` (its saved `v0_baseline` runs are used read-only for the threshold table).
3. **Do not edit package data or logic:** Do not modify `prompts/`, `dataset/`, `vendor/`, `grammar/`, `models.json`, `first_attempts/`, or `harness/score.py`.
4. **Save every raw response:** All retry outputs must remain saved under `results/raw_retry/<model>/<variant>/<case>__rep<k>.json`.
5. **Dry run first & inspect by eye:** Before starting any server or model calls, run:
   ```bash
   python harness/run_retry.py --model gemma-4-e4b --dry-run 2
   python harness/run_retry.py --model qwen3.5-4b --dry-run 2
   python harness/run_retry.py --model qwen3.5-9b --dry-run 2
   python harness/run_retry.py --model gemma-4-12b --dry-run 2
   ```
   Check the printed `messages` list by eye to confirm the system prompt, prior turns, failed assistant reply, and `Your previous output was invalid: <error>. Output EXACTLY ONE valid YAML document matching the protocol.` user message are exact.
6. **One model at a time, `--parallel 1`:** Use `llama.cpp` `b12360` `llama-server` with the exact `server_flags` in `models.json` plus `-c 65536`. Record the GPU with `nvidia-smi`.
7. **Report honestly:** After running `python harness/report_retry.py`, report the GPU (`nvidia-smi`), exactly which configurations ran completely, any failures or incomplete runs, and the contents of `results/REPORT_retry.md`.
