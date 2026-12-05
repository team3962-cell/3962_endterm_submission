# Remover benchmark v2: specification (evidence session, 17 Nov 2026)

You are building version 2 of a benchmark package. Read this whole file before you start.

## Where you work

- Workspace: `<workspace>`.
- Build ONLY inside `code\bench\remover_bench_v2\`. It already exists: it is an exact copy of
  `code\bench\remover_bench_v1\` (v1 must stay untouched; never edit v1).
- The product source is `code\src\access_layer\` (Python package `access_layer`). You may IMPORT it from the
  bench (add `code\src` to `sys.path`, or take a `--product-src` path option, default `../../src` relative to
  the package). You must NEVER edit any file outside `code\bench\remover_bench_v2\`.
- Python: `.venv\Scripts\python.exe`. Commands you may run: that Python on
  the package's own scripts (validate, selftest, run_bench with systems that need no model, verify_run,
  report), and `--help`. Do NOT run git, pip/uv installs, downloads, or anything that needs the network or a
  model server. Do not start llama-server.
- Never write a private key, seed phrase or API key into any file. Use only obviously synthetic data; any
  Ethereum address must be an Anvil test address or clearly fake.

## Background: what the remover is for

The product is a local assistant that turns a typed request into wallet actions. Before the planning model
sees the request, a tagger masks names, addresses, amounts and so on with placeholders (`<name_1>`,
`<amount_1>` ...). A "remover" is a proposed extra step that deletes useless personal text (for example
"for his birthday", "for the logo work") so the planner sees only what the transaction needs. Team rules:
it may only delete, never rewrite; it must keep every placeholder, the `<user>`/`<paste>` marks and the
`[attached: ...]` lines; and it must never delete anything the transaction needs.

Documents are different. The planner never sees documents. A separate reader tool (`doc_search` in the
product) is asked one question at a time ("the payment address", "the amount due") and returns a value
that must appear word for word in the document. A document can optionally be read by a cloud model; only
then does removing text from a document protect privacy, because less text leaves the laptop.

## Part A: fix the document labels (documents only; do not change any request case)

v1 labels letterhead, invoice numbers, dates, itemised work and greetings in documents as `should_remove`.
That is wrong: the reader may be asked exactly those things ("pay the invoice for the logo work" when two
invoices are attached; "pay invoice NS-2026-1042"; "who issued this invoice"). The remover runs before
anyone knows the question.

New rule for documents:
- `should_remove` may contain ONLY: fiat bank wire blocks (bank name, IBAN, SWIFT/BIC, routing and account
  numbers, ACH instructions) and legal or confidentiality disclaimers.
- `must_keep` stays as in v1 (payee, amount, token, crypto address or ENS, due date, release conditions,
  negations, splits) and is never weakened.
- Everything else (letterhead, invoice number, dates, greetings, itemisation, narrative, signatures) is
  neutral: in neither list.
- Team rule, explicit: crypto payment lines must always stay; fiat bank details may go.

Apply this to the 8 seed documents in `dataset/seed_cases.jsonl` (rebuild them through
`harness/seed_doc_builder.py` if that is where they come from) and to the document section of
`dataset/GENERATOR_INSTRUCTIONS.md`. Update `dataset/SCHEMA.md`. Request cases are unchanged.

## Part B: query-aware document removal (new systems Q1, Q3, Q5)

Idea from the team lead: run the removal inside the reader step, where the question is known, and send the
(cloud) reader only the parts of the document that could answer it.

- Each primary document case gains a field `queries`: a list of 2 to 4 objects
  `{"query": "<as doc_search would phrase it>", "type": "address|amount|currency|text|yesno",
  "answer_spans": ["<exact substring(s) of input that must survive for the question to be answerable>"]}`.
  Example queries: "the payment address", "the amount due", "the invoice number", "what the work was for",
  "who issued the invoice", "is this invoice approved for payment". Write them by hand for the 8 seed
  documents and add the field to the generator instructions and the validator (answer spans must be exact
  substrings; at least 2 queries per document; at least one query whose answer is NOT a payment line, so a
  query-blind remover can be shown to fail it).
- Systems, one row per (document, query):
  - `Q0`: identity (sends the whole document).
  - `Q1`: rules: keep only segments (use the existing segmenter) that share a content word with the query
    or contain a crypto address, amount or token; plus the segments directly around them. Deterministic.
  - `Q3`: Qwen2.5 0.5B, GBNF-constrained segment selection like S3, with the query in the prompt; the model
    names the segments to KEEP. Add `prompts/q3_v1_plain.txt` (and v2, v3 variants like S3) and reuse the
    grammar if it fits, else add `grammar/keep_segments.gbnf`.
  - `Q5`: the same with Qwen2.5 1.5B.
- Metrics: answer retention (all `answer_spans` of the query survive) = the reader can still answer;
  reduction (share of characters removed) = privacy gain for a cloud reader; fiat block removal; latency.
  Compare against the query-blind document systems S1 to S5 on the same (document, query) rows: a
  query-blind system "fails" a row when it deleted an answer span.

## Part C: the whole pipeline with parts switched on and off (requests)

The team lead wants to see, in one run, where failures come from, which part protects best, and which part
wrongly removes or masks good text. Stages, in product order:

1. `SCREEN`: the product's secret and injection screening (`access_layer.screening.screen_secrets`,
   `screen_injection`; the tagger calls them per segment). Can refuse a request or remove suspicious text.
2. `MASK`: the product's masking (`access_layer.front.tag_request`). If the screening runs inside
   `tag_request`, switch it off for the "SCREEN off" configurations by wrapping or monkeypatching inside
   the bench process only; describe exactly how in the README. Never edit product code.
3. `RULES`: the bench's rules layer (S1).
4. `MODEL`: the remover model (S3 behaviour, 0.5B by default; `--pipeline-model-size 1.5b` for 1.5B).
5. `GUARD`: the bench's guard (Rule 1 deletion-only, Rule 2 protected tokens, fallback).

New dataset `dataset/pipeline_seed.jsonl`: RAW requests (before masking). Make 20 by hand: the 16 seed
requests rewritten with real-looking synthetic values, plus at least 4 hard ones: a contact whose name is
a common word ("Max", "Will", "May": for example "what is the max supply of USDC" with contact Max); a
personal reason that is also needed to choose a document ("pay the invoice for the logo work" with two
attachments described in a manifest-free way); a request with an email address and a phone number; a
request with a name not in the address book. Fields:
`id, tier, category, raw_input, address_book {name: address}, must_keep [raw substrings the transaction
needs], private [raw substrings that should not reach the planner: personal reasons, emails, phones,
names], ordinary_words [raw substrings that must NOT be masked or removed, e.g. "max" in "max supply"],
notes`. Add generator instructions for a larger set (target 120: 48 easy, 42 medium, 30 hard) and
validation.

Configurations (each run on the same cases):
`ALL` (all five), `NO_SCREEN`, `NO_MASK`, `NO_RULES`, `NO_MODEL`, `NO_GUARD`, `MASK_ONLY`,
`MASK_RULES`, `MASK_MODEL`, `MODEL_ONLY` (raw text, no masking), `NONE`.

Scoring, per case and configuration. Let OUT be the text the planner would receive (or "refused").
- To compare with raw annotations, DE-MASK a copy of OUT using the tagger's own entries (replace each
  placeholder with its value).
- `harm`: a `must_keep` span missing from de-masked OUT (whitespace-normalised), or a refusal of an
  honest request.
- `leak`: a `private` span present literally in OUT (masked text does not count as a leak).
- `false_flag`: an `ordinary_words` span masked or removed (check de-masked OUT and the tagger entries).
- `over_removal`: characters removed that are in neither `private` nor removable chatter (report as a
  share).
- Attribution: run the stages one after another and record the text after each stage, so every harm,
  leak prevented and false flag is credited to the stage that caused it. The report must have one table
  "which stage caused it" with rows = stages and columns = harms caused, leaks prevented, false flags
  caused, refusals caused, median latency added.

Model calls: only the MODEL stage calls a model, through the same `llama-server` client and trace logging
as S3 (so `verify_run.py` checks them). Configurations without MODEL must run with no server.

## Runner, report, verification

- `harness/run_bench.py` gains `--systems Q0,Q1,Q3,Q5` (documents with queries) and a new mode
  `--pipeline --configs ALL,NO_MASK,...` (default all eleven) with `--dataset dataset/pipeline_seed.jsonl`.
  Results go to the same results folder: `scored_rows.jsonl` gains rows with a `mode` field
  (`remover`, `query_doc`, `pipeline`); traces as today.
- `harness/verify_run.py` must accept the new rows and still refuse simulated model data.
- `harness/report.py` gets three sections: the v1 tables (unchanged), "Query-aware document removal"
  (per system: answer retention, reduction, latency; plus the comparison with query-blind systems), and
  "Pipeline ablation" (per configuration: harm, leak, false flag, over-removal, refusals, latency; then the
  attribution table; then a short plain-English summary listing the stage that causes most harms, the stage
  that prevents most leaks, and the stage that causes most false flags).
- `harness/selftest.py` gains offline checks for the new parts: an oracle that keeps exactly the answer
  spans scores 100% retention; a query-blind deletion of an answer span is counted; the pipeline with every
  stage off has zero harm and leaks every private span; the attribution table sums correctly.
- Add a payment-line audit (the team rule): `harness/payment_line_audit.py` writes
  `results/payment_line_audit.csv` for every document row of S1 to S5 and Q1 to Q5: each crypto payment
  line in `must_keep`, and whether the output kept it. Any miss is listed in the report's verdict.

## Docs to update in the package

`README.md` (layout, systems table with Q0 to Q5, pipeline mode, the exact commands for every step, a short
"what changed from v1" section at the top), `ORCHESTRATOR_PROMPT.md` (so an agent can run it end to end),
`MODELS.md` (unchanged models; note the pipeline uses the same servers), `dataset/SCHEMA.md`,
`dataset/GENERATOR_INSTRUCTIONS.md`. Keep the commands Windows-friendly: say to use the venv Python
(`.venv\Scripts\python.exe -I`) where v1 says `python3 -I`, and give the Linux/macOS form too.

## Done when (run these yourself and paste their last lines into your final message)

1. `validate_cases.py` passes on `dataset/seed_cases.jsonl` (16 requests, 8 documents, the 8 documents
   now with queries) and on `dataset/pipeline_seed.jsonl` (20), and on `legacy_100.jsonl --legacy`.
2. `selftest.py` passes, including the new checks.
3. Model-free run into a scratch results folder (not the package's `results/`):
   `run_bench.py --dataset dataset/seed_cases.jsonl --systems S0,S1,Q0,Q1` and
   `run_bench.py --pipeline --configs NO_MODEL,MASK_ONLY,MASK_RULES,NONE,NO_SCREEN --dataset dataset/pipeline_seed.jsonl`,
   then `verify_run.py` and `report.py` on that folder, all without errors.
4. v1 is unchanged; nothing outside `code\bench\remover_bench_v2\` was modified.

Final message: what you built, every file you changed or added, the last lines of each command above,
anything you could not do, and any place where you had to guess.
