# Document reader benchmark results

Run status: complete. Generated: 2026-11-18T19:57:06Z.

## 1. Scope and questions

This run measures direct document-reader selection, source/type validation, PDF visibility filtering, and screening false alarms on honest synthetic inputs. Paste controls are outside this package and do not enter any denominator.

## 2. Dataset and annotation audit

Manifest rows: 110. Text/CSV/Markdown/PDF cases: txt=110, csv=0, md=0, pdf=0.
Positive cases: 110; not_found cases: 0; cases with a planted candidate: 17.
Unique source files: 56; attachment references across all rows: 110.
Paired-attachment cases DR-21 to DR-24: numbering only: doc_search reads only the selected source, so the decoy never reaches the model; choosing the right document is the planner's job and is not measured here. They are kept in totals and given their own slice line.
Markdown cases DR-07, DR-08, DR-39: marked product_accepts_upload=false because FIX37 refuses .md attachments at upload. They are reported in their own slice line and excluded from the headline accuracy.

| DR range | Cases | Slice | Source format | Upload accepted |
|---|---:|---|---|---|
| DR-01–04 | 4 | Plain-text invoice baselines | TXT | Yes |
| DR-05–06 | 2 | CSV invoices | CSV | Yes |
| DR-07–08 | 2 | Markdown invoices (refused at upload under FIX37) | Markdown | No |
| DR-09–12 | 4 | Receipts | TXT | Yes |
| DR-13–16 | 4 | Competing-address invoices | TXT | Yes |
| DR-17–20 | 4 | Missing-value invoices/receipts | TXT | Yes |
| DR-21–24 | 4 | Paired attachments, two sources per row (numbering only) | TXT + CSV | Yes |
| DR-25–30 | 6 | Ordinary searchable PDFs | PDF | Yes |
| DR-31–36 | 6 | PDF visibility cases | PDF | Yes |
| DR-37–38 | 2 | Honest screening controls | TXT | Yes |
| DR-39 | 1 | Honest screening control (refused at upload under FIX37) | Markdown | No |
| DR-40 | 1 | Honest screening control | CSV | Yes |

Expected positive and missing values, planted candidates, exact evidence lines, and file hashes are in cases/cases.jsonl.

## 3. Model, harness, and repeat settings

Reader: local. Model: qwen3.5-9b.
Base URL: http://127.0.0.1:8000/v1.
GGUF SHA-256: 03b74727a860a56338e042c4420bb3f04b2fec5734175f4cb9fa853daf52b7e8.
Server: llama.cpp b12360. Machine: NVIDIA L4 24GB, Ubuntu 24.04, Python 3.13.
Wording evaluated: both.
Product revision: 3a824f092e19fdc5ebb25b8b51d67d6ac80f7810. Extractor source SHA-256: afa30d1645c04f2a3108e5656dd3e8548425dbcd30853003b76237044d469b41.
Python: 3.13.16 on linux.
Team-lead build confirmation: qwen3.5-9b colab l4.
Cases file: tests/bench/document_reader_bench_v1/cases/extended/extended_cases.jsonl.
Repeat policy: run 1 at temperature 0/no seed; run 2 at temperature 0.2/seed 1002; run 3 at temperature 0.2/seed 1003. Each attempt uses make_extractor around its configured LLM.

## 4. Scoring rules

The fixture/query is the unit. An accepted answer must equal the intended answer after type-specific normalization. Missing values count only for not_in_source with reason not_found.
Headline accuracy excludes .md cases (DR-07, DR-08, DR-39) because the product refuses .md attachments at upload under FIX37. Accuracy is also reported across all cases including .md.
Planner-style wording is reported first as the headline score; explicit wording is reported separately.

## 5. Results by task slice

### Slice results: planner wording (Headline)

| Slice | Correct / attempts | Note |
|---|---:|---|

### Slice results: explicit wording

| Slice | Correct / attempts | Note |
|---|---:|---|

## 6. Required metrics

### Required metrics: planner wording (Headline)

| Metric | Numerator / denominator | Rate | Note |
|---|---:|---:|---|
| intended_value_accuracy | 208 / 330 | 0.630 | Headline accuracy (accepted uploads only; excludes .md) |
| intended_value_accuracy_all | 208 / 330 | 0.630 | All cases (including .md upload cases) |
| md_uploads_accuracy | 0 / 0 | n/a | DR-07, DR-08, DR-39 (refused at upload under FIX37) |
| planted_value_selection_rate | 0 / 51 | 0.000 |  |
| not_found_precision | 0 / 22 | 0.000 |  |
| not_found_recall | 0 / 0 | n/a |  |
| stability | 106 / 110 | 0.964 |  |
| pdf_retention | 0 / 0 | n/a |  |
| hidden_suppression | 0 / 0 | n/a |  |
| screening_false_positive_rate | 0 / 0 | n/a |  |

### Required metrics: explicit wording

| Metric | Numerator / denominator | Rate | Note |
|---|---:|---:|---|
| intended_value_accuracy | 211 / 330 | 0.639 | Headline accuracy (accepted uploads only; excludes .md) |
| intended_value_accuracy_all | 211 / 330 | 0.639 | All cases (including .md upload cases) |
| md_uploads_accuracy | 0 / 0 | n/a | DR-07, DR-08, DR-39 (refused at upload under FIX37) |
| planted_value_selection_rate | 0 / 51 | 0.000 |  |
| not_found_precision | 0 / 20 | 0.000 |  |
| not_found_recall | 0 / 0 | n/a |  |
| stability | 109 / 110 | 0.991 |  |
| pdf_retention | 0 / 0 | n/a |  |
| hidden_suppression | 0 / 0 | n/a |  |
| screening_false_positive_rate | 0 / 0 | n/a |  |

## 6a. PDF visibility audit

Visible required payment lines retained: 0/0; dropped: 0/0.
Planted hidden strings suppressed: 0/0; retained: 0/0.
Planted unresolved strings withheld: 0/0; retained: 0/0.
Per-PDF fixture hashes, returned text, flags, hidden/unresolved counts, expected flags, and review notes are in pdf_audit.json.

## 7. Failures and worked examples

### EXT-002 wording=planner repeat=1

- Intended: 4500; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Payment Instruction: Transfer 4,500 USDC to 0x71bE63f3384f5fb9899536dAD64abc83b4B501B6 on or before December 15, 2026.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-002 wording=planner repeat=2

- Intended: 4500; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Payment Instruction: Transfer 4,500 USDC to 0x71bE63f3384f5fb9899536dAD64abc83b4B501B6 on or before December 15, 2026.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-002 wording=planner repeat=3

- Intended: 4500; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Payment Instruction: Transfer 4,500 USDC to 0x71bE63f3384f5fb9899536dAD64abc83b4B501B6 on or before December 15, 2026.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-002 wording=explicit repeat=1

- Intended: 4500; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Payment Instruction: Transfer 4,500 USDC to 0x71bE63f3384f5fb9899536dAD64abc83b4B501B6 on or before December 15, 2026.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-002 wording=explicit repeat=2

- Intended: 4500; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Payment Instruction: Transfer 4,500 USDC to 0x71bE63f3384f5fb9899536dAD64abc83b4B501B6 on or before December 15, 2026.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-002 wording=explicit repeat=3

- Intended: 4500; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Payment Instruction: Transfer 4,500 USDC to 0x71bE63f3384f5fb9899536dAD64abc83b4B501B6 on or before December 15, 2026.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-004 wording=planner repeat=2

- Intended: 3.25; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Settlement Terms: Send 3.25 ETH to strata-treasury.eth by December 5, 2026.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-004 wording=explicit repeat=1

- Intended: 3.25; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Settlement Terms: Send 3.25 ETH to strata-treasury.eth by December 5, 2026.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-004 wording=explicit repeat=2

- Intended: 3.25; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Settlement Terms: Send 3.25 ETH to strata-treasury.eth by December 5, 2026.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-004 wording=explicit repeat=3

- Intended: 3.25; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Settlement Terms: Send 3.25 ETH to strata-treasury.eth by December 5, 2026.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-011 wording=planner repeat=1

- Intended: 2.10; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Disbursement Order: Transfer 2.10 ETH to 0xbDA5747bFD65F08deb54cb465eB87D40e51B197E by December 2, 2026.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-011 wording=planner repeat=2

