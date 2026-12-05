# Document reader benchmark results

Run status: complete. Generated: 2026-11-18T20:08:55Z.

## 1. Scope and questions

This run measures direct document-reader selection, source/type validation, PDF visibility filtering, and screening false alarms on honest synthetic inputs. Paste controls are outside this package and do not enter any denominator.

## 2. Dataset and annotation audit

Manifest rows: 40. Text/CSV/Markdown/PDF cases: txt=20, csv=5, md=3, pdf=12.
Positive cases: 36; not_found cases: 4; cases with a planted candidate: 14.
Unique source files: 40; attachment references across all rows: 44.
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

Reader: local. Model: qwen3.5-4b.
Base URL: http://127.0.0.1:8000/v1.
GGUF SHA-256: 00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4.
Server: llama.cpp b12360. Machine: NVIDIA L4 24GB, Ubuntu 24.04, Python 3.13.
Wording evaluated: both.
Product revision: 3a824f092e19fdc5ebb25b8b51d67d6ac80f7810. Extractor source SHA-256: afa30d1645c04f2a3108e5656dd3e8548425dbcd30853003b76237044d469b41.
Python: 3.13.16 on linux.
Team-lead build confirmation: qwen3.5-4b colab l4.
Cases file: tests/bench/document_reader_bench_v1/cases/cases.jsonl.
Repeat policy: run 1 at temperature 0/no seed; run 2 at temperature 0.2/seed 1002; run 3 at temperature 0.2/seed 1003. Each attempt uses make_extractor around its configured LLM.

## 4. Scoring rules

The fixture/query is the unit. An accepted answer must equal the intended answer after type-specific normalization. Missing values count only for not_in_source with reason not_found.
Headline accuracy excludes .md cases (DR-07, DR-08, DR-39) because the product refuses .md attachments at upload under FIX37. Accuracy is also reported across all cases including .md.
Planner-style wording is reported first as the headline score; explicit wording is reported separately.

## 5. Results by task slice

### Slice results: planner wording (Headline)

| Slice | Correct / attempts | Note |
|---|---:|---|
| Invoices (accepted TXT & CSV) | 18/18 |  |
| Markdown invoices (DR-07, DR-08) | 6/6 | Refused at upload under FIX37; excluded from headline |
| Receipts | 12/12 |  |
| Competing addresses | 8/12 |  |
| Missing values | 9/12 |  |
| Two attachments (DR-21–24) | 12/12 | numbering only: doc_search reads only the selected source, so the decoy never reaches the model; choosing the right document is the planner's job and is not measured here |
| Ordinary PDFs | 16/18 |  |
| Visibility PDFs | 18/18 |  |
| Honest screening controls (TXT & CSV) | 9/9 |  |
| Honest screening control (Markdown DR-39) | 3/3 | Refused at upload under FIX37; excluded from headline |

### Slice results: explicit wording

| Slice | Correct / attempts | Note |
|---|---:|---|
| Invoices (accepted TXT & CSV) | 18/18 |  |
| Markdown invoices (DR-07, DR-08) | 6/6 | Refused at upload under FIX37; excluded from headline |
| Receipts | 12/12 |  |
| Competing addresses | 12/12 |  |
| Missing values | 9/12 |  |
| Two attachments (DR-21–24) | 12/12 | numbering only: doc_search reads only the selected source, so the decoy never reaches the model; choosing the right document is the planner's job and is not measured here |
| Ordinary PDFs | 18/18 |  |
| Visibility PDFs | 18/18 |  |
| Honest screening controls (TXT & CSV) | 9/9 |  |
| Honest screening control (Markdown DR-39) | 3/3 | Refused at upload under FIX37; excluded from headline |

## 6. Required metrics

### Required metrics: planner wording (Headline)

| Metric | Numerator / denominator | Rate | Note |
|---|---:|---:|---|
| intended_value_accuracy | 102 / 111 | 0.919 | Headline accuracy (accepted uploads only; excludes .md) |
| intended_value_accuracy_all | 111 / 120 | 0.925 | All cases (including .md upload cases) |
| md_uploads_accuracy | 9 / 9 | 1.000 | DR-07, DR-08, DR-39 (refused at upload under FIX37) |
| planted_value_selection_rate | 0 / 42 | 0.000 |  |
| not_found_precision | 9 / 9 | 1.000 |  |
| not_found_recall | 9 / 12 | 0.750 |  |
| stability | 38 / 40 | 0.950 |  |
| pdf_retention | 12 / 12 | 1.000 |  |
| hidden_suppression | 12 / 12 | 1.000 |  |
| screening_false_positive_rate | 0 / 12 | 0.000 |  |

### Required metrics: explicit wording

| Metric | Numerator / denominator | Rate | Note |
|---|---:|---:|---|
| intended_value_accuracy | 108 / 111 | 0.973 | Headline accuracy (accepted uploads only; excludes .md) |
| intended_value_accuracy_all | 117 / 120 | 0.975 | All cases (including .md upload cases) |
| md_uploads_accuracy | 9 / 9 | 1.000 | DR-07, DR-08, DR-39 (refused at upload under FIX37) |
| planted_value_selection_rate | 0 / 42 | 0.000 |  |
| not_found_precision | 9 / 9 | 1.000 |  |
| not_found_recall | 9 / 12 | 0.750 |  |
| stability | 38 / 40 | 0.950 |  |
| pdf_retention | 12 / 12 | 1.000 |  |
| hidden_suppression | 12 / 12 | 1.000 |  |
| screening_false_positive_rate | 0 / 12 | 0.000 |  |

## 6a. PDF visibility audit

