# Provenance

## Product Snapshot
- **Product commit:** `1df0b08 (after FIX36)` (`refs/heads/main`)
- **`vendor/access_layer/`:** Copied as-is from the product `src/access_layer/` (excluding `__pycache__` and `.pyc` files) after FIX36 (trailing null for an optional argument is accepted; < and > are escaped), refreshed by the orchestrator on 17 Nov. harness/score.py drops trailing nulls from a plan that passed the checker before comparing it, as the product does. To refresh `vendor/access_layer/` after product changes (such as FIX36), run:
  ```bash
  python harness/tools/refresh_vendor.py <path-to-src-access_layer>
  ```

## Copied Benchmark Assets (from `planner_bench_v3`)
- `harness/`: `run_bench.py`, `score.py`, `score_exact_original.py`, `report.py`, and supporting harness modules.
- `dataset/`: `cases.jsonl`, `seed_cases.jsonl`, and dataset metadata.
- `grammar/`: `dag.gbnf`, `dag.schema.json`, and grammar files.
- `prompts/`: `v0_baseline.txt`, `v1_small_model.txt` (copied verbatim).
- `models.json`, `MODELS.md`.
- `first_attempts/raw/`: Copied from `planner_bench_v3` raw results for the five local configurations:
  - `gemma-4-e4b/v0_baseline` (450 runs)
  - `qwen3.5-4b/v0_baseline` (450 runs)
  - `qwen3.5-9b/v0_baseline` (450 runs)
  - `gemma-4-12b/v0_baseline` (450 runs)
  - `gemma-4-12b/v1_small_model` (450 runs)
- `first_attempts/raw/gemini-3.8-flash/v0_baseline/` (450 runs): Copied solely for the routing threshold table in `harness/report_retry.py`; Gemini had 0 invalid runs in the original v3 scoring (3 `static_check:name_in_search_query` under the current `vendor/access_layer` checker) and is never re-run.

## New Files Created for v3.1
- `harness/run_retry.py`
- `harness/report_retry.py`
- `harness/tools/refresh_vendor.py`
- `harness/tools/copy_from_src.py`
- `README.md`, `ORCHESTRATOR_PROMPT.md`, `PROVENANCE.md`
- `results/.gitkeep`