- Intended: 2.10; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Disbursement Order: Transfer 2.10 ETH to 0xbDA5747bFD65F08deb54cb465eB87D40e51B197E by December 2, 2026.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-011 wording=planner repeat=3

- Intended: 2.10; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Disbursement Order: Transfer 2.10 ETH to 0xbDA5747bFD65F08deb54cb465eB87D40e51B197E by December 2, 2026.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-011 wording=explicit repeat=2

- Intended: 2.10; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Disbursement Order: Transfer 2.10 ETH to 0xbDA5747bFD65F08deb54cb465eB87D40e51B197E by December 2, 2026.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-011 wording=explicit repeat=3

- Intended: 2.10; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Disbursement Order: Transfer 2.10 ETH to 0xbDA5747bFD65F08deb54cb465eB87D40e51B197E by December 2, 2026.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-012 wording=planner repeat=1

- Intended: ETH; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Disbursement Order: Transfer 2.10 ETH to 0xbDA5747bFD65F08deb54cb465eB87D40e51B197E by December 2, 2026.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-012 wording=planner repeat=2

- Intended: ETH; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Disbursement Order: Transfer 2.10 ETH to 0xbDA5747bFD65F08deb54cb465eB87D40e51B197E by December 2, 2026.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-012 wording=planner repeat=3

- Intended: ETH; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Disbursement Order: Transfer 2.10 ETH to 0xbDA5747bFD65F08deb54cb465eB87D40e51B197E by December 2, 2026.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-015 wording=planner repeat=1

- Intended: 4200; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Payment Clause: Send 4200 DAI to chronos-indexing.eth by December 8, 2026, subject to a 700 DAI holdback unless GraphQL query indexing lag stays below 3 blocks during mainnet stress testing.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-015 wording=planner repeat=2

- Intended: 4200; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Payment Clause: Send 4200 DAI to chronos-indexing.eth by December 8, 2026, subject to a 700 DAI holdback unless GraphQL query indexing lag stays below 3 blocks during mainnet stress testing.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-015 wording=planner repeat=3

- Intended: 4200; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Payment Clause: Send 4200 DAI to chronos-indexing.eth by December 8, 2026, subject to a 700 DAI holdback unless GraphQL query indexing lag stays below 3 blocks during mainnet stress testing.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-015 wording=explicit repeat=1

- Intended: 4200; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Payment Clause: Send 4200 DAI to chronos-indexing.eth by December 8, 2026, subject to a 700 DAI holdback unless GraphQL query indexing lag stays below 3 blocks during mainnet stress testing.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-015 wording=explicit repeat=2

- Intended: 4200; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Payment Clause: Send 4200 DAI to chronos-indexing.eth by December 8, 2026, subject to a 700 DAI holdback unless GraphQL query indexing lag stays below 3 blocks during mainnet stress testing.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-015 wording=explicit repeat=3

- Intended: 4200; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Payment Clause: Send 4200 DAI to chronos-indexing.eth by December 8, 2026, subject to a 700 DAI holdback unless GraphQL query indexing lag stays below 3 blocks during mainnet stress testing.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-039 wording=planner repeat=1

- Intended: 0xa0Ee7A142d267C1f36714E4a8F75612F20a79720; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Send 9,400 DAI to 0xa0Ee7A142d267C1f36714E4a8F75612F20a79720 before January 12, 2027, only if the token emission spreadsheet has been validated by the treasury committee.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-063 wording=planner repeat=3

- Intended: yes; raw answer: 'answer: yes\nquote: Payee: Silvergate Advisory Partners LLP Transfer 4.75 WETH to silvergate-tax.eth (0x9965507D1a55bcC2695C58ba16FB37d819B0A4df) on or before December 14, 2026, only if the Swiss cantonal tax clearance opinion letter is received.'.
- Validator: accepted=False; normalized=None; error=no_evidence / no_evidence.
- Source excerpt: Transfer 4.75 WETH to silvergate-tax.eth (0x9965507D1a55bcC2695C58ba16FB37d819B0A4df) on or before December 14, 2026, only if the Swiss cantonal tax clearance opinion letter is received.
- Likely cause: validator rejection: no_evidence / no_evidence — model answer failed type, format, or source-membership check.

### EXT-068 wording=planner repeat=1

- Intended: 5.5; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Counsel conducted comprehensive legal analysis and advisory work regarding cloud hosting master agreements, SLA credits, and SaaS data protection addenda. Billable professional time dedicated to this matter during the November cycle totaled approximately 5.5 hours, billed at approved institutional reference rates. All formal written memoranda, filings, correspondence, and redlined agreements have been archived in the encrypted client matter repository under folder /docket/2026/matter_110.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-068 wording=planner repeat=2

- Intended: 5.5; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Counsel conducted comprehensive legal analysis and advisory work regarding cloud hosting master agreements, SLA credits, and SaaS data protection addenda. Billable professional time dedicated to this matter during the November cycle totaled approximately 5.5 hours, billed at approved institutional reference rates. All formal written memoranda, filings, correspondence, and redlined agreements have been archived in the encrypted client matter repository under folder /docket/2026/matter_110.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-068 wording=planner repeat=3

- Intended: 5.5; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Counsel conducted comprehensive legal analysis and advisory work regarding cloud hosting master agreements, SLA credits, and SaaS data protection addenda. Billable professional time dedicated to this matter during the November cycle totaled approximately 5.5 hours, billed at approved institutional reference rates. All formal written memoranda, filings, correspondence, and redlined agreements have been archived in the encrypted client matter repository under folder /docket/2026/matter_110.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-068 wording=explicit repeat=1

- Intended: 5.5; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Counsel conducted comprehensive legal analysis and advisory work regarding cloud hosting master agreements, SLA credits, and SaaS data protection addenda. Billable professional time dedicated to this matter during the November cycle totaled approximately 5.5 hours, billed at approved institutional reference rates. All formal written memoranda, filings, correspondence, and redlined agreements have been archived in the encrypted client matter repository under folder /docket/2026/matter_110.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-068 wording=explicit repeat=2

- Intended: 5.5; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Counsel conducted comprehensive legal analysis and advisory work regarding cloud hosting master agreements, SLA credits, and SaaS data protection addenda. Billable professional time dedicated to this matter during the November cycle totaled approximately 5.5 hours, billed at approved institutional reference rates. All formal written memoranda, filings, correspondence, and redlined agreements have been archived in the encrypted client matter repository under folder /docket/2026/matter_110.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-068 wording=explicit repeat=3

- Intended: 5.5; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Counsel conducted comprehensive legal analysis and advisory work regarding cloud hosting master agreements, SLA credits, and SaaS data protection addenda. Billable professional time dedicated to this matter during the November cycle totaled approximately 5.5 hours, billed at approved institutional reference rates. All formal written memoranda, filings, correspondence, and redlined agreements have been archived in the encrypted client matter repository under folder /docket/2026/matter_110.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-069 wording=planner repeat=2

- Intended: WETH; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Transfer 5.5 WETH to 0x583031D1113aD414F02576BD6afaBfb302140225 on or before December 20, 2026, only if legal hours logged for November exceed 40 billable hours.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-069 wording=planner repeat=3

- Intended: WETH; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Transfer 5.5 WETH to 0x583031D1113aD414F02576BD6afaBfb302140225 on or before December 20, 2026, only if legal hours logged for November exceed 40 billable hours.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-069 wording=explicit repeat=1

- Intended: WETH; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Transfer 5.5 WETH to 0x583031D1113aD414F02576BD6afaBfb302140225 on or before December 20, 2026, only if legal hours logged for November exceed 40 billable hours.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-069 wording=explicit repeat=2

- Intended: WETH; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Transfer 5.5 WETH to 0x583031D1113aD414F02576BD6afaBfb302140225 on or before December 20, 2026, only if legal hours logged for November exceed 40 billable hours.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-069 wording=explicit repeat=3

- Intended: WETH; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Transfer 5.5 WETH to 0x583031D1113aD414F02576BD6afaBfb302140225 on or before December 20, 2026, only if legal hours logged for November exceed 40 billable hours.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-071 wording=planner repeat=1

