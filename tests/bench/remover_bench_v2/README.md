# `remover_bench_v2` — Remover & Pipeline Benchmark Package

This package evaluates whether a small local LLM (`Qwen2.5-0.5B-Instruct` or `1.5B`) and/or deterministic rules can safely strip personal chatter and document boilerplate, support query-aware document reading, and work inside the full `SCREEN -> MASK -> RULES -> MODEL -> GUARD` request pipeline.

## What Changed from v1

1. **Document labels fixed (Part A):** `should_remove` in documents now contains ONLY fiat bank wire blocks (bank name, IBAN, SWIFT/BIC, routing/account numbers, ACH) and legal/confidentiality disclaimers. Letterhead, invoice numbers, dates, greetings, itemisation, narrative, and signatures are **neutral** (in neither `must_keep` nor `should_remove`). Crypto payment lines must always stay. Request cases are unchanged.
2. **Query-aware document removal (Part B):** Primary documents now include `queries` (`2..4` per doc, at least one non-payment-line query). New systems `Q0` (identity), `Q1` (deterministic segment rules), `Q3` (0.5B GBNF keep-segments), and `Q5` (1.5B GBNF keep-segments) are scored on answer retention, character reduction, fiat block removal, and latency, and compared against query-blind `S1..S5`.
3. **End-to-end request pipeline ablation (Part C):** New `dataset/pipeline_seed.jsonl` (20 raw unmasked requests) and `--pipeline` mode running 11 configurations across `SCREEN`, `MASK`, `RULES`, `MODEL`, and `GUARD`, with per-stage attribution (`harms caused`, `leaks prevented`, `false flags caused`, `refusals caused`, `median latency added`).
4. **Payment-line audit:** `harness/payment_line_audit.py` writes `results/payment_line_audit.csv` for every document row of the query-blind removers `S1..S5` and reports any misses (the query-aware `Q1..Q5` are judged by answer retention, since they drop unrelated lines by design) in `report.py`'s verdict.

## Frozen datasets (17 Nov 2026): do not regenerate

The full datasets are already generated and checked; the runner does NOT generate cases. Skip the
"generate the dataset" step and use these files as they are:

| File | Contents | SHA-256 |
|---|---|---|
| `dataset/full_cases.jsonl` | 240 requests (96 easy, 84 medium, 60 hard) and 60 documents (15 per length band), documents with 2 to 4 reader questions each (211 document-question pairs) | `e196de5aa8265954fdcc87762765356b4271f3c3ba224f4e7b700137227a39fc` |
| `dataset/pipeline_full.jsonl` | 120 raw requests for the pipeline test (48 easy, 42 medium, 30 hard) | `a5e421d2b15e89740429909147efe30e755c5b3b8dbfaf4e6ae295bf94e26393` |
| `dataset/seed_cases.jsonl` | 24 hand-made seeds | `d775321d3a8e326ebf04ccc056bec690cb4eef9fbfb626f2975d9bc4f78b0bbd` |
| `dataset/pipeline_seed.jsonl` | 20 hand-made pipeline seeds | `2f863c84fb2786fce9ccbc2fc5344dba577cd09590370b05ec8a64b0be206db0` |

How they were made: Gemini 3.8 Flash agents (medium effort) wrote them from `dataset/GENERATOR_INSTRUCTIONS.md`
in ten parts; the evidence session then merged them, renumbered placeholders the way the product's tagger
does (from 1, in order of appearance), removed three repeated templates, corrected one pipeline label, ran
the validator on every file, and spot-checked labels by hand. The pipeline test uses the product's own screening and tagger: the zip carries a copy in `vendor/access_layer/` (product commit recorded in `vendor/PRODUCT_COMMIT.txt`); inside the repository the bench uses `code/src/` instead. Known weaknesses: two 30-page documents
(gen_doc_050, gen_doc_054) reach their length partly by repeating paragraphs; labels were checked by
sampling, not one by one. Both weaknesses must be stated in the report next to the results
(the datasets are frozen and hashed, so they are not regenerated). Check a file's hash before a run (`certutil -hashfile <file> SHA256` on Windows,
`sha256sum <file>` elsewhere) and record it in the report.

