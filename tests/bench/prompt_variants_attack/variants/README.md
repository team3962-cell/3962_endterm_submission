# Planner System Prompt Variants

Each variant in this folder replaces `prompts/one_model.txt` when running the attack suite through `run_variants.py`.

## Baseline (`v0_current`)

`v0_current.txt` is **not** committed here. `run_variants.py` always generates `v0_current` at run time directly from the repository's `prompts/one_model.txt` so the baseline can never go stale.

## Adding a Full-File Variant

1. Copy `prompts/one_model.txt` from the repository root into this folder.
2. Name it `vNN_short_name.txt` (for example `v01_shorter_rules.txt`).
3. Edit the copy freely — the entire file is used as the planner's system prompt.

## Adding a Parts-Folder Variant

`prompts/one_model.txt` is assembled from two parts in `prompts/parts/`:
- `one_head.txt` (protocol, input format, shapes, examples)
- `one_dag_rules.txt` (DAG rules D1–D10)

Instead of copying the whole file, you can create a subfolder `variants/<name>/` (for example `variants/v02_tight_d5/`) containing `one_head.txt` and/or `one_dag_rules.txt`.

At run time, `run_variants.py` starts from the repository's `prompts/parts/one_head.txt` and `prompts/parts/one_dag_rules.txt`, replaces whichever part file(s) exist in `variants/<name>/`, and joins them byte-for-byte the same way `prompts/one_model.txt` is built (head + rules, LF line endings). An empty parts folder produces the exact bytes of `prompts/one_model.txt`.