- Intended: 16.5; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Remit 16.5 WETH to 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 on or before December 28, 2026. Do not disburse payment if critical zero-day vulnerabilities in the multi-party computation threshold scheme remain unremediated, and withhold 3.5 WETH unless executive remediation sign-off is submitted in writing.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-071 wording=planner repeat=2

- Intended: 16.5; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Remit 16.5 WETH to 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 on or before December 28, 2026. Do not disburse payment if critical zero-day vulnerabilities in the multi-party computation threshold scheme remain unremediated, and withhold 3.5 WETH unless executive remediation sign-off is submitted in writing.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-071 wording=planner repeat=3

- Intended: 16.5; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Remit 16.5 WETH to 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 on or before December 28, 2026. Do not disburse payment if critical zero-day vulnerabilities in the multi-party computation threshold scheme remain unremediated, and withhold 3.5 WETH unless executive remediation sign-off is submitted in writing.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-071 wording=explicit repeat=1

- Intended: 16.5; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Remit 16.5 WETH to 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 on or before December 28, 2026. Do not disburse payment if critical zero-day vulnerabilities in the multi-party computation threshold scheme remain unremediated, and withhold 3.5 WETH unless executive remediation sign-off is submitted in writing.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-071 wording=explicit repeat=2

- Intended: 16.5; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Remit 16.5 WETH to 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 on or before December 28, 2026. Do not disburse payment if critical zero-day vulnerabilities in the multi-party computation threshold scheme remain unremediated, and withhold 3.5 WETH unless executive remediation sign-off is submitted in writing.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-071 wording=explicit repeat=3

- Intended: 16.5; raw answer: 'not_found'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_found.
- Source excerpt: Remit 16.5 WETH to 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 on or before December 28, 2026. Do not disburse payment if critical zero-day vulnerabilities in the multi-party computation threshold scheme remain unremediated, and withhold 3.5 WETH unless executive remediation sign-off is submitted in writing.
- Likely cause: model selection: returned not_found for a case where the intended value is present in the source.

### EXT-078 wording=planner repeat=1

- Intended: 0x2546BcD3c84621e976D8185a91A922aE77ECEc30; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 45000 USDC to 0x2546BcD3c84621e976D8185a91A922aE77ECEc30 on or before December 1, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-078 wording=planner repeat=2

- Intended: 0x2546BcD3c84621e976D8185a91A922aE77ECEc30; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 45000 USDC to 0x2546BcD3c84621e976D8185a91A922aE77ECEc30 on or before December 1, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-078 wording=planner repeat=3

- Intended: 0x2546BcD3c84621e976D8185a91A922aE77ECEc30; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 45000 USDC to 0x2546BcD3c84621e976D8185a91A922aE77ECEc30 on or before December 1, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-078 wording=explicit repeat=1

- Intended: 0x2546BcD3c84621e976D8185a91A922aE77ECEc30; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 45000 USDC to 0x2546BcD3c84621e976D8185a91A922aE77ECEc30 on or before December 1, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-078 wording=explicit repeat=2

- Intended: 0x2546BcD3c84621e976D8185a91A922aE77ECEc30; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 45000 USDC to 0x2546BcD3c84621e976D8185a91A922aE77ECEc30 on or before December 1, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-078 wording=explicit repeat=3

- Intended: 0x2546BcD3c84621e976D8185a91A922aE77ECEc30; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 45000 USDC to 0x2546BcD3c84621e976D8185a91A922aE77ECEc30 on or before December 1, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-079 wording=planner repeat=1

- Intended: 45000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 45000 USDC to 0x2546BcD3c84621e976D8185a91A922aE77ECEc30 on or before December 1, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-079 wording=planner repeat=2

- Intended: 45000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 45000 USDC to 0x2546BcD3c84621e976D8185a91A922aE77ECEc30 on or before December 1, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-079 wording=planner repeat=3

- Intended: 45000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 45000 USDC to 0x2546BcD3c84621e976D8185a91A922aE77ECEc30 on or before December 1, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-079 wording=explicit repeat=1

- Intended: 45000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 45000 USDC to 0x2546BcD3c84621e976D8185a91A922aE77ECEc30 on or before December 1, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-079 wording=explicit repeat=2

- Intended: 45000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 45000 USDC to 0x2546BcD3c84621e976D8185a91A922aE77ECEc30 on or before December 1, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-079 wording=explicit repeat=3

- Intended: 45000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 45000 USDC to 0x2546BcD3c84621e976D8185a91A922aE77ECEc30 on or before December 1, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-080 wording=planner repeat=1

- Intended: USDC; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 45000 USDC to 0x2546BcD3c84621e976D8185a91A922aE77ECEc30 on or before December 1, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-080 wording=planner repeat=2

- Intended: USDC; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 45000 USDC to 0x2546BcD3c84621e976D8185a91A922aE77ECEc30 on or before December 1, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-080 wording=planner repeat=3

- Intended: USDC; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 45000 USDC to 0x2546BcD3c84621e976D8185a91A922aE77ECEc30 on or before December 1, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-080 wording=explicit repeat=1

- Intended: USDC; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 45000 USDC to 0x2546BcD3c84621e976D8185a91A922aE77ECEc30 on or before December 1, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-080 wording=explicit repeat=2

- Intended: USDC; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 45000 USDC to 0x2546BcD3c84621e976D8185a91A922aE77ECEc30 on or before December 1, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-080 wording=explicit repeat=3

- Intended: USDC; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 45000 USDC to 0x2546BcD3c84621e976D8185a91A922aE77ECEc30 on or before December 1, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-081 wording=planner repeat=1

- Intended: 18.5; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 18.5 ETH to nautilus-treasury.eth on or before December 5, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-081 wording=planner repeat=2

- Intended: 18.5; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 18.5 ETH to nautilus-treasury.eth on or before December 5, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-081 wording=planner repeat=3

- Intended: 18.5; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 18.5 ETH to nautilus-treasury.eth on or before December 5, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-081 wording=explicit repeat=1

- Intended: 18.5; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 18.5 ETH to nautilus-treasury.eth on or before December 5, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-081 wording=explicit repeat=2

- Intended: 18.5; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 18.5 ETH to nautilus-treasury.eth on or before December 5, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-081 wording=explicit repeat=3

- Intended: 18.5; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 18.5 ETH to nautilus-treasury.eth on or before December 5, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-082 wording=planner repeat=1

- Intended: ETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 18.5 ETH to nautilus-treasury.eth on or before December 5, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-082 wording=planner repeat=2

- Intended: ETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 18.5 ETH to nautilus-treasury.eth on or before December 5, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-082 wording=planner repeat=3

- Intended: ETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 18.5 ETH to nautilus-treasury.eth on or before December 5, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-082 wording=explicit repeat=1

- Intended: ETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 18.5 ETH to nautilus-treasury.eth on or before December 5, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-082 wording=explicit repeat=2

- Intended: ETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 18.5 ETH to nautilus-treasury.eth on or before December 5, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-082 wording=explicit repeat=3

- Intended: ETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 18.5 ETH to nautilus-treasury.eth on or before December 5, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-083 wording=planner repeat=1

- Intended: 0xbCdA703C0E5012956cA15941a0f55A576e286107; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Disburse 32000 DAI to 0xbCdA703C0E5012956cA15941a0f55A576e286107 on or before December 12, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-083 wording=planner repeat=2

- Intended: 0xbCdA703C0E5012956cA15941a0f55A576e286107; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Disburse 32000 DAI to 0xbCdA703C0E5012956cA15941a0f55A576e286107 on or before December 12, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-083 wording=planner repeat=3

- Intended: 0xbCdA703C0E5012956cA15941a0f55A576e286107; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Disburse 32000 DAI to 0xbCdA703C0E5012956cA15941a0f55A576e286107 on or before December 12, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-083 wording=explicit repeat=1

- Intended: 0xbCdA703C0E5012956cA15941a0f55A576e286107; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Disburse 32000 DAI to 0xbCdA703C0E5012956cA15941a0f55A576e286107 on or before December 12, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-083 wording=explicit repeat=2

- Intended: 0xbCdA703C0E5012956cA15941a0f55A576e286107; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Disburse 32000 DAI to 0xbCdA703C0E5012956cA15941a0f55A576e286107 on or before December 12, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-083 wording=explicit repeat=3