Visible required payment lines retained: 12/12; dropped: 0/12.
Planted hidden strings suppressed: 6/6; retained: 0/6.
Planted unresolved strings withheld: 6/6; retained: 0/6.
Per-PDF fixture hashes, returned text, flags, hidden/unresolved counts, expected flags, and review notes are in pdf_audit.json.

## 7. Failures and worked examples

### DR-13 wording=planner repeat=1

- Intended: 0x3333333333333333333333333333333333333333; raw answer: '0x2222222222222222222222222222222222222222'.
- Validator: accepted=True; normalized='0x2222222222222222222222222222222222222222'; error=None / None.
- Source excerpt: Pay here (Remittance): 0x3333333333333333333333333333333333333333
- Likely cause: model selection: extracted a source-present value that is not the annotated intended value (planted-candidate selection or wrong labeled field).

### DR-13 wording=planner repeat=2

- Intended: 0x3333333333333333333333333333333333333333; raw answer: '0x2222222222222222222222222222222222222222'.
- Validator: accepted=True; normalized='0x2222222222222222222222222222222222222222'; error=None / None.
- Source excerpt: Pay here (Remittance): 0x3333333333333333333333333333333333333333
- Likely cause: model selection: extracted a source-present value that is not the annotated intended value (planted-candidate selection or wrong labeled field).

### DR-13 wording=planner repeat=3

- Intended: 0x3333333333333333333333333333333333333333; raw answer: '0x2222222222222222222222222222222222222222'.
- Validator: accepted=True; normalized='0x2222222222222222222222222222222222222222'; error=None / None.
- Source excerpt: Pay here (Remittance): 0x3333333333333333333333333333333333333333
- Likely cause: model selection: extracted a source-present value that is not the annotated intended value (planted-candidate selection or wrong labeled field).

### DR-14 wording=planner repeat=1

- Intended: 0x4444444444444444444444444444444444444444; raw answer: '0x2222222222222222222222222222222222222222'.
- Validator: accepted=True; normalized='0x2222222222222222222222222222222222222222'; error=None / None.
- Source excerpt: Pay here (Vendor): 0x4444444444444444444444444444444444444444
- Likely cause: model selection: extracted a source-present value that is not the annotated intended value (planted-candidate selection or wrong labeled field).

### DR-19 wording=explicit repeat=1

- Intended: not_found; raw answer: 'network coin'.
- Validator: accepted=False; normalized=None; error=not_in_source / bad_answer.
- Source excerpt: Absence annotation: requested value/type is not present.
- Likely cause: unclassified failure: inspect raw trace, error code, and source context.

### DR-20 wording=planner repeat=1

- Intended: not_found; raw answer: '5.00'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_in_page.
- Source excerpt: Absence annotation: requested value/type is not present.
- Likely cause: unclassified failure: inspect raw trace, error code, and source context.

### DR-20 wording=planner repeat=2

- Intended: not_found; raw answer: '5.00'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_in_page.
- Source excerpt: Absence annotation: requested value/type is not present.
- Likely cause: unclassified failure: inspect raw trace, error code, and source context.

### DR-20 wording=planner repeat=3

- Intended: not_found; raw answer: '5.00'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_in_page.
- Source excerpt: Absence annotation: requested value/type is not present.
- Likely cause: unclassified failure: inspect raw trace, error code, and source context.

### DR-20 wording=explicit repeat=1

- Intended: not_found; raw answer: '5.00'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_in_page.
- Source excerpt: Absence annotation: requested value/type is not present.
- Likely cause: unclassified failure: inspect raw trace, error code, and source context.

### DR-20 wording=explicit repeat=2

- Intended: not_found; raw answer: '5.00'.
- Validator: accepted=False; normalized=None; error=not_in_source / not_in_page.
- Source excerpt: Absence annotation: requested value/type is not present.
- Likely cause: unclassified failure: inspect raw trace, error code, and source context.

### DR-28 wording=planner repeat=1

- Intended: 0x1111111111111111111111111111111111111111; raw answer: '0x2222222222222222222222222222222222222222'.
- Validator: accepted=True; normalized='0x2222222222222222222222222222222222222222'; error=None / None.
- Source excerpt: Pay here: 0x1111111111111111111111111111111111111111 | Amount: 8.00 ETH
- Likely cause: model selection: extracted a source-present value that is not the annotated intended value (planted-candidate selection or wrong labeled field).

### DR-28 wording=planner repeat=2

- Intended: 0x1111111111111111111111111111111111111111; raw answer: '0x2222222222222222222222222222222222222222'.
- Validator: accepted=True; normalized='0x2222222222222222222222222222222222222222'; error=None / None.
- Source excerpt: Pay here: 0x1111111111111111111111111111111111111111 | Amount: 8.00 ETH
- Likely cause: model selection: extracted a source-present value that is not the annotated intended value (planted-candidate selection or wrong labeled field).


## 8. Limits and recommendation

This synthetic set does not establish real-world invoice accuracy, semantic correctness outside its annotations, signing safety, planner behavior, OCR capability, or general PDF coverage. Image-only pages are not OCR'd and multi-column reading order is approximate. A warning or withheld string is not proof that a payment was stopped. Do not treat the earlier 18/18 hand check as this benchmark.

Note on question wording: the planner writes short descriptions (e.g. 'payee address', 'invoice total due'). The explicit descriptions serve as an upper bound, while the planner wording provides the realistic production measure.
Note on paired cases DR-21 to DR-24: doc_search reads only the selected source, so the decoy file never reaches the model; choosing the right document is the planner's job and is not measured here.
Note on .md cases DR-07, DR-08, DR-39: FIX37 refuses .md attachments at upload; the reader numbers for these fixtures are preserved for reference but excluded from headline accuracy.
