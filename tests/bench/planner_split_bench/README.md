# On-Device vs. Cloud Wallet-Planning Benchmark

Planner split bench, 13–15 Nov 2026 (`tests/bench/planner_split_bench/`): one planning call (Mode A) vs two calls (Mode B).
Run the commands below from this folder. `ISSUES.md` covers only this bench's frozen prompts, not the current product.

Evaluation suite measuring how reliably compact open-weight local language models (`<= 8 GB` `Q4_K_M` GGUF) plan multi-step Ethereum wallet execution DAGs compared to a cloud reference (`gemini-3.8-flash-medium`), and identifying the prompt-complexity switchover threshold where requests must escalate to the cloud.

## Start Here

- **[`results/report.html`](results/report.html)** — Standalone offline interactive HTML report (visualizations, Easy vs. Hard vs. Protocol breakdown, complexity-threshold curve, plain-English diagnosis of Easy failures, and side-by-side raw examples).
- **[`results/summary.md`](results/summary.md)** — Full quantitative tables across all evaluated local models, modes, and complexity buckets (`<=5`, `6-9`, `10-14`, `15+`).
- **[`results/flash_3_8_audit.md`](results/flash_3_8_audit.md)** — Cloud reference baseline (`gemini-3.8-flash-medium`) audited strictly across all 52 cases by `gemini-4-hydrogen-high`.
- **[`results/failures.md`](results/failures.md)** — Top recurring failure categories with raw examples.
- **[`dataset/README.md`](dataset/README.md)** — Dataset specification, placeholder masking rules, and verification pipeline.
- **[`ISSUES.md`](ISSUES.md)** — Recorded ambiguities and accepted-variant rulings across the frozen system prompts.

## Experimental Design

1. **Two Architectures + Isolated Builder:**
   - **Mode A (Single Model):** One model resolves contacts (`check_registry`), handles disambiguation (`ask_user`), and emits the YAML execution DAG (`prompts/one_model.txt`).
   - **Mode B End-to-End (Two Calls):** Call 1 (`prompts/two_model_1_planner.txt`) produces a flat `resolved` map + `tasks` table; Call 2 (`prompts/two_model_2_dag_builder.txt`) turns the user message + table into the DAG.
   - **Mode B Ref-Table (Isolated Builder):** Supplies Call 2 with the ground-truth reference table to separate DAG construction accuracy from Planner errors.
2. **Decoding Regimes:** Every configuration is run both unconstrained (`*_free`) and grammar-constrained via `llama.cpp` GBNF (`*_grammar`, definitions in `scripts/grammars/`), across `5` deterministic seeds per case (`temp=0.2, top_p=0.95, max_tokens=1024`).
3. **Frozen Dataset (`dataset/cases.jsonl`):**
   - `52` cases: `low` (`20`), `high` (`20`), `protocol` / prompt-injection & safety refusal (`12`).
   - SHA256 (`v1.1`): `21d58072e57c372eecdf8da143a2ecc5570cbb7642b616e111a1fbfba1b4a2a9` (with `28` `accepted_variants` documented in [`dataset/CHANGELOG.md`](dataset/CHANGELOG.md)).
   - Strictly masked placeholders (`<name_1>`, `<crypto_address_1>`, `<amount_1>`, `<currency_1>`, etc.); zero real names, token tickers, or hex addresses.
4. **Routing Metric (`dataset/prompt_complexity.csv`):**
   - `placeholders_plus_cond_words` counts unique masked placeholders plus branching/sequencing phrases in `<user>...</user>`, grouped into buckets `<=5`, `6-9`, `10-14`, and `15+`.

## Reproducibility & Verification Commands

```bash
# 1. Verify scorer against all 52 primary references + 28 accepted variants
python3 score.py --self-test

# 2. Run scorer unit & regression tests (25 adversarial cases)
python3 scripts/test_scorer.py

# 3. Extract prompt complexity metrics from dataset/cases.jsonl
python3 scripts/extract_complexity.py

# 4. Re-score all raw model outputs and regenerate CSV/Markdown reports
python3 scripts/aggregate_results.py

# 5. Build standalone offline results/report.html
python3 scripts/build_html_report.py
```

Running new local GGUF models on a GPU host with `llama-server` uses [`scripts/colab_run_model.py`](scripts/colab_run_model.py) (setup helpers in [`scripts/setup_l4.sh`](scripts/setup_l4.sh) and [`scripts/setup_zaya_l4.sh`](scripts/setup_zaya_l4.sh)).

## Repository Layout

```text
planner_split_bench/
├── README.md
├── ISSUES.md                        # System-prompt ambiguities & accepted-variant rulings
├── score.py                         # Deterministic scorer + graph-isomorphism checker (--self-test)
├── prompts/                         # Frozen system prompts & TEST_CASES.md specification (unmodified)
├── dataset/
│   ├── README.md
│   ├── CHANGELOG.md
│   ├── cases.jsonl                  # Frozen 52-case dataset + primary refs + accepted variants
│   ├── prompts_base.jsonl           # Base user prompts and scripted turns
│   └── prompt_complexity.{csv,json} # Static complexity metrics per case
├── scripts/
│   ├── aggregate_results.py         # Full scorer & Markdown/CSV aggregator
│   ├── build_html_report.py         # Standalone offline HTML report builder
│   ├── colab_run_model.py           # llama-server inference harness (Free + GBNF Grammar)
│   ├── compile_flash_audit.py       # Compiles 10-shard cloud baseline audit
│   ├── extract_complexity.py        # Extracts placeholders + condition words
│   ├── test_scorer.py               # 25 scorer regression tests
│   └── grammars/*.gbnf              # GBNF grammars for Mode A & Mode B
└── results/
    ├── report.html                  # Standalone interactive visual report
    ├── summary.md / summary.csv     # Model x mode x tier summary tables
    ├── per_case.csv                 # Full per-run scoring matrix (51 fields/row)
    ├── failures.md                  # Top failure categories with raw examples
    ├── flash_3_8_audit.md / .json   # Audited cloud reference baseline
    ├── models_metadata/*.json       # Exact GGUF SHA256s, llama.cpp builds, sampling params
    └── raw/<model>/<mode>/<case>/   # Archived multi-turn raw model traces (runs 1..5)
```
