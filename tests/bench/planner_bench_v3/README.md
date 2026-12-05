# Planner benchmark v3

This folder is the complete run package. Use Python 3.13 (tested; 3.11+ minimum) and a llama.cpp b12360 server for local models. The runner needs `requests` and `PyYAML`, normally present in the provided environment. Gemini uses the OpenAI-compatible endpoint in `models.json` and reads its key from `GEMINI_API_KEY` (environment only; never save it to a file).

## 1. Prepare a local model

Download the exact model file in `models.json` from its listed Hugging Face repository and verify the recorded SHA256. Start llama-server with the model's `server_flags`, preserving `--parallel 1 -c 65536`. Constrained decoding with `grammar/dag.gbnf` is mandatory on every local completion.

## 2. Inspect dry runs first

Record the GPU used by running `nvidia-smi` and saving its output with the run notes. For each of the five model IDs, run:

```bash
python harness/run_bench.py --model MODEL_ID --dry-run --cases dataset/seed_cases.jsonl
```

Inspect the printed request body. It must contain the complete system prompt as the first message, then the case input; Gemini's JSON schema constraint or local GBNF grammar must be present. Dry run sends no request. Then make a small real 3-case run per model by passing a three-line JSONL subset as `--cases` and `--reps 1`; record the subset used. Do not edit references or `prompts/v0_baseline.txt`.

## 3. Full benchmark

Run each configured model once:

```bash
python harness/run_bench.py --model qwen3.5-9b
python harness/run_bench.py --model gemma-4-12b
python harness/run_bench.py --model qwen3.5-4b
python harness/run_bench.py --model gemma-4-e4b
python harness/run_bench.py --model gemini-3.8-flash
```

The configured matrix and three repetitions (seeds 1000–1002) are read from `models.json`. Cloud models default to 20 requests per minute; adjust with `--request-rate`. HTTP 429/503 retries use exponential backoff and `Retry-After`; cases exhausted after eight tries are recorded `rate_limited`. Runs resume by skipping saved raw responses. Every raw response is saved under `results/raw/`.

Generate reports with `python harness/report.py --results-dir results --rescore`. Do not edit expected answers, alternatives, or v0. The final run note must state exactly what was run, what was not run, the GPU, and any rate-limited cases.