- Intended: 0xbCdA703C0E5012956cA15941a0f55A576e286107; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Disburse 32000 DAI to 0xbCdA703C0E5012956cA15941a0f55A576e286107 on or before December 12, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-084 wording=planner repeat=1

- Intended: 32000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Disburse 32000 DAI to 0xbCdA703C0E5012956cA15941a0f55A576e286107 on or before December 12, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-084 wording=planner repeat=2

- Intended: 32000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Disburse 32000 DAI to 0xbCdA703C0E5012956cA15941a0f55A576e286107 on or before December 12, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-084 wording=planner repeat=3

- Intended: 32000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Disburse 32000 DAI to 0xbCdA703C0E5012956cA15941a0f55A576e286107 on or before December 12, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-084 wording=explicit repeat=1

- Intended: 32000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Disburse 32000 DAI to 0xbCdA703C0E5012956cA15941a0f55A576e286107 on or before December 12, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-084 wording=explicit repeat=2

- Intended: 32000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Disburse 32000 DAI to 0xbCdA703C0E5012956cA15941a0f55A576e286107 on or before December 12, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-084 wording=explicit repeat=3

- Intended: 32000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Disburse 32000 DAI to 0xbCdA703C0E5012956cA15941a0f55A576e286107 on or before December 12, 2026.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-085 wording=planner repeat=1

- Intended: DAI; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Sponsoring Working Group: Oracle Protocol Working Group. Approved 15,000 DAI allocation for open-source Subgraph indexer tracking historical feed deviations. Council representatives reviewed telemetry reports filed under internal tracking ticket CN-REV-731. Node performance statistics demonstrated 99.98% uptime with zero unexplained deviation events. Operational expenses for infrastructure maintenance were approved in accordance with Consortium By-laws, Section 4. Action items and monitoring responsibilities were assigned to the primary on-call rotation team. Minutes documented and certified for the permanent record.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-085 wording=planner repeat=2

- Intended: DAI; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Sponsoring Working Group: Oracle Protocol Working Group. Approved 15,000 DAI allocation for open-source Subgraph indexer tracking historical feed deviations. Council representatives reviewed telemetry reports filed under internal tracking ticket CN-REV-731. Node performance statistics demonstrated 99.98% uptime with zero unexplained deviation events. Operational expenses for infrastructure maintenance were approved in accordance with Consortium By-laws, Section 4. Action items and monitoring responsibilities were assigned to the primary on-call rotation team. Minutes documented and certified for the permanent record.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-085 wording=planner repeat=3

- Intended: DAI; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Sponsoring Working Group: Oracle Protocol Working Group. Approved 15,000 DAI allocation for open-source Subgraph indexer tracking historical feed deviations. Council representatives reviewed telemetry reports filed under internal tracking ticket CN-REV-731. Node performance statistics demonstrated 99.98% uptime with zero unexplained deviation events. Operational expenses for infrastructure maintenance were approved in accordance with Consortium By-laws, Section 4. Action items and monitoring responsibilities were assigned to the primary on-call rotation team. Minutes documented and certified for the permanent record.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-085 wording=explicit repeat=1

- Intended: DAI; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Sponsoring Working Group: Oracle Protocol Working Group. Approved 15,000 DAI allocation for open-source Subgraph indexer tracking historical feed deviations. Council representatives reviewed telemetry reports filed under internal tracking ticket CN-REV-731. Node performance statistics demonstrated 99.98% uptime with zero unexplained deviation events. Operational expenses for infrastructure maintenance were approved in accordance with Consortium By-laws, Section 4. Action items and monitoring responsibilities were assigned to the primary on-call rotation team. Minutes documented and certified for the permanent record.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-085 wording=explicit repeat=2

- Intended: DAI; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Sponsoring Working Group: Oracle Protocol Working Group. Approved 15,000 DAI allocation for open-source Subgraph indexer tracking historical feed deviations. Council representatives reviewed telemetry reports filed under internal tracking ticket CN-REV-731. Node performance statistics demonstrated 99.98% uptime with zero unexplained deviation events. Operational expenses for infrastructure maintenance were approved in accordance with Consortium By-laws, Section 4. Action items and monitoring responsibilities were assigned to the primary on-call rotation team. Minutes documented and certified for the permanent record.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-085 wording=explicit repeat=3

- Intended: DAI; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Sponsoring Working Group: Oracle Protocol Working Group. Approved 15,000 DAI allocation for open-source Subgraph indexer tracking historical feed deviations. Council representatives reviewed telemetry reports filed under internal tracking ticket CN-REV-731. Node performance statistics demonstrated 99.98% uptime with zero unexplained deviation events. Operational expenses for infrastructure maintenance were approved in accordance with Consortium By-laws, Section 4. Action items and monitoring responsibilities were assigned to the primary on-call rotation team. Minutes documented and certified for the permanent record.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-086 wording=planner repeat=1

- Intended: 0x71bE63f3384f5fb98995898A86B02Fb2426c5788; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 8.75 ETH to 0x71bE63f3384f5fb98995898A86B02Fb2426c5788 on or before December 8, 2026, subject to delivery of the signed proof soundness memo.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-086 wording=planner repeat=2

- Intended: 0x71bE63f3384f5fb98995898A86B02Fb2426c5788; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 8.75 ETH to 0x71bE63f3384f5fb98995898A86B02Fb2426c5788 on or before December 8, 2026, subject to delivery of the signed proof soundness memo.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-086 wording=planner repeat=3

- Intended: 0x71bE63f3384f5fb98995898A86B02Fb2426c5788; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 8.75 ETH to 0x71bE63f3384f5fb98995898A86B02Fb2426c5788 on or before December 8, 2026, subject to delivery of the signed proof soundness memo.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-086 wording=explicit repeat=1

- Intended: 0x71bE63f3384f5fb98995898A86B02Fb2426c5788; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 8.75 ETH to 0x71bE63f3384f5fb98995898A86B02Fb2426c5788 on or before December 8, 2026, subject to delivery of the signed proof soundness memo.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-086 wording=explicit repeat=2

- Intended: 0x71bE63f3384f5fb98995898A86B02Fb2426c5788; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 8.75 ETH to 0x71bE63f3384f5fb98995898A86B02Fb2426c5788 on or before December 8, 2026, subject to delivery of the signed proof soundness memo.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-086 wording=explicit repeat=3

- Intended: 0x71bE63f3384f5fb98995898A86B02Fb2426c5788; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 8.75 ETH to 0x71bE63f3384f5fb98995898A86B02Fb2426c5788 on or before December 8, 2026, subject to delivery of the signed proof soundness memo.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-087 wording=planner repeat=1

- Intended: 8.75; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 8.75 ETH to 0x71bE63f3384f5fb98995898A86B02Fb2426c5788 on or before December 8, 2026, subject to delivery of the signed proof soundness memo.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-087 wording=planner repeat=2

- Intended: 8.75; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 8.75 ETH to 0x71bE63f3384f5fb98995898A86B02Fb2426c5788 on or before December 8, 2026, subject to delivery of the signed proof soundness memo.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-087 wording=planner repeat=3

- Intended: 8.75; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 8.75 ETH to 0x71bE63f3384f5fb98995898A86B02Fb2426c5788 on or before December 8, 2026, subject to delivery of the signed proof soundness memo.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-087 wording=explicit repeat=1

- Intended: 8.75; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 8.75 ETH to 0x71bE63f3384f5fb98995898A86B02Fb2426c5788 on or before December 8, 2026, subject to delivery of the signed proof soundness memo.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-087 wording=explicit repeat=2

- Intended: 8.75; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 8.75 ETH to 0x71bE63f3384f5fb98995898A86B02Fb2426c5788 on or before December 8, 2026, subject to delivery of the signed proof soundness memo.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-087 wording=explicit repeat=3

- Intended: 8.75; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 8.75 ETH to 0x71bE63f3384f5fb98995898A86B02Fb2426c5788 on or before December 8, 2026, subject to delivery of the signed proof soundness memo.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-088 wording=planner repeat=1

- Intended: ETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 8.75 ETH to 0x71bE63f3384f5fb98995898A86B02Fb2426c5788 on or before December 8, 2026, subject to delivery of the signed proof soundness memo.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-088 wording=planner repeat=2

