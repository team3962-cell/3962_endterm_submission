# Single-Model Constrained-Decoding Planner Benchmark (v2)

This package benchmarks prompt designs for a single Ethereum wallet planner model under **constrained decoding only**:
- **Local models (13 GGUF models, 2B–12B):** served with `llama-server` and constrained on every turn with `grammar/dag.gbnf` (YAML).
- **Cloud reference (`gemini-3.8-flash`):** called via its OpenAI-compatible Chat Completions endpoint with `response_format` JSON schema (`grammar/dag.schema.json`).

Every valid model output is checked against `access_layer.dag.check_dag` (located in `vendor/access_layer/`) and scored for structural equivalence against normalized ground-truth DAGs and refusals.

---

## Prerequisites

- **Python:** 3.11 or higher
- **Python packages:** `pyyaml`, `pydantic>=2` (required by `vendor/access_layer`), and `requests` (required only when running model inference; `dataset/validate_cases.py`, `harness/report.py`, `harness/select_variant.py --from-raw`, and `harness/run_bench.py --help` do not require `requests`; stdlib covers everything else)
  ```bash
  pip install pyyaml requests "pydantic>=2"
  ```
- **API key (for cloud reference `gemini-3.8-flash`):**
  ```bash
  export GEMINI_API_KEY="your-api-key"
  ```
- **Populated package slots (must exist before running):**
  - `prompts/v0_baseline.txt` (production baseline prompt)
  - `vendor/access_layer/` (the `access_layer` Python package providing `check_dag`, `parse_dag`, `Node`, `DictEntry`)

---

## Package Layout

- `MODELS.md` / `models.json` — Exact Hugging Face repos, GGUF filenames, SHA256 hashes, parameters, `llama-server` flags, and cloud endpoint settings.
- `prompts/` — `v0_baseline.txt`, `v1_small_model.txt`, `v2_reasoning_first.txt`, `v3_layered.txt`, `v4_small_model_reasoning.txt`, `VARIANTS.md`.
- `grammar/` — `dag.gbnf`, `dag.schema.json`, `README.md`.
- `dataset/` — `SCHEMA.md`, `seed_cases.jsonl` (18 hand-checked seeds), `GENERATOR_INSTRUCTIONS.md`, `validate_cases.py`.
- `harness/` — `run_bench.py`, `select_variant.py`, `score.py`, `report.py`, `README.md`.
- `results/` — Output folder (`raw/`, `pilot_selection.json`, `summary.md`, `summary.csv`, `per_case.csv`, `failures.md`).

---

## End-to-End Procedure

### Step 1: Validate the Seed Cases and Prompt Examples
```bash
python dataset/validate_cases.py --cases dataset/seed_cases.jsonl --check-grammar
```
This checks the seed schema, runs `access_layer.dag.check_dag` on all seed DAGs and prompt-variant DAG examples, and verifies compatibility with both `grammar/dag.gbnf` and `grammar/dag.schema.json`.

### Step 2: Generate and Validate the Full 150-Case Dataset
Follow `dataset/GENERATOR_INSTRUCTIONS.md` (with Gemini 4 Hydrogen) to synthesize `dataset/cases.jsonl` (150 cases: ~40% easy, ~35% medium, ~25% hard, keeping the 9 pilot cases `seed-easy-01`, `seed-easy-02`, `seed-easy-04`, `seed-med-01`, `seed-med-06`, `seed-med-07`, `seed-hard-01`, `seed-hard-02`, and `seed-hard-04` untouched). Then validate until 0 errors:
```bash
python dataset/validate_cases.py --cases dataset/cases.jsonl --check-grammar
```

### Step 3: Run Pilot Selection + Full Benchmark Per Model

#### Local GGUF Models
Download a model from `MODELS.md`, verify its SHA256, and start `llama-server` on port `8080` (use `--parallel 1 -c 8192` with the ZAYA fork for `zaya1-8b`; `-ngl 99 --parallel 8 -c 65536 --cache-reuse 256 --reasoning off --reasoning-budget 0` for all others). Then run:
```bash
python harness/run_bench.py --model <model_id> --phase all
```
What `--phase all` does automatically:
1. **Pilot (`--phase pilot`):** runs all 5 prompt variants (`v0`–`v4`) on the 9 fixed pilot cases (3 easy: `seed-easy-01`, `seed-easy-02`, `seed-easy-04`; 3 medium: `seed-med-01`, `seed-med-06`, `seed-med-07`; 3 hard: `seed-hard-01`, `seed-hard-02`, `seed-hard-04`) for 3 repetitions each (9 cases x 3 repetitions = 27 plans per variant per model, and 5 variants = 135 pilot calls per model) and selects the winning variant using:
   - Highest correct-plan rate, ties broken by valid-plan rate, then by fewer prompt tokens.
   *(Honest limits: 9 cases is steadier than 3, covering 3 easy, 3 medium, and 3 hard cases across all 9 categories, but 9 cases (9 cases x 3 repetitions = 27 plans per variant per model, 5 variants = 135 pilot calls per model) is still a small sample, so variant selection remains subject to sample noise and ties are broken deterministically toward fewer prompt tokens.)*
2. **Full sweep (`--phase full`):** runs all 150 cases (1 rep, `seed=1000`) on both `v0_baseline` and the selected winning variant (`rep=0` pilot cases already completed are reused seamlessly).

Runs are saved atomically under `results/raw/<model_id>/<variant>/<case_id>__rep<rep>.json` and resume safely if interrupted.

#### Cloud Reference (`gemini-3.8-flash`)
With `GEMINI_API_KEY` exported:
```bash
python harness/run_bench.py --model gemini-3.8-flash --phase all
```
*(If the endpoint rejects `seed`, pass `--skip-cloud-seed`.)*

### Step 4: Generate Reports
```bash
python harness/report.py
```
This writes:
- `results/summary.md` — Headline baseline-vs-winner table, per-category correctness, and pilot selection table.
- `results/summary.csv` — Machine-readable summary metrics per model/variant.
- `results/per_case.csv` — Full per-case outcomes, tokens, and latencies.
- `results/failures.md` — Ranked failure types with one concrete raw failure example per type.

To re-score saved raw traces without re-running models:
```bash
python harness/report.py --rescore --cases dataset/cases.jsonl
```

---

## Scoring and Normalization Rules

1. **Constrained Parse (`YAML` & `JSON`):** Both GBNF YAML outputs and JSON-schema outputs parse via `yaml.safe_load` into the same Python action dictionary (`lookup`, `ask_user`, `error`, or `dag`).
2. **`valid`:** Turn protocol is respected (`lookup` before resolved contact addresses, exact `ask_user` options on `MULTIPLE`, no topic lookups, no `check_registry` in DAG), `thought` length is `1..450` chars, `access_layer.dag.check_dag` passes cleanly, complementary `cond` pairs match, `get_bal` passes through `math()` before any signing tool, and `doc_search` has `parents: []`.
3. **`correct`:** `valid` plus structural match against `expected` or `accept_alternatives` under:
   - **Node ID isomorphism:** any bijection on `n1..nk` preserving `type`, mapped `parents` sets, and calls with remapped `<output_k>`.
   - **Math & condition equivalences:** commutative `+`/`*` and `==`/`!=`, flipped inequalities (`a > b` == `b < a`, `a >= b` == `b <= a`), normalized single/double quotes and whitespace.
   - **Loose description / prompt matching:** `doc_search`/`websearch` compare `(source, type)` strictly and ignore wording in valid plain-word `description`; DAG `ask_user` matches sorted placeholder sets; `error` matches the code strictly (`missing` only needs to be non-empty).
