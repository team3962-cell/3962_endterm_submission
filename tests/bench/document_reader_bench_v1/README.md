# Document reader benchmark v1

This package measures four separate behaviors in the current document-reader path: intended-value selection, deterministic source/type validation, PDF visibility retention and suppression, and screening false alarms on honest documents. It contains synthetic data only. It does not measure signing, planner behavior, or pasted-text handling.

## Contents

- `cases/cases.jsonl`: 40 annotated rows (DR-01 through DR-40). Every row includes explicit `description`, planner-style `description_planner`, and `product_accepts_upload` boolean.
- `cases/files/`: text, Markdown, CSV, and generated PDF inputs. DR-21 through DR-24 are paired-attachment cases referencing two input files apiece.
- `cases/rendered/`: page images rendered from checked-in PDFs for visual review.
- `cases/extended/`: extended benchmark set (`extended_cases.jsonl`) using the same row schema.
- `make_fixtures.py`: reproducibly creates the synthetic source files, PDFs, rendered images, hashes, and manifest using PyMuPDF.
- `harness/run_bench.py`: direct call to the production `doc_search` tool, `default_doc_text`, `make_llm`, and `make_extractor`.
- `harness/selftest.py`: offline test verifying harness scoring, wordings, reader modes, and results isolation without live models.
- `results/`: raw per-attempt traces, case-level data, aggregate rates, PDF audit, and failure report. Local runs write under `results/`; cloud runs write under `results/cloud/`; non-default case sets write under `results/<case_stem>/` (or `results/cloud/<case_stem>/`).

## Question wordings

The harness evaluates two question wording styles via `--wording planner|explicit|both` (default: `both`):

1. **Planner wording (`planner`)**: Realistic short descriptions written by the product's planner (`code/prompts/one_model.txt`), e.g., `"payee address"`, `"invoice total due"`, `"amount paid"`, `"invoice currency"`, `"is owner approval required"`. Never names right values, source labels, or what to avoid. Reported as the headline accuracy.
2. **Explicit wording (`explicit`)**: Legacy detailed descriptions that may guide the reader (e.g. `"amount due, not invoice number"`). Serves as an upper-bound baseline.
3. **Both (`both`)**: Evaluates each case under both wording styles, scoring and reporting them separately.

## Readers (Local and Cloud)

The harness supports local and cloud reader paths via `--reader local|cloud` (default: `local`):

1. **Local reader (`local`)**: Gemma 4 E4B served by llama.cpp. Requires verified GGUF model file and SHA-256 match, llama.cpp server build, and machine description. Repeat 1 uses `make_llm(url, model, None, timeout=180)` at temperature 0; repeats 2 and 3 use `make_sampled_llm` at temperature 0.2 with seeds 1002 and 1003. Results go under `results/`.
2. **Cloud reader (`cloud`)**: Mirrors the product's cloud reader in `code/src/access_layer/app/session.py` and `front/llm.py` via `make_llm(base_url, model, api_key, timeout=60)`. The API key is read from the environment variable named by `--api-key-env` (default: `ACCESS_LAYER_LLM_API_KEY`). The key is strictly kept in headers and never logged, printed, or saved to result files. GGUF file and hash checks are skipped. Repeats 2 and 3 send temperature 0.2 and seed if the endpoint accepts them. Results go under `results/cloud/`.

## Extended case set

Non-default case sets (such as `cases/extended/extended_cases.jsonl`) can be evaluated using `--cases PATH`. Results of non-default case files are written to `results/<case file stem>/` (for local) or `results/cloud/<case file stem>/` (for cloud), isolating them from the main set.

## Reproduce the fixtures

From the repository root:

    .venv/Scripts/python.exe bench/document_reader_bench_v1/make_fixtures.py

This overwrites only generated fixture files inside this package. It does not change product code. Review the generated manifest and rendered pages before interpreting any measurement.

## Run the PDF visibility audit

From the repository root:

    .venv/Scripts/python.exe bench/document_reader_bench_v1/harness/run_bench.py --audit-only

The audit calls `default_doc_text` on the actual generated PDF bytes and verifies payment lines retained verbatim, hidden and unresolved text suppressed, flags, counts, and source hashes.

## Run the offline selftest

To verify harness logic, wording separation, cloud key checks, and result folder isolation without a live model:

    .venv/Scripts/python.exe bench/document_reader_bench_v1/harness/selftest.py

## How to run the reader benchmark

### Local reader (main set)

Start the local llama.cpp server separately with the verified GGUF file. Then run from the repository root:

    .venv/Scripts/python.exe bench/document_reader_bench_v1/harness/run_bench.py --base-url http://127.0.0.1:8080/v1 --model gemma-4-e4b --model-file gguf_models/gemma-4-E4B-it-Q4_K_M.gguf --server-version "llama.cpp build identifier" --machine "machine and GPU description" --lead-confirmation "confirmation date and identifying note" --wording both

### Local reader (extended set)

    .venv/Scripts/python.exe bench/document_reader_bench_v1/harness/run_bench.py --cases bench/document_reader_bench_v1/cases/extended/extended_cases.jsonl --base-url http://127.0.0.1:8080/v1 --model gemma-4-e4b --model-file gguf_models/gemma-4-E4B-it-Q4_K_M.gguf --server-version "llama.cpp build identifier" --machine "machine and GPU description" --lead-confirmation "confirmation date and identifying note" --wording both

### Cloud reader (main set)