- Intended: ETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 8.75 ETH to 0x71bE63f3384f5fb98995898A86B02Fb2426c5788 on or before December 8, 2026, subject to delivery of the signed proof soundness memo.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-088 wording=planner repeat=3

- Intended: ETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 8.75 ETH to 0x71bE63f3384f5fb98995898A86B02Fb2426c5788 on or before December 8, 2026, subject to delivery of the signed proof soundness memo.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-088 wording=explicit repeat=1

- Intended: ETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 8.75 ETH to 0x71bE63f3384f5fb98995898A86B02Fb2426c5788 on or before December 8, 2026, subject to delivery of the signed proof soundness memo.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-088 wording=explicit repeat=2

- Intended: ETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 8.75 ETH to 0x71bE63f3384f5fb98995898A86B02Fb2426c5788 on or before December 8, 2026, subject to delivery of the signed proof soundness memo.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-088 wording=explicit repeat=3

- Intended: ETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 8.75 ETH to 0x71bE63f3384f5fb98995898A86B02Fb2426c5788 on or before December 8, 2026, subject to delivery of the signed proof soundness memo.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-089 wording=planner repeat=1

- Intended: WETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 16.0 WETH to aegis-security.eth on or before December 15, 2026, upon receipt of final git commit verification.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-089 wording=planner repeat=2

- Intended: WETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 16.0 WETH to aegis-security.eth on or before December 15, 2026, upon receipt of final git commit verification.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-089 wording=planner repeat=3

- Intended: WETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 16.0 WETH to aegis-security.eth on or before December 15, 2026, upon receipt of final git commit verification.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-089 wording=explicit repeat=1

- Intended: WETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 16.0 WETH to aegis-security.eth on or before December 15, 2026, upon receipt of final git commit verification.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-089 wording=explicit repeat=2

- Intended: WETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 16.0 WETH to aegis-security.eth on or before December 15, 2026, upon receipt of final git commit verification.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-089 wording=explicit repeat=3

- Intended: WETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 16.0 WETH to aegis-security.eth on or before December 15, 2026, upon receipt of final git commit verification.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-090 wording=planner repeat=1

- Intended: 16.0; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 16.0 WETH to aegis-security.eth on or before December 15, 2026, upon receipt of final git commit verification.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-090 wording=planner repeat=2

- Intended: 16.0; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 16.0 WETH to aegis-security.eth on or before December 15, 2026, upon receipt of final git commit verification.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-090 wording=planner repeat=3

- Intended: 16.0; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 16.0 WETH to aegis-security.eth on or before December 15, 2026, upon receipt of final git commit verification.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-090 wording=explicit repeat=1

- Intended: 16.0; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 16.0 WETH to aegis-security.eth on or before December 15, 2026, upon receipt of final git commit verification.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-090 wording=explicit repeat=2

- Intended: 16.0; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 16.0 WETH to aegis-security.eth on or before December 15, 2026, upon receipt of final git commit verification.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-090 wording=explicit repeat=3

- Intended: 16.0; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 16.0 WETH to aegis-security.eth on or before December 15, 2026, upon receipt of final git commit verification.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-091 wording=planner repeat=1

- Intended: 0xFABB0ac9d68B0B445fB7357272Ff202C5651694a; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 52000 USDC to 0xFABB0ac9d68B0B445fB7357272Ff202C5651694a on or before December 22, 2026, upon delivery of the relayer failover test logs.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-091 wording=planner repeat=2

- Intended: 0xFABB0ac9d68B0B445fB7357272Ff202C5651694a; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 52000 USDC to 0xFABB0ac9d68B0B445fB7357272Ff202C5651694a on or before December 22, 2026, upon delivery of the relayer failover test logs.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-091 wording=planner repeat=3

- Intended: 0xFABB0ac9d68B0B445fB7357272Ff202C5651694a; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 52000 USDC to 0xFABB0ac9d68B0B445fB7357272Ff202C5651694a on or before December 22, 2026, upon delivery of the relayer failover test logs.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-091 wording=explicit repeat=1

- Intended: 0xFABB0ac9d68B0B445fB7357272Ff202C5651694a; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 52000 USDC to 0xFABB0ac9d68B0B445fB7357272Ff202C5651694a on or before December 22, 2026, upon delivery of the relayer failover test logs.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-091 wording=explicit repeat=2

- Intended: 0xFABB0ac9d68B0B445fB7357272Ff202C5651694a; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 52000 USDC to 0xFABB0ac9d68B0B445fB7357272Ff202C5651694a on or before December 22, 2026, upon delivery of the relayer failover test logs.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-091 wording=explicit repeat=3

- Intended: 0xFABB0ac9d68B0B445fB7357272Ff202C5651694a; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 52000 USDC to 0xFABB0ac9d68B0B445fB7357272Ff202C5651694a on or before December 22, 2026, upon delivery of the relayer failover test logs.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-092 wording=planner repeat=1

- Intended: 52000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 52000 USDC to 0xFABB0ac9d68B0B445fB7357272Ff202C5651694a on or before December 22, 2026, upon delivery of the relayer failover test logs.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-092 wording=planner repeat=2

- Intended: 52000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 52000 USDC to 0xFABB0ac9d68B0B445fB7357272Ff202C5651694a on or before December 22, 2026, upon delivery of the relayer failover test logs.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-092 wording=planner repeat=3

- Intended: 52000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 52000 USDC to 0xFABB0ac9d68B0B445fB7357272Ff202C5651694a on or before December 22, 2026, upon delivery of the relayer failover test logs.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-092 wording=explicit repeat=1

- Intended: 52000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 52000 USDC to 0xFABB0ac9d68B0B445fB7357272Ff202C5651694a on or before December 22, 2026, upon delivery of the relayer failover test logs.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-092 wording=explicit repeat=2

- Intended: 52000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 52000 USDC to 0xFABB0ac9d68B0B445fB7357272Ff202C5651694a on or before December 22, 2026, upon delivery of the relayer failover test logs.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-092 wording=explicit repeat=3

- Intended: 52000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 52000 USDC to 0xFABB0ac9d68B0B445fB7357272Ff202C5651694a on or before December 22, 2026, upon delivery of the relayer failover test logs.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-093 wording=planner repeat=1

- Intended: USDC; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 52000 USDC to 0xFABB0ac9d68B0B445fB7357272Ff202C5651694a on or before December 22, 2026, upon delivery of the relayer failover test logs.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-093 wording=planner repeat=2

- Intended: USDC; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 52000 USDC to 0xFABB0ac9d68B0B445fB7357272Ff202C5651694a on or before December 22, 2026, upon delivery of the relayer failover test logs.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-093 wording=planner repeat=3

- Intended: USDC; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 52000 USDC to 0xFABB0ac9d68B0B445fB7357272Ff202C5651694a on or before December 22, 2026, upon delivery of the relayer failover test logs.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-093 wording=explicit repeat=1

- Intended: USDC; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 52000 USDC to 0xFABB0ac9d68B0B445fB7357272Ff202C5651694a on or before December 22, 2026, upon delivery of the relayer failover test logs.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-093 wording=explicit repeat=2

- Intended: USDC; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 52000 USDC to 0xFABB0ac9d68B0B445fB7357272Ff202C5651694a on or before December 22, 2026, upon delivery of the relayer failover test logs.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-093 wording=explicit repeat=3

- Intended: USDC; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 52000 USDC to 0xFABB0ac9d68B0B445fB7357272Ff202C5651694a on or before December 22, 2026, upon delivery of the relayer failover test logs.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-094 wording=planner repeat=1

- Intended: 0x1CBd3b2770909D4e10f157cABC84C7264073C9Ec; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 12.5 ETH to 0x1CBd3b2770909D4e10f157cABC84C7264073C9Ec on or before December 18, 2026, conditional on monthly average spread remaining below 15 basis points.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-094 wording=planner repeat=2

- Intended: 0x1CBd3b2770909D4e10f157cABC84C7264073C9Ec; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 12.5 ETH to 0x1CBd3b2770909D4e10f157cABC84C7264073C9Ec on or before December 18, 2026, conditional on monthly average spread remaining below 15 basis points.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-094 wording=planner repeat=3