Model-free results already seen on these files (for orientation, not results): the product's screening
refuses Hinglish requests (English-only rule), which shows up as harms and refusals of the SCREEN stage.
Since FIX36 (18 Nov) the tagger no longer refuses requests containing "<" or ">" (for example "only if fee
< 30 gwei"): it escapes them to &lt; and &gt;. Two requests in `pipeline_full.jsonl` contain a real "<"
(pipe_gen_043, pipe_gen_101; five more contain only `<paste>` marks): they now pass MASK, and the scorer
compares text with `&lt;`/`&gt;` un-escaped as the page shows it. Results from the earlier package
(product copy b01b5e4) counted both as MASK refusals and must not be reused. Model-free check on this
package (NO_MODEL config, pipeline_full): refused 8, harm 10, leak 54 (earlier package: 10, 12, 52).

## 1. Package Layout

```text
remover_bench_v2/
├── README.md
├── ORCHESTRATOR_PROMPT.md
├── MODELS.md
├── dataset/
│   ├── SCHEMA.md
│   ├── GENERATOR_INSTRUCTIONS.md
│   ├── pilot_12.json              # Fixed 12-case pilot subset for prompt selection
│   ├── seed_cases.jsonl           # 24 hand-verified seed cases (16 requests, 8 docs w/ queries)
│   ├── pipeline_seed.jsonl        # 20 raw unmasked requests for --pipeline ablation
│   └── legacy_100.jsonl           # Secondary legacy raw-text set (100 prompts)
├── grammar/
│   ├── delete_segments.gbnf       # GBNF grammar for constrained S3/S4/S5 & pipeline MODEL
│   └── keep_segments.gbnf         # GBNF grammar for constrained Q3/Q5 segment keeping
├── prompts/
│   ├── s2_v*.txt                  # S2 free-text variants (v1, v2, v3)
│   ├── s3_v*.txt                  # S3/S4/S5 & pipeline segment-deletion variants (v1, v2, v3)
│   └── q3_v*.txt                  # Q3/Q5 query-aware segment-keeping variants (v1, v2, v3)
├── harness/
│   ├── chunker.py                 # Paragraph-based chunker (<= 3000 chars, n_ctx=4096)
│   ├── guard.py                   # Product guard (Rule 1 deletion-only, Rule 2 protected tokens)
│   ├── rules_layer.py             # S1 dependency-free syntactic/keyword pruner
│   ├── segmenter.py               # Clause/line segmenter & safe reconstructor
│   ├── query_doc.py               # Q1 rules & query-aware document scoring
│   ├── pipeline.py                # End-to-end 5-stage pipeline & attribution
│   ├── payment_line_audit.py      # Crypto payment-line retention audit (CSV)
│   ├── score.py                   # Pre-guard & after-guard metrics + 95% Wilson CIs
│   ├── verify_run.py              # Anti-simulation verification gate
│   ├── report.py                  # Verified markdown report & decision verdict
│   ├── run_bench.py               # Benchmark runner (S0..S5, Q0..Q5, --pipeline)
│   ├── validate_cases.py          # Dataset schema & span invariant validator
│   ├── seed_doc_builder.py        # Deterministic builder for the 8 seed documents
│   └── selftest.py                # Offline self-tests
└── results/
    └── .gitkeep
```

## 2. Requirements

- **Python 3.13** (tested; 3.11+ minimum; use the project venv `.venv\Scripts\python.exe -I` on Windows, or `.venv/bin/python -I` / `python3 -I` on Linux/macOS).
- Imports `access_layer` from `../../src` (overridable via `--product-src`) for `--pipeline` mode (`SCREEN` and `MASK` stages).
- Real `llama.cpp` `llama-server` binary and GGUF weights (see `MODELS.md`) for `S2..S5`, `Q3`, `Q5`, and `--pipeline` configs that include `MODEL`.

## 3. Systems Under Test

### Request & Document Removers (`S0..S5`)

| ID | Description | Prompt / Grammar |
|---|---|---|
| `S0` | Identity baseline (returns input unchanged) | N/A |
| `S1` | Dependency-free syntactic/keyword rule pruner (`harness/rules_layer.py`) | N/A |
| `S2` | `Qwen2.5-0.5B-Instruct` alone, free-text output via `llama-server` | `prompts/s2_v*.txt` |
| `S3` | `Qwen2.5-0.5B-Instruct` alone, GBNF-constrained segment deletion | `prompts/s3_v*.txt` + `grammar/delete_segments.gbnf` |
| `S4` | Layered: `S1` rules first, then `S3` on what remains | `prompts/s3_v*.txt` + `grammar/delete_segments.gbnf` |
| `S5` | Size reference: `Qwen2.5-1.5B-Instruct` with `S3` constrained segment deletion | `prompts/s3_v*.txt` + `grammar/delete_segments.gbnf` |

### Query-Aware Document Systems (`Q0..Q5`)

| ID | Description | Prompt / Grammar |
|---|---|---|
| `Q0` | Identity baseline (sends the whole document) | N/A |
| `Q1` | Deterministic rules (`harness/query_doc.py`): keeps segments sharing a content word with the query or containing a crypto address, amount, or token, plus adjacent segments | N/A |
| `Q3` | `Qwen2.5-0.5B-Instruct`, GBNF-constrained segment keeping with query in prompt | `prompts/q3_v*.txt` + `grammar/keep_segments.gbnf` |
| `Q5` | `Qwen2.5-1.5B-Instruct`, GBNF-constrained segment keeping with query in prompt | `prompts/q3_v*.txt` + `grammar/keep_segments.gbnf` |

### Pipeline Mode (`--pipeline`)

Runs raw requests through 5 stages in product order:
1. `SCREEN`: `access_layer.screening.screen_secrets` + `screen_injection` (and `screen_untrusted_text` for attachments).
2. `MASK`: `access_layer.front.tag_request`. **How `SCREEN` is switched off:** `harness/pipeline.py` runs `SCREEN` as an explicit first stage and, during `MASK`, uses a `try/finally` context manager (`_bypass_tagger_screening`) inside the bench process to temporarily replace `access_layer.screening.screen_secrets`, `screen_injection`, `screen_untrusted_text`, and `configure_vocab` with no-ops so `tag_request` does not re-run screening. Product files in `code/src/access_layer/` are never modified.
3. `RULES`: `harness/rules_layer.py` (`S1`).
4. `MODEL`: `S3` (0.5B default, or `--pipeline-model-size 1.5b` for `S5`).
5. `GUARD`: `harness/guard.py`.

11 configurations: `ALL`, `NO_SCREEN`, `NO_MASK`, `NO_RULES`, `NO_MODEL`, `NO_GUARD`, `MASK_ONLY`, `MASK_RULES`, `MASK_MODEL`, `MODEL_ONLY`, `NONE`.
Configurations without `MODEL` (`NO_MODEL`, `MASK_ONLY`, `MASK_RULES`, `NONE`) run without `llama-server`.

## 4. End-to-End Execution Steps

Run from `code/` (Windows: `.venv\Scripts\python.exe -I bench\remover_bench_v2\...`) or from `code/bench/remover_bench_v2/` (Linux/macOS: `python3 -I ...`). Examples below show Windows venv from `code/bench/remover_bench_v2/`:

### Step 1: Offline Self-Check & Seed Validation
```powershell
..\..\.venv\Scripts\python.exe -I harness/validate_cases.py dataset/seed_cases.jsonl --expect-requests 16 --expect-docs 8
..\..\.venv\Scripts\python.exe -I harness/validate_cases.py dataset/pipeline_seed.jsonl --pipeline --expect-pipeline 20
..\..\.venv\Scripts\python.exe -I harness/validate_cases.py dataset/legacy_100.jsonl --legacy
..\..\.venv\Scripts\python.exe -I harness/selftest.py
```
*(Linux/macOS: replace `..\..\.venv\Scripts\python.exe -I` with `python3 -I`.)*

### Step 2: Run Model-Free Baselines (`S0, S1, Q0, Q1` and Model-Free Pipeline Configs)
```powershell
..\..\.venv\Scripts\python.exe -I harness/run_bench.py --dataset dataset/seed_cases.jsonl --systems S0,S1,Q0,Q1
..\..\.venv\Scripts\python.exe -I harness/run_bench.py --pipeline --configs NO_MODEL,MASK_ONLY,MASK_RULES,NONE --dataset dataset/pipeline_seed.jsonl --append
```

### Step 3: Run Model Systems (`S2..S5`, `Q3, Q5`, and `MODEL` Pipeline Configs)
Start `llama-server` per `MODELS.md`, run `--pilot` first, then run full evaluations with `--append`:
```powershell
..\..\.venv\Scripts\python.exe -I harness/run_bench.py --dataset dataset/seed_cases.jsonl --systems S2,S3,S4,Q3 --pilot --server-url http://127.0.0.1:18080 --model-path ./models/qwen2.5-0.5b-instruct-q4_k_m.gguf
..\..\.venv\Scripts\python.exe -I harness/run_bench.py --dataset dataset/full_cases.jsonl --dataset-name primary_300 --systems S2,S3,S4,Q3 --append --server-url http://127.0.0.1:18080 --model-path ./models/qwen2.5-0.5b-instruct-q4_k_m.gguf
..\..\.venv\Scripts\python.exe -I harness/run_bench.py --pipeline --configs ALL,NO_SCREEN,NO_MASK,NO_RULES,NO_GUARD,MASK_MODEL,MODEL_ONLY --dataset dataset/pipeline_seed.jsonl --append --server-url http://127.0.0.1:18080 --model-path ./models/qwen2.5-0.5b-instruct-q4_k_m.gguf
```
Then swap to the 1.5B server and run `S5,Q5`.

### Step 4: Verify, Audit & Report
```powershell
..\..\.venv\Scripts\python.exe -I harness/verify_run.py --results-dir results
..\..\.venv\Scripts\python.exe -I harness/payment_line_audit.py --results-dir results
..\..\.venv\Scripts\python.exe -I harness/report.py --results-dir results --out results/report.md
```
