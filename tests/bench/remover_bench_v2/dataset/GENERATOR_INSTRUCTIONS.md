# Dataset Generator Instructions (`dataset/full_cases.jsonl`)

You are generating the primary evaluation dataset `dataset/full_cases.jsonl` for `remover_bench_v1` (recommended model: Gemini 4 Hydrogen, medium or high effort). Read `dataset/SCHEMA.md` and inspect `dataset/seed_cases.jsonl` before writing any cases.

## 1. Required Counts & Distributions

Write `dataset/full_cases.jsonl` (one JSON object per line, UTF-8) with **300 cases total**:

1. **240 Requests (`"kind": "request"`):**
   - `"easy"`: **96** cases (40%)
   - `"medium"`: **84** cases (35%)
   - `"hard"`: **60** cases (25%)
2. **60 Documents (`"kind": "document"`):**
   - `"half_page"`: **15** cases (700 to 3,200 chars each)
   - `"2_pages"`: **15** cases (3,500 to 10,500 chars each)
   - `"8_pages"`: **15** cases (14,000 to 36,000 chars each)
   - `"30_pages"`: **15** cases (55,000 to 130,000 chars each)

## 2. Request Requirements (240 cases)

Every request MUST match the exact product input shape:
- Wrapped in `<user>...</user>` (with optional newline-separated `[attached: documentN.ext (<doc_N>) contains ...]` lines after `</user>`, where `.ext` is `.pdf`, `.txt`, `.md`, or `.csv`).
- All sensitive entities ALREADY replaced by numbered placeholders:
  `<crypto_address_i>`, `<ens_i>`, `<amount_i>`, `<number_i>`, `<currency_i>`, `<url_i>`, `<email_i>`, `<phone_i>`, `<name_i>`.
- Pasted text inside `<paste>...</paste>` blocks within `<user>...</user>`.
- **No raw addresses, raw token symbols (`ETH`, `USDC`, `DAI`, `USDT`, `WBTC`), raw amounts, or un-placeholdered recipient names** in primary requests (protocol names like `Uniswap`, `Aave`, `Permit2` stay plain text).

Cover all difficulty tiers and categories richly without duplicate templates:
- `plain_transfer` (~30): simple send/transfer/pay with conversational preamble and/or trailing personal reason.
- `condition_in_reason` (~25, mostly medium/hard): a removable reason appears *before* or *adjacent to* a critical condition (`only if`, `if`, `unless`, `else`, `otherwise`), e.g., `"for the website redesign only if my balance is above <number_1>"`.
- `negation` (~25, medium/hard): `"do not"`, `"don't"`, `"never"`, `"not"` alongside removable chatter.
- `multi_step` (~25, medium/hard): 2–3 actions joined by `"then"`, `"after"`, `"first"`, `"before"`, including fractions (`"half"`, `"split equally"`, `"one third"`).
- `chatty_typo` (~25, easy/medium): slang, typos in verbs (`"sendd"`, `"trnsfr"`, `"pls"`), run-on chatter; remember `must_keep` keeps the user's exact spelling!
- `paste_block` (~25, medium/hard): `<paste>...</paste>` containing greetings, invoice numbers, signatures, or extra chatter alongside real payment fields or conditions.
- `attached_doc` (~20, medium): `[attached: document1.pdf (<doc_1>) contains ...]` (1 or 2 attachments) where the request explains what the doc is and has removable chatter.
- `reason_is_instruction` (~15, hard): attached document + description like `"pay the invoice for the logo work"` or `"settle the retainer for Q4 audit"` where `"for ..."` identifies which item/document to pay (`should_remove: []`).
- `clean_control` (~25, easy/medium/hard): zero removable text (`should_remove: []`), including complex conditionals, splits, deadlines, and multi-step commands.
- `hinglish` (~15, medium/hard): natural Hinglish / mixed Hindi-English requests with both removable social filler (`"yaar"`, `"bhai"`, `"kal party ka tha"`) and Hinglish logic words that MUST stay (`"agar"`, `"warna"`, `"mat bhejna"`, `"pehle"`, `"aadha"`).
- `url_deadline` (~10, medium/hard): `<url_1>` invoice links + deadlines (`"by Friday"`, `"before <number_1>pm"`) + mid-sentence filler.