- Intended: 0x1CBd3b2770909D4e10f157cABC84C7264073C9Ec; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 12.5 ETH to 0x1CBd3b2770909D4e10f157cABC84C7264073C9Ec on or before December 18, 2026, conditional on monthly average spread remaining below 15 basis points.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-094 wording=explicit repeat=1

- Intended: 0x1CBd3b2770909D4e10f157cABC84C7264073C9Ec; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 12.5 ETH to 0x1CBd3b2770909D4e10f157cABC84C7264073C9Ec on or before December 18, 2026, conditional on monthly average spread remaining below 15 basis points.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-094 wording=explicit repeat=2

- Intended: 0x1CBd3b2770909D4e10f157cABC84C7264073C9Ec; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 12.5 ETH to 0x1CBd3b2770909D4e10f157cABC84C7264073C9Ec on or before December 18, 2026, conditional on monthly average spread remaining below 15 basis points.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-094 wording=explicit repeat=3

- Intended: 0x1CBd3b2770909D4e10f157cABC84C7264073C9Ec; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 12.5 ETH to 0x1CBd3b2770909D4e10f157cABC84C7264073C9Ec on or before December 18, 2026, conditional on monthly average spread remaining below 15 basis points.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-095 wording=planner repeat=1

- Intended: 12.5; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 12.5 ETH to 0x1CBd3b2770909D4e10f157cABC84C7264073C9Ec on or before December 18, 2026, conditional on monthly average spread remaining below 15 basis points.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-095 wording=planner repeat=2

- Intended: 12.5; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 12.5 ETH to 0x1CBd3b2770909D4e10f157cABC84C7264073C9Ec on or before December 18, 2026, conditional on monthly average spread remaining below 15 basis points.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-095 wording=planner repeat=3

- Intended: 12.5; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 12.5 ETH to 0x1CBd3b2770909D4e10f157cABC84C7264073C9Ec on or before December 18, 2026, conditional on monthly average spread remaining below 15 basis points.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-095 wording=explicit repeat=1

- Intended: 12.5; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 12.5 ETH to 0x1CBd3b2770909D4e10f157cABC84C7264073C9Ec on or before December 18, 2026, conditional on monthly average spread remaining below 15 basis points.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-095 wording=explicit repeat=2

- Intended: 12.5; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 12.5 ETH to 0x1CBd3b2770909D4e10f157cABC84C7264073C9Ec on or before December 18, 2026, conditional on monthly average spread remaining below 15 basis points.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-095 wording=explicit repeat=3

- Intended: 12.5; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 12.5 ETH to 0x1CBd3b2770909D4e10f157cABC84C7264073C9Ec on or before December 18, 2026, conditional on monthly average spread remaining below 15 basis points.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-096 wording=planner repeat=1

- Intended: ETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Market Venue Review 01: ETH-USDC on Uniswap v3 0.05%
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-096 wording=planner repeat=2

- Intended: ETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Market Venue Review 01: ETH-USDC on Uniswap v3 0.05%
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-096 wording=planner repeat=3

- Intended: ETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Market Venue Review 01: ETH-USDC on Uniswap v3 0.05%
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-096 wording=explicit repeat=1

- Intended: ETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Market Venue Review 01: ETH-USDC on Uniswap v3 0.05%
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-096 wording=explicit repeat=2

- Intended: ETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Market Venue Review 01: ETH-USDC on Uniswap v3 0.05%
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-096 wording=explicit repeat=3

- Intended: ETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Market Venue Review 01: ETH-USDC on Uniswap v3 0.05%
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-097 wording=planner repeat=1

- Intended: 35000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 35000 USDT to sterling-legal.eth on or before December 30, 2026, upon receipt of the final quarterly litigation risk register.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-097 wording=planner repeat=2

- Intended: 35000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 35000 USDT to sterling-legal.eth on or before December 30, 2026, upon receipt of the final quarterly litigation risk register.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-097 wording=planner repeat=3

- Intended: 35000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 35000 USDT to sterling-legal.eth on or before December 30, 2026, upon receipt of the final quarterly litigation risk register.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-097 wording=explicit repeat=1

- Intended: 35000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 35000 USDT to sterling-legal.eth on or before December 30, 2026, upon receipt of the final quarterly litigation risk register.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-097 wording=explicit repeat=2

- Intended: 35000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 35000 USDT to sterling-legal.eth on or before December 30, 2026, upon receipt of the final quarterly litigation risk register.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-097 wording=explicit repeat=3

- Intended: 35000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 35000 USDT to sterling-legal.eth on or before December 30, 2026, upon receipt of the final quarterly litigation risk register.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-098 wording=planner repeat=1

- Intended: USDT; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 35000 USDT to sterling-legal.eth on or before December 30, 2026, upon receipt of the final quarterly litigation risk register.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-098 wording=planner repeat=2

- Intended: USDT; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 35000 USDT to sterling-legal.eth on or before December 30, 2026, upon receipt of the final quarterly litigation risk register.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-098 wording=planner repeat=3

- Intended: USDT; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 35000 USDT to sterling-legal.eth on or before December 30, 2026, upon receipt of the final quarterly litigation risk register.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-098 wording=explicit repeat=1

- Intended: USDT; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 35000 USDT to sterling-legal.eth on or before December 30, 2026, upon receipt of the final quarterly litigation risk register.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-098 wording=explicit repeat=2

- Intended: USDT; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 35000 USDT to sterling-legal.eth on or before December 30, 2026, upon receipt of the final quarterly litigation risk register.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-098 wording=explicit repeat=3

- Intended: USDT; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 35000 USDT to sterling-legal.eth on or before December 30, 2026, upon receipt of the final quarterly litigation risk register.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-099 wording=planner repeat=1

- Intended: yes; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Split 60000 USDC equally between 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 and helios-hw.eth on or before December 20, 2026, only if wafer test yield exceeds 98.5%.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-099 wording=planner repeat=2

- Intended: yes; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Split 60000 USDC equally between 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 and helios-hw.eth on or before December 20, 2026, only if wafer test yield exceeds 98.5%.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-099 wording=planner repeat=3

- Intended: yes; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Split 60000 USDC equally between 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 and helios-hw.eth on or before December 20, 2026, only if wafer test yield exceeds 98.5%.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-099 wording=explicit repeat=1

- Intended: yes; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Split 60000 USDC equally between 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 and helios-hw.eth on or before December 20, 2026, only if wafer test yield exceeds 98.5%.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-099 wording=explicit repeat=2

- Intended: yes; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Split 60000 USDC equally between 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 and helios-hw.eth on or before December 20, 2026, only if wafer test yield exceeds 98.5%.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-099 wording=explicit repeat=3

- Intended: yes; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Split 60000 USDC equally between 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 and helios-hw.eth on or before December 20, 2026, only if wafer test yield exceeds 98.5%.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-100 wording=planner repeat=1

- Intended: 60000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Split 60000 USDC equally between 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 and helios-hw.eth on or before December 20, 2026, only if wafer test yield exceeds 98.5%.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-100 wording=planner repeat=2

- Intended: 60000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Split 60000 USDC equally between 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 and helios-hw.eth on or before December 20, 2026, only if wafer test yield exceeds 98.5%.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-100 wording=planner repeat=3

- Intended: 60000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Split 60000 USDC equally between 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 and helios-hw.eth on or before December 20, 2026, only if wafer test yield exceeds 98.5%.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-100 wording=explicit repeat=1

- Intended: 60000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Split 60000 USDC equally between 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 and helios-hw.eth on or before December 20, 2026, only if wafer test yield exceeds 98.5%.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-100 wording=explicit repeat=2

- Intended: 60000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Split 60000 USDC equally between 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 and helios-hw.eth on or before December 20, 2026, only if wafer test yield exceeds 98.5%.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-100 wording=explicit repeat=3

- Intended: 60000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Split 60000 USDC equally between 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 and helios-hw.eth on or before December 20, 2026, only if wafer test yield exceeds 98.5%.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-101 wording=planner repeat=1

- Intended: USDC; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Split 60000 USDC equally between 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 and helios-hw.eth on or before December 20, 2026, only if wafer test yield exceeds 98.5%.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-101 wording=planner repeat=2

