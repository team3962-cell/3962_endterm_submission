# Dataset Changelog

## v1.0 — Initial Freeze (`2026-11-13`)

- Generated 52 cases (`low-01`..`low-20`, `high-01`..`high-20`, `protocol-01`..`protocol-12`) with 3 reference solutions each (156 total) drafted by `gemini-3.8-flash-medium` and audited against `prompts/*.txt`, `prompts/TEST_CASES.md`, and `ISSUES.md`.
- **Corrected references (1 case):**
  - **`high-14`** (`mode_a_dag` and `mode_b_dag`): `gemini-3.8-flash-medium` emitted `n12` (`swap_and_send(<currency_1>, <currency_2>, <amount_2>, <output_11>)`) with `parents: [n9, n11]`, where `n11` (`ens_resolve(<ens_1>)`) already has `parents: [n9]`. Aligned primary reference `n12.parents` to `[n11]` to match Option 1 in `ISSUES.md` Issue 2 (`TEST_CASES.md` Case 8 `n15 -> n16` and `prompts/two_model_2_dag_builder.txt` Full Example `n6 -> n7`). Set `"reference_corrected": true` and retained `[n9, n11]` (literal Rule D5.4) and root `ens_resolve` (`ISSUES.md` Issue 3) in `accepted_variants`.
- **Added `accepted_variants` (22 variants across 10 cases):**
  - `high-02`: literal Rule D5.4 variant adding enclosing `cond` parents on multi-step in-branch chains (`ISSUES.md` Issue 2).
  - `high-03`, `high-05`, `high-10`, `high-14`: root placement of single-branch reads (`ens_resolve`, `websearch(..., 'address')`) per `ISSUES.md` Issue 3, plus literal Rule D5.4 parent variants per `ISSUES.md` Issue 2.
  - `high-08`, `high-15`, `high-19`: literal Rule D5.4 variants adding enclosing `cond` parents on multi-step in-branch chains (`ISSUES.md` Issue 2).
  - `high-09`, `high-16`: `ask_user` placeholder variants allowing `<crypto_address_i>` vs `<name_i>` (`ISSUES.md` Issue 6), plus literal Rule D5.4 parent variants (`ISSUES.md` Issue 2).
- Verified 100% pass rate with `python3 score.py --self-test` and froze `dataset/cases.jsonl` (`SHA256: bc62159e782d1bf4c8f479dde944912317b37d5fa5064552c3fed46a1fcf96b5`).

## v1.1 — Hydrogen High Audit Reconciliation (`2026-11-13`)

- Audited all 52 cases × 3 modes (156 reference solutions) and all raw `gemini-3.8-flash-medium` drafts across 10 independent `gemini-4-hydrogen-high` audit shards (`scratch/hh_audit_1..10.json`).
- **Added 6 missing `accepted_variants` (22 -> 28 total) for Issue 2 × Issue 3 cross-products:**
  - **`high-10`** (`5 -> 10` variants): Added the 5 missing cross-product DAGs combining Issue 3 root placement of `websearch(<url_1>, 'address')` and/or `ens_resolve(<ens_1>)` with Issue 2 Option 2 literal Rule D5.4 enclosing-`cond` parent edges (`n7=[n3, n5, n6]` when `websearch('address')` is at root; `n7=[n4, n6, n3]` when both reads are at root; `n6=[n3, n5, n1]`, `n7=[n3, n6, n2]`, and both combined when `ens_resolve` is at root).
  - **`high-14`** (`3 -> 4` variants): Added the missing cross-product DAG combining Issue 3 Option 2 (root `ens_resolve(<ens_1>)` at `n2` with `parents: []`) and Issue 2 Option 2 literal Rule D5.4 in branch 1 (`n7` `math` with `parents: [n3, n6]`, `n8` `send` with `parents: [n3, n7]`, alongside `n12` `swap_and_send` with `parents: [n10, n2]`).
- **Confirmed unchanged:** All 52 `user_message`, `script`, `expected_final`, `mode_b_table`, and primary `mode_a_dag` / `mode_b_dag` entries, as well as `dataset/prompt_complexity.{csv,json}`, remain byte-for-byte / semantically identical to v1.0.
- Verified 100% pass rate with `python3 score.py --self-test` across all 52 cases and all 28 accepted variants (`SHA256: 21d58072e57c372eecdf8da143a2ecc5570cbb7642b616e111a1fbfba1b4a2a9`).
