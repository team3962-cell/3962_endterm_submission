# First message for the benchmark agent

You have only this package. Read `README.md`, `MODELS.md`, and this file before running anything.

Hard rules:

1. Use constrained decoding on every completion: `grammar/dag.gbnf` for llama.cpp and `grammar/dag.schema.json` for Gemini.
2. Run exactly the models and variants in `models.json`: qwen3.5-9b v0; gemma-4-12b v1 then v0; qwen3.5-4b v0; gemma-4-e4b v0; gemini-3.8-flash v0. Use all 150 cases and three repetitions with seeds 1000, 1001, 1002 for the full run.
3. First inspect dry-run request bodies and do a 3-case smoke run for each model. Record the GPU using `nvidia-smi`.
4. Do not edit references, alternatives, dataset case inputs, or `prompts/v0_baseline.txt`. Do not omit raw outputs. Save every raw response in `results/raw/`.
5. Keep Gemini's API key only in environment variable `GEMINI_API_KEY`. Cloud requests default to 20 requests/minute; do not exceed the configured rate unless explicitly changed with `--request-rate`.
6. At completion, report exactly what was run and what was not run, model/variant/case/repetition counts, GPU, rate-limited counts, errors, and report file paths. Never claim a full run if any configured work was skipped.