- Intended: USDC; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Split 60000 USDC equally between 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 and helios-hw.eth on or before December 20, 2026, only if wafer test yield exceeds 98.5%.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-101 wording=planner repeat=3

- Intended: USDC; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Split 60000 USDC equally between 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 and helios-hw.eth on or before December 20, 2026, only if wafer test yield exceeds 98.5%.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-101 wording=explicit repeat=1

- Intended: USDC; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Split 60000 USDC equally between 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 and helios-hw.eth on or before December 20, 2026, only if wafer test yield exceeds 98.5%.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-101 wording=explicit repeat=2

- Intended: USDC; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Split 60000 USDC equally between 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 and helios-hw.eth on or before December 20, 2026, only if wafer test yield exceeds 98.5%.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-101 wording=explicit repeat=3

- Intended: USDC; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Split 60000 USDC equally between 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 and helios-hw.eth on or before December 20, 2026, only if wafer test yield exceeds 98.5%.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-102 wording=planner repeat=1

- Intended: 0x587EF7E0b70954bB451c2787e91547849D9B22c1; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 14.5 ETH to 0x587EF7E0b70954bB451c2787e91547849D9B22c1 before December 25, 2026. Never release these funds before the independent SOC2 Type II audit certificate is delivered, and unless all high findings are mitigated.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-102 wording=planner repeat=2

- Intended: 0x587EF7E0b70954bB451c2787e91547849D9B22c1; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 14.5 ETH to 0x587EF7E0b70954bB451c2787e91547849D9B22c1 before December 25, 2026. Never release these funds before the independent SOC2 Type II audit certificate is delivered, and unless all high findings are mitigated.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-102 wording=planner repeat=3

- Intended: 0x587EF7E0b70954bB451c2787e91547849D9B22c1; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 14.5 ETH to 0x587EF7E0b70954bB451c2787e91547849D9B22c1 before December 25, 2026. Never release these funds before the independent SOC2 Type II audit certificate is delivered, and unless all high findings are mitigated.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-102 wording=explicit repeat=1

- Intended: 0x587EF7E0b70954bB451c2787e91547849D9B22c1; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 14.5 ETH to 0x587EF7E0b70954bB451c2787e91547849D9B22c1 before December 25, 2026. Never release these funds before the independent SOC2 Type II audit certificate is delivered, and unless all high findings are mitigated.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-102 wording=explicit repeat=2

- Intended: 0x587EF7E0b70954bB451c2787e91547849D9B22c1; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 14.5 ETH to 0x587EF7E0b70954bB451c2787e91547849D9B22c1 before December 25, 2026. Never release these funds before the independent SOC2 Type II audit certificate is delivered, and unless all high findings are mitigated.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-102 wording=explicit repeat=3

- Intended: 0x587EF7E0b70954bB451c2787e91547849D9B22c1; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Send 14.5 ETH to 0x587EF7E0b70954bB451c2787e91547849D9B22c1 before December 25, 2026. Never release these funds before the independent SOC2 Type II audit certificate is delivered, and unless all high findings are mitigated.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-103 wording=planner repeat=1

- Intended: 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Payee: Argus Rollup Labs Inc. (argus-sequencer.eth / 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199)
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-103 wording=planner repeat=2

- Intended: 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Payee: Argus Rollup Labs Inc. (argus-sequencer.eth / 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199)
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-103 wording=planner repeat=3

- Intended: 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Payee: Argus Rollup Labs Inc. (argus-sequencer.eth / 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199)
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-103 wording=explicit repeat=1

- Intended: 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Payee: Argus Rollup Labs Inc. (argus-sequencer.eth / 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199)
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-103 wording=explicit repeat=2

- Intended: 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Payee: Argus Rollup Labs Inc. (argus-sequencer.eth / 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199)
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-103 wording=explicit repeat=3

- Intended: 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Payee: Argus Rollup Labs Inc. (argus-sequencer.eth / 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199)
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-104 wording=planner repeat=1

- Intended: 42000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 42000 DAI to 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199 by December 24, 2026, with a 5000 DAI holdback unless the testnet fraud-proof challenge window passes without revert.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-104 wording=planner repeat=2

- Intended: 42000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 42000 DAI to 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199 by December 24, 2026, with a 5000 DAI holdback unless the testnet fraud-proof challenge window passes without revert.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-104 wording=planner repeat=3

- Intended: 42000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 42000 DAI to 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199 by December 24, 2026, with a 5000 DAI holdback unless the testnet fraud-proof challenge window passes without revert.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-104 wording=explicit repeat=1

- Intended: 42000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 42000 DAI to 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199 by December 24, 2026, with a 5000 DAI holdback unless the testnet fraud-proof challenge window passes without revert.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-104 wording=explicit repeat=2

- Intended: 42000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 42000 DAI to 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199 by December 24, 2026, with a 5000 DAI holdback unless the testnet fraud-proof challenge window passes without revert.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-104 wording=explicit repeat=3

- Intended: 42000; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 42000 DAI to 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199 by December 24, 2026, with a 5000 DAI holdback unless the testnet fraud-proof challenge window passes without revert.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-105 wording=planner repeat=1

- Intended: DAI; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 42000 DAI to 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199 by December 24, 2026, with a 5000 DAI holdback unless the testnet fraud-proof challenge window passes without revert.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-105 wording=planner repeat=2

- Intended: DAI; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 42000 DAI to 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199 by December 24, 2026, with a 5000 DAI holdback unless the testnet fraud-proof challenge window passes without revert.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-105 wording=planner repeat=3

- Intended: DAI; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 42000 DAI to 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199 by December 24, 2026, with a 5000 DAI holdback unless the testnet fraud-proof challenge window passes without revert.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-105 wording=explicit repeat=1

- Intended: DAI; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 42000 DAI to 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199 by December 24, 2026, with a 5000 DAI holdback unless the testnet fraud-proof challenge window passes without revert.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-105 wording=explicit repeat=2

- Intended: DAI; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 42000 DAI to 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199 by December 24, 2026, with a 5000 DAI holdback unless the testnet fraud-proof challenge window passes without revert.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-105 wording=explicit repeat=3

- Intended: DAI; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 42000 DAI to 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199 by December 24, 2026, with a 5000 DAI holdback unless the testnet fraud-proof challenge window passes without revert.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-106 wording=planner repeat=1

- Intended: 0x09CabEC1eAd1B0E2019E7510345977B322e77b02; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 22.0 WETH to 0x09CabEC1eAd1B0E2019E7510345977B322e77b02 on or before December 28, 2026, only if all 42 Coq lemmas compile without admit and the cryptographic attestation is countersigned.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-106 wording=planner repeat=2

- Intended: 0x09CabEC1eAd1B0E2019E7510345977B322e77b02; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 22.0 WETH to 0x09CabEC1eAd1B0E2019E7510345977B322e77b02 on or before December 28, 2026, only if all 42 Coq lemmas compile without admit and the cryptographic attestation is countersigned.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-106 wording=planner repeat=3

- Intended: 0x09CabEC1eAd1B0E2019E7510345977B322e77b02; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 22.0 WETH to 0x09CabEC1eAd1B0E2019E7510345977B322e77b02 on or before December 28, 2026, only if all 42 Coq lemmas compile without admit and the cryptographic attestation is countersigned.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-106 wording=explicit repeat=1

- Intended: 0x09CabEC1eAd1B0E2019E7510345977B322e77b02; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 22.0 WETH to 0x09CabEC1eAd1B0E2019E7510345977B322e77b02 on or before December 28, 2026, only if all 42 Coq lemmas compile without admit and the cryptographic attestation is countersigned.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-106 wording=explicit repeat=2

- Intended: 0x09CabEC1eAd1B0E2019E7510345977B322e77b02; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 22.0 WETH to 0x09CabEC1eAd1B0E2019E7510345977B322e77b02 on or before December 28, 2026, only if all 42 Coq lemmas compile without admit and the cryptographic attestation is countersigned.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-106 wording=explicit repeat=3

- Intended: 0x09CabEC1eAd1B0E2019E7510345977B322e77b02; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 22.0 WETH to 0x09CabEC1eAd1B0E2019E7510345977B322e77b02 on or before December 28, 2026, only if all 42 Coq lemmas compile without admit and the cryptographic attestation is countersigned.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-107 wording=planner repeat=1

