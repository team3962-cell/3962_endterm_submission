# Result status

The CSV, JSON, PDF audit, and Markdown report are written by harness/run_bench.py. A blocked run records zero attempts with null rates; that means no model result was measured, not a pass.

Raw model traces are written under raw/DR-ID/1.json through raw/DR-ID/3.json only after real production-reader calls. No scripted answer is used as model evidence. The trace includes only synthetic fixtures, captured extractor request messages and raw model text, validator result or error, warning codes, hashes, timings, and run metadata.

The harness also writes pdf_audit.json after it can import the production default_doc_text function. It records source hashes, required lines, hidden and unresolved strings, visibility attributes, flags, and rendered-review notes. An unavailable runtime or PDF rejection is recorded as a blocker/error, not as a successful filter result.

model_run_preflight.json records the current Docker/model blockers separately from the successful PDF audit. It contains no model output and does not count as a benchmark attempt.
