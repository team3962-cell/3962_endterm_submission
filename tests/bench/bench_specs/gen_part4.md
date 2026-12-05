# Generate remover-benchmark request cases (one part of four)

Workspace: <workspace>. You write test data for a benchmark of a "remover": a step that
deletes useless personal chatter from a wallet request before a planning model sees it.

RULES
- Read-only everywhere except the ONE output file named in your part below. Do not edit any other file.
- No git, no installs, no network. Never publish anything.
- Use only synthetic content. Requests contain placeholders, never real addresses, names or amounts.
- The only command you may run is the validator, with this Python:
  .venv\Scripts\python.exe

READ FIRST, fully
- code\bench\remover_bench_v1\dataset\SCHEMA.md
- code\bench\remover_bench_v1\dataset\GENERATOR_INSTRUCTIONS.md, sections 1, 2 and 4 (requests only;
  ignore the document section 3, you write NO documents)
- the 16 request lines (kind "request") of code\bench\remover_bench_v1\dataset\seed_cases.jsonl

WHAT TO WRITE
One JSON object per line (UTF-8), kind "request", exactly the categories and tier counts of your part.
Every case follows the schema and every rule in the generator instructions, in particular:
- the exact product shape: <user>...</user>, numbered placeholders, optional <paste> blocks and
  [attached: documentN.ext (<doc_N>) contains ...] lines after </user>;
- every must_keep and should_remove entry is an exact substring of input; they never overlap; every
  placeholder, mark and attached line is inside must_keep;
- must_keep keeps the user's exact spelling, conditions, negations, fractions, deadlines and order words;
- should_remove holds only what the transaction does not need (personal reasons, greetings, chatter);
  when a reason identifies WHICH document or item to pay, it is NOT removable;
- no two cases built from the same template; vary length, wording, position of the chatter, and
  placeholder numbering; mix the four types of action (send, swap, approve, check balance) where the
  category allows.
- ids: "gen_req_NNN", three digits, ONLY in your id range.
- notes: one short sentence per case saying why the labels are right.

VALIDATE before you finish (from inside code\bench\remover_bench_v1):
  ..\..\.venv\Scripts\python.exe -I harness\validate_cases.py <your output file> --expect-requests <N> --expect-docs 0
Fix every error until it reports VALIDATION PASSED. If the validator refuses --expect-docs 0, run it
without that flag. Check your tier counts yourself.

Final message: the output path, the validator's last lines, and your tier and category counts.

YOUR PART
Part 4. Output file: tests\bench\bench_specs\generated\requests_part4.jsonl . ids gen_req_181 to gen_req_240. 60 cases: attached_doc 20 (medium), reason_is_instruction 15 (hard), clean_control 20 (easy), hinglish 5 (medium). Tiers: easy 20, medium 25, hard 15.