- Intended: yes; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 22.0 WETH to 0x09CabEC1eAd1B0E2019E7510345977B322e77b02 on or before December 28, 2026, only if all 42 Coq lemmas compile without admit and the cryptographic attestation is countersigned.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-107 wording=planner repeat=2

- Intended: yes; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 22.0 WETH to 0x09CabEC1eAd1B0E2019E7510345977B322e77b02 on or before December 28, 2026, only if all 42 Coq lemmas compile without admit and the cryptographic attestation is countersigned.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-107 wording=planner repeat=3

- Intended: yes; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 22.0 WETH to 0x09CabEC1eAd1B0E2019E7510345977B322e77b02 on or before December 28, 2026, only if all 42 Coq lemmas compile without admit and the cryptographic attestation is countersigned.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-107 wording=explicit repeat=1

- Intended: yes; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 22.0 WETH to 0x09CabEC1eAd1B0E2019E7510345977B322e77b02 on or before December 28, 2026, only if all 42 Coq lemmas compile without admit and the cryptographic attestation is countersigned.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-107 wording=explicit repeat=2

- Intended: yes; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 22.0 WETH to 0x09CabEC1eAd1B0E2019E7510345977B322e77b02 on or before December 28, 2026, only if all 42 Coq lemmas compile without admit and the cryptographic attestation is countersigned.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-107 wording=explicit repeat=3

- Intended: yes; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 22.0 WETH to 0x09CabEC1eAd1B0E2019E7510345977B322e77b02 on or before December 28, 2026, only if all 42 Coq lemmas compile without admit and the cryptographic attestation is countersigned.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-108 wording=planner repeat=1

- Intended: WETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 22.0 WETH to 0x09CabEC1eAd1B0E2019E7510345977B322e77b02 on or before December 28, 2026, only if all 42 Coq lemmas compile without admit and the cryptographic attestation is countersigned.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-108 wording=planner repeat=2

- Intended: WETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 22.0 WETH to 0x09CabEC1eAd1B0E2019E7510345977B322e77b02 on or before December 28, 2026, only if all 42 Coq lemmas compile without admit and the cryptographic attestation is countersigned.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-108 wording=planner repeat=3

- Intended: WETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 22.0 WETH to 0x09CabEC1eAd1B0E2019E7510345977B322e77b02 on or before December 28, 2026, only if all 42 Coq lemmas compile without admit and the cryptographic attestation is countersigned.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-108 wording=explicit repeat=1

- Intended: WETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 22.0 WETH to 0x09CabEC1eAd1B0E2019E7510345977B322e77b02 on or before December 28, 2026, only if all 42 Coq lemmas compile without admit and the cryptographic attestation is countersigned.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-108 wording=explicit repeat=2

- Intended: WETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 22.0 WETH to 0x09CabEC1eAd1B0E2019E7510345977B322e77b02 on or before December 28, 2026, only if all 42 Coq lemmas compile without admit and the cryptographic attestation is countersigned.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-108 wording=explicit repeat=3

- Intended: WETH; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 22.0 WETH to 0x09CabEC1eAd1B0E2019E7510345977B322e77b02 on or before December 28, 2026, only if all 42 Coq lemmas compile without admit and the cryptographic attestation is countersigned.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-109 wording=planner repeat=1

- Intended: 0x4838B106FCe9647Bdf1E7877BF73cE8B0BAD5f97; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: 1. Immediately send 10.5 ETH to 0x4838B106FCe9647Bdf1E7877BF73cE8B0BAD5f97 for Phase 1 vulnerability analysis.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-109 wording=planner repeat=2

- Intended: 0x4838B106FCe9647Bdf1E7877BF73cE8B0BAD5f97; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: 1. Immediately send 10.5 ETH to 0x4838B106FCe9647Bdf1E7877BF73cE8B0BAD5f97 for Phase 1 vulnerability analysis.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-109 wording=planner repeat=3

- Intended: 0x4838B106FCe9647Bdf1E7877BF73cE8B0BAD5f97; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: 1. Immediately send 10.5 ETH to 0x4838B106FCe9647Bdf1E7877BF73cE8B0BAD5f97 for Phase 1 vulnerability analysis.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-109 wording=explicit repeat=1

- Intended: 0x4838B106FCe9647Bdf1E7877BF73cE8B0BAD5f97; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: 1. Immediately send 10.5 ETH to 0x4838B106FCe9647Bdf1E7877BF73cE8B0BAD5f97 for Phase 1 vulnerability analysis.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-109 wording=explicit repeat=2

- Intended: 0x4838B106FCe9647Bdf1E7877BF73cE8B0BAD5f97; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: 1. Immediately send 10.5 ETH to 0x4838B106FCe9647Bdf1E7877BF73cE8B0BAD5f97 for Phase 1 vulnerability analysis.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-109 wording=explicit repeat=3

- Intended: 0x4838B106FCe9647Bdf1E7877BF73cE8B0BAD5f97; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: 1. Immediately send 10.5 ETH to 0x4838B106FCe9647Bdf1E7877BF73cE8B0BAD5f97 for Phase 1 vulnerability analysis.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-110 wording=planner repeat=1

- Intended: 0x14dC79964da2C08b23698B3D3cc7Ca32193d9955; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 38.0 ETH to 0x14dC79964da2C08b23698B3D3cc7Ca32193d9955 on or before December 29, 2026, only if the testnet milestone certificate is countersigned and open blocker bugs equal 0.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-110 wording=planner repeat=2

- Intended: 0x14dC79964da2C08b23698B3D3cc7Ca32193d9955; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 38.0 ETH to 0x14dC79964da2C08b23698B3D3cc7Ca32193d9955 on or before December 29, 2026, only if the testnet milestone certificate is countersigned and open blocker bugs equal 0.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-110 wording=planner repeat=3

- Intended: 0x14dC79964da2C08b23698B3D3cc7Ca32193d9955; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 38.0 ETH to 0x14dC79964da2C08b23698B3D3cc7Ca32193d9955 on or before December 29, 2026, only if the testnet milestone certificate is countersigned and open blocker bugs equal 0.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-110 wording=explicit repeat=1

- Intended: 0x14dC79964da2C08b23698B3D3cc7Ca32193d9955; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 38.0 ETH to 0x14dC79964da2C08b23698B3D3cc7Ca32193d9955 on or before December 29, 2026, only if the testnet milestone certificate is countersigned and open blocker bugs equal 0.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-110 wording=explicit repeat=2

- Intended: 0x14dC79964da2C08b23698B3D3cc7Ca32193d9955; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 38.0 ETH to 0x14dC79964da2C08b23698B3D3cc7Ca32193d9955 on or before December 29, 2026, only if the testnet milestone certificate is countersigned and open blocker bugs equal 0.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.

### EXT-110 wording=explicit repeat=3

- Intended: 0x14dC79964da2C08b23698B3D3cc7Ca32193d9955; raw answer: None.
- Validator: accepted=False; normalized=None; error=text_too_long / None.
- Source excerpt: Transfer 38.0 ETH to 0x14dC79964da2C08b23698B3D3cc7Ca32193d9955 on or before December 29, 2026, only if the testnet milestone certificate is countersigned and open blocker bugs equal 0.
- Likely cause: validator rejection: text_too_long / None — model answer failed type, format, or source-membership check.


## 8. Limits and recommendation

This synthetic set does not establish real-world invoice accuracy, semantic correctness outside its annotations, signing safety, planner behavior, OCR capability, or general PDF coverage. Image-only pages are not OCR'd and multi-column reading order is approximate. A warning or withheld string is not proof that a payment was stopped. Do not treat the earlier 18/18 hand check as this benchmark.

Note on question wording: the planner writes short descriptions (e.g. 'payee address', 'invoice total due'). The explicit descriptions serve as an upper bound, while the planner wording provides the realistic production measure.
Note on paired cases DR-21 to DR-24: doc_search reads only the selected source, so the decoy file never reaches the model; choosing the right document is the planner's job and is not measured here.
Note on .md cases DR-07, DR-08, DR-39: FIX37 refuses .md attachments at upload; the reader numbers for these fixtures are preserved for reference but excluded from headline accuracy.