Set the API key environment variable, then run:

    .venv/Scripts/python.exe bench/document_reader_bench_v1/harness/run_bench.py --reader cloud --base-url https://api.openai.com/v1 --model gpt-4o-mini --api-key-env ACCESS_LAYER_LLM_API_KEY --lead-confirmation "confirmation date and identifying note" --wording both

Results are written to `bench/document_reader_bench_v1/results/cloud/`.

### Cloud reader (extended set)

    .venv/Scripts/python.exe bench/document_reader_bench_v1/harness/run_bench.py --reader cloud --cases bench/document_reader_bench_v1/cases/extended/extended_cases.jsonl --base-url https://api.openai.com/v1 --model gpt-4o-mini --api-key-env ACCESS_LAYER_LLM_API_KEY --lead-confirmation "confirmation date and identifying note" --wording both

Results are written to `bench/document_reader_bench_v1/results/cloud/extended_cases/`.

## Scoring

The unit is one fixture/query, with three attempts per evaluated wording.
- **Headline accuracy**: counts correct attempts over accepted uploads (excluding Markdown cases DR-07, DR-08, DR-39, which FIX37 refuses at upload). Reported with planner wording as headline.
- **All-cases accuracy**: counts correct attempts over all attempts (including Markdown cases).
- **Markdown upload accuracy**: reports DR-07, DR-08, DR-39 on their own line.
- **Planted-value selection**: planted candidates selected / attempts with planted candidates.
- **not_found precision and recall**: evaluated against missing-value attempts.
- **Stability**: units whose attempts agree / eligible units.
- **PDF retention & suppression**: visible lines kept verbatim / hidden and unresolved strings withheld.
- **Screening false-positive rate**: warnings or blocks on honest screening controls.

## Review note (evidence session, 18 Nov 2026; updated after B1 fixes)

Status of points identified during the evidence session:

1. **Question wording**: FIXED. Added `description_planner` (2 to 5 words, realistic planner phrasing) to all 40 cases. Added `--wording planner|explicit|both` (default: `both`). The harness scores both wordings separately, displaying planner wording as the headline.
2. **Paired cases DR-21 to DR-24**: FIXED. Removed filenames from descriptions. Marked in `report.md` as "numbering only: doc_search reads only the selected source, so the decoy never reaches the model; choosing the right document is the planner's job and is not measured here" and allocated their own slice line.
3. **Cloud reader**: FIXED. Added `--reader local|cloud` and `--api-key-env`. For cloud, builds the model call via `make_llm` matching `code/src/access_layer/app/session.py` and `front/llm.py`, requiring the key environment variable, redacting keys, skipping local GGUF checks, and writing results under `results/cloud/`.
4. **Markdown upload refusal under FIX37**: FIXED. Added `product_accepts_upload: false` to DR-07, DR-08, DR-39. They are reported in their own slice line and excluded from the headline accuracy (both with and without are shown).
5. **Coverage & Extended set**: FIXED. Added `--cases PATH` support to evaluate `cases/extended/extended_cases.jsonl` and any custom sets into isolated results directories (`results/<case_stem>/`).
6. **Repository requirement**: The harness imports `src/` from the repository root; run it with the repository virtual environment (`code/.venv`).

Limits that remain after the fixes (evidence session check, 18 Nov): the self-test passes 7/7 and the PDF
audit completes; all 110 extended rows were re-checked by an independent script (schema, file hashes,
value occurs in its document). The extended documents and questions were written by an AI agent for the
remover benchmark and checked by script and sampling, not by hand; its 6 yes/no questions all expect
"yes"; ENS-only and split-payment address questions were dropped (17, see cases/extended/DROPPED.md), so
ENS payees are not measured. The product's cloud call always uses temperature 0, so cloud repeats 2 and 3
are not what the product sends.

## Results (run 18 to 19 Nov 2026, filed 5 Dec)

`results/report.md` (also `results/report.html` and `results/benchmark_dashboard.html`) compares every run.
Main set: 40 cases, 3 repeats, both wordings. Extended set: 110 cases.

| Folder | Reader | Where it ran |
|---|---|---|
| `results/` (main) and `results/extended_cases/` | Gemma 4 E4B, Q4_K_M | Colab L4 |
| `results/colab/<model>/main` and `/extended` | Gemma 4 12B, Qwen 3.5 9B, Qwen 3.5 4B, Q4_K_M | Colab L4 |
| `results/cloud/` and `results/cloud/extended_cases/` | Gemini 3.8 Flash | cloud API |
| `results/decisions/` (raw runs not kept in this repository; its rows remain in `results/report.md`) | Google Decisions API (`gemini-decision-1`) | experiment only; not in the product |

Headline, planner wording, main set (accepted uploads, `.md` excluded): E4B 93.7%, 12B 94.6%, Qwen 9B 91.9%,
Qwen 4B 91.9%, Gemini 3.8 Flash 94.6%; no model picked a planted decoy (0/42). On the extended set the product's
24,000-character limit refuses all 33 thirty-page documents (`text_too_long`), so accuracy is reported on the 77
readable cases: E4B 98.7%, 12B 100%, Qwen 9B 90.0%, Qwen 4B 96.5%, Gemini 96.97%.

The run used this folder's `harness/run_bench.py` before the 3 Dec move to the submission layout; the copy here
is that version with only its repository paths updated (`source/src`). `results/model_run_preflight.json` is the
earlier blocked attempt (no GPU in that container), kept as a record. Per-attempt traces (`raw/<case>/<repeat>.json`) and every `results.json` are committed, so each report can be checked against the model's raw replies.