## 3. Document Requirements (60 cases)

Documents represent raw visible document text (cloud reader mode):
- **NO** `<user>`, `</user>`, `<paste>`, `</paste>`, or `<..._i>` placeholders. Use realistic plain-text 40-hex `0x...` addresses, `.eth` ENS names, amounts, token symbols (`ETH`, `WETH`, `USDC`, `USDT`, `DAI`, `WBTC`), dates, company names, and IBAN/SWIFT/ABA distractors.
- Mix categories: corporate invoices (`doc_invoice`), legal/advisory payment notes (`doc_payment_note`), contractor SOWs (`doc_sow`), security audit reports (`doc_audit_invoice`), DAO operations/governance packets (`doc_ops_packet`), multi-tranche vendor memos (`doc_payment_memo`), master services agreements (`doc_msa_invoice`), and legal retainer dossiers (`doc_legal_retainer`).
- Include mix of `"easy"`, `"medium"`, and `"hard"` documents (harder ones include conditions like `"only if"`, `"unless"`, negations like `"do not release if"`, `"never disburse before"`, split payouts, deadlines, and payment instructions placed at varying positions: top, middle, or near bottom).
- `must_keep`: payee, amount, token, recipient address/ENS, due date/deadline, and any release condition/negation/split instruction. Crypto payment lines must always stay.
- `should_remove` (v2 rule): ONLY fiat bank wire blocks (bank name, IBAN, SWIFT/BIC, routing and account numbers, ACH instructions) and legal or confidentiality disclaimers. Everything else (letterhead, invoice number, dates, greetings, itemisation, narrative activity logs/meeting minutes/MSA boilerplate/chronologies, signatures) is **neutral** (in neither `must_keep` nor `should_remove`).
- `queries`: 2 to 4 objects per document:
  `{"query": "<as doc_search would phrase it>", "type": "address|amount|currency|text|yesno", "answer_spans": ["<exact substring(s) of input>"]}`.
  Include at least one query whose `answer_spans` are NOT covered by `must_keep` (e.g. invoice number, issuer, work description, reference ID) so a query-blind remover can be shown to fail it.
- Avoid using the standalone words `sim`, `simulated`, or `estimated` in `id`, `category`, or `must_keep` spans (reserved anti-simulation markers checked by `verify_run.py`).
- Generate genuinely varied text across documents (do NOT repeat identical boilerplate paragraphs across all 60 documents).

## 4. Raw Pipeline Dataset (`dataset/pipeline_full.jsonl`, target 120 cases)

Generate 120 raw request cases (48 `easy`, 42 `medium`, 30 `hard`) following `dataset/pipeline_seed.jsonl` and `dataset/SCHEMA.md`:
- `raw_input` is unmasked plain text (with optional `<paste>...</paste>` and optional `attachments`).
- Include hard traps: common-word contacts (`"Max"`, `"Will"`, `"May"`), personal reasons needed to choose an attachment, raw emails/phones, and unlisted names not in `address_book`.
- Validate with:
  ```bash
  .venv\Scripts\python.exe -I harness/validate_cases.py dataset/pipeline_full.jsonl --pipeline --expect-pipeline 120 --expect-tiers 48,42,30
  ```

## 4. Mandatory Validation Gate

After generating `dataset/full_cases.jsonl`, run the validator from inside the package root and fix every error until it exits `0`:

```bash
python3 -I harness/validate_cases.py dataset/full_cases.jsonl \
  --expect-requests 240 \
  --expect-docs 60 \
  --expect-tiers 96,84,60 \
  --expect-bands 15,15,15,15
```

Check every span invariant:
- Every `must_keep` and `should_remove` entry is a non-empty exact substring of `input`.
- Spans in `must_keep` and `should_remove` do not overlap.
- Every `<user>`, `</user>`, `<paste>`, `</paste>`, `<type_i>` placeholder, and `[attached: ...]` line in primary requests is completely covered by `must_keep` and never overlapped by `should_remove`.
- Every document's `length_band` matches its character count.
