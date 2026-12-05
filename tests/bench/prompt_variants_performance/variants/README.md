# Planner System Prompt Variants (`prompt_variants_performance`)

Each variant in this folder (and in `bench/prompt_variants_prompts/`) replaces `prompts/one_model.txt` when running `run_planner_bench.py`.

## Baseline (`v0_current`)

`v0_current.txt` is **not** committed here. `run_planner_bench.py` always generates `v0_current` at run time directly from the repository's `prompts/one_model.txt` so the baseline cannot go stale.

## Adding a Full-File Variant

1. Copy `prompts/one_model.txt` from the repository root into this folder.
2. Name it `vNN_short_name.txt` (for example `v23_concise_d5.txt`).
3. Edit the copy freely — the entire file is used as the planner's system prompt.

## Adding a Parts-Folder Variant

`prompts/one_model.txt` is assembled from two parts in `prompts/parts/`:
- `one_head.txt` (protocol, input format, shapes, examples)
- `one_dag_rules.txt` (DAG rules D1–D10)

Instead of copying the whole file, create a subfolder `variants/<name>/` containing `one_head.txt` and/or `one_dag_rules.txt`. At run time, `run_planner_bench.py` starts from `prompts/parts/one_head.txt` and `prompts/parts/one_dag_rules.txt`, swaps in whichever override file(s) exist, and joins them byte-for-byte like `prompts/one_model.txt` (LF line endings).
