# Harness

`run_bench.py` runs one configured model and its fixed variants from `models.json`. Each run uses all selected cases, three repetitions by default, and seeds 1000, 1001, and 1002. Local calls use `dag.gbnf`; Gemini calls use the JSON schema. The Gemini API key is read from `GEMINI_API_KEY` and is never written to disk.

Start with `--dry-run` to inspect a request body without sending it. Cloud requests are paced at 20 per minute by default (`--request-rate` changes that rate). HTTP 429/503 responses use exponential backoff with jitter, honor `Retry-After`, and become `rate_limited` after eight attempts. Existing raw case files are skipped to allow resuming.

`score.py` checks protocol validity, current checker validity, exact correctness, and the acceptable signing-step lens. `report.py` aggregates the saved records into summary/per-case CSV and Markdown reports, including complexity and routing threshold tables.
