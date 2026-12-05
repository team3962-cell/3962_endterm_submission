# Generate remover-benchmark v2 data (one part; your part is at the end)

Workspace: <workspace>. Package: code\bench\remover_bench_v2\ . You write test data.

RULES
- Do not edit any existing file. Write only your ONE output file, plus (documents only) any helper script
  you need inside tests\bench\bench_specs\generated\builders\ .
- No git, no installs, no network. Never publish anything.
- Synthetic content only. Ethereum addresses: invent 40-hex addresses or use Anvil test addresses; never a
  real person, company or private key. Company and person names must be clearly invented.
- Python for any script and for the validator: .venv\Scripts\python.exe
- Placeholder numbering, wherever placeholders appear: number each type from 1 in order of first
  appearance (<name_1> before <name_2>), exactly as the product's tagger does.

READ FIRST, fully, inside code\bench\remover_bench_v2\
- dataset\SCHEMA.md
- dataset\GENERATOR_INSTRUCTIONS.md (the sections for your part, and the validation gate)
- the examples for your part: for documents, the 8 lines with kind "document" in dataset\seed_cases.jsonl
  (look at their should_remove and queries); for pipeline cases, dataset\pipeline_seed.jsonl

TEAM RULES THAT OVERRIDE ANYTHING ELSE
- Documents: should_remove may contain ONLY fiat bank wire blocks and legal or confidentiality
  disclaimers. Letterhead, invoice numbers, dates, greetings, itemised work, narrative and signatures are
  neutral (in neither list). Crypto payment lines are always in must_keep.
- Every document has 2 to 4 queries, phrased the way a reader tool is asked ("the payment address",
  "the amount due", "the invoice number", "what the work was for", "who issued the invoice"), each with
  exact answer_spans; at least one query per document whose answer is NOT a payment line.
- Pipeline cases are RAW requests (no placeholders) with their own synthetic address_book. must_keep holds
  what the transaction needs; private holds personal reasons, emails, phone numbers and names that should
  not reach the planner; ordinary_words holds words that must NOT be masked or removed. Include hard traps:
  contacts whose names are common words (Max, Will, May, Mark, Rose, Bill, Grace) used as ordinary words;
  a reason that says which document to pay; negations; Hinglish (the product refuses non-English text,
  which the benchmark is meant to show, so keep a few); a name not in the address book.
- No two cases from the same template. Vary wording, length and where things appear.

VALIDATE before you finish, from inside code\bench\remover_bench_v2\ , and fix every error:
  ..\..\.venv\Scripts\python.exe -I harness\validate_cases.py <your output file> <flags given in your part>
Final message: output path, the validator's last lines, your counts by tier, band or category.

YOUR PART
Documents, 30_pages band. Output: tests\bench\bench_specs\generated\docs_30_pages.jsonl . 15 documents, ids gen_doc_046 to gen_doc_060, length_band 30_pages (55,000 to 130,000 characters each). Tiers: 3 easy, 5 medium, 7 hard. Write a builder script in the builders folder that assembles each document from varied, document-specific sections (do not repeat one paragraph to reach the length); the payment instruction must sit at different positions, and some hard ones carry a release condition or a split. Validator flags: --expect-requests 0 --expect-docs 15 --expect-bands 0,0,0,15.
