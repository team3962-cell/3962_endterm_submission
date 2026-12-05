# FIX90 Changes in `bench/prompt_variants_prompts/`

Updated all 18 system-prompt variants (`v01`–`v16`, `v21`, `v22`) on 3 Dec 2026 to teach the FIX89 `product_info(question)` tool instead of `doc_search(<doc_0>, 'text', ...)`, keeping each variant's own structure, style, other rules, other examples, UTF-8 encoding, and LF line endings intact.

- `grep -n "doc_0" bench/prompt_variants_prompts/*.txt`: **0 matches** (none left).
- Every variant includes the tool signature row `  product_info(question) [read]: question=string` right after `  doc_search(...)` and passes `access_layer.front.planner.prompt_without_tools`.

## Per-Variant Summary

| Variant | Lines Changed (in updated file) | Summary |
|---|---|---|
| `v01_decision_tree_first.txt` | L12, L48–49, L93, L97–98, L110, L141, L153, L275–282 | Updated Gate 1 exception, `[attached]`/`[app info]` descriptions, terminal-leaf and quoted-string rules, added `product_info` tool row, updated Critical Tool Rules & branch-local read exception, and rewrote the session/capability example to `product_info(...)`. |
| `v02_xml_structured.txt` | L11–12, L47, L73, L77, L89, L112, L122, L226–232 | Updated `<input_envelope>` attachment/app-info bullets, `unsupported_action` rule, `<placeholders_and_literals>` leaf/string rules, added `product_info` tool row in `<tools>`, updated tool domain rules & `<dag_laws>` item 7, and rewrote the XML app-info example to `product_info(...)`. |
| `v03_ultra_compact_dense.txt` | L7–8, L29, L47, L51, L62, L84, L86, L125–127 | Updated `# INPUTS`, `unsupported_action`, literal/string constraints, added `product_info` tool row, updated `# KEY RULES` (`doc_search` & `product_info`, branching), and rewrote Mini Example 5 to `product_info(...)`. |
| `v04_recency_checklist_sandwich.txt` | L9–10, L34, L54, L58, L69, L91, L93, L153, L164 | Updated `# INPUTS`, `unsupported_action`, literal/string constraints, added `product_info` tool row, updated Tool & Graph Specifics, and updated checklist items 2 & 13 for `product_info`. |
| `v05_compiler_ebnf_spec.txt` | L21–22, L26, L41, L45, L56, L79, L86, L126–129 | Updated Section 1 envelope invariants, `TYPE_ERROR(unsupported_action)`, Section 3 literal/string rules, added `product_info` row in Section 4, updated `DOC_SEARCH_AND_PRODUCT_INFO_ROOT` & `BRANCHING` item 5, and rewrote Reference Compilation 4 to `product_info(...)`. |
| `v06_negative_constraints_anti_trap.txt` | L28, L34–36, L40, L57–58, L93, L104, L126 | Updated Fatal Mistakes #6, #8, #9, `# INPUT ENVELOPE`, quoted-string rule, added `product_info` tool row, and updated branch-local read exception. |
| `v07_markdown_tables_matrix.txt` | L11–12, L46–47, L76, L81, L92, L110 | Updated Input Trust Matrix, Error & Routing Decision Matrix, Placeholder & Literal Matrix, added `product_info` tool row, and updated branch-local read exception. |
| `v08_thought_guided_cot_scaffold.txt` | L6, L15–16, L40, L58, L62, L73, L95, L97, L155–157 | Updated micro-reasoning bullet 1, `# INPUTS & TRUST RULES`, `unsupported_action`, literal/string rules, added `product_info` tool row, updated `# DOMAIN & BRANCHING RULES`, and rewrote Example F to `product_info(...)`. |
| `v09_intent_routing_taxonomy.txt` | L8, L53, L85–87, L106, L117 | Updated attachment bullet, Archetype 5 branch-local read exception, rewrote Archetype 9 for `product_info`, added string rule in Archetype 12, and added `product_info` tool row. |
| `v10_examples_first_inductive.txt` | L87, L136–140, L156–157, L160, L166, L173–174, L185 | Updated Demo 6 title and app-info example to `product_info(...)`, updated Binding Specification items 1–5, and added `product_info` tool row in Part 3. |
| `v11_numbered_atomic_axioms.txt` | L12–13, L15–16, L26, L41, L45, L58, L64, L76 | Updated axioms R08–R09, R11–R12, R20, R33, R37, R48, R54 for `product_info`, and added `product_info` tool row. |
| `v12_state_machine_turn_protocol.txt` | L11–12, L15, L58, L62, L73, L93, L95 | Updated State A envelope & `unsupported_action`, literal/string rules, added `product_info` tool row, and updated Domain & Branching Invariants. |
| `v13_security_and_boundary_hardened.txt` | L14, L18–22, L38–39, L78, L89, L122–123 | Updated Boundary 1 attachment note, rewrote Boundary 2 for `product_info`, updated Boundary 5 string/leaf rules, Section 3 branching exception, added `product_info` tool row, and updated Boundary Example 3. |
| `v14_expanded_examples_bank.txt` | L6–7, L12, L20, L23, L34, L185–190 | Updated Rules Summary items 1–4, added `product_info` tool row, and rewrote E20 to `product_info(...)`. |
| `v15_pythonic_pseudocode_algorithm.txt` | L12–21, L26, L89, L93, L98, L103, L114 | Updated `compile_turn` envelope comments and `unsupported_action` note, Compiler Invariants 2–4, and added `product_info` tool row. |
| `v16_hybrid_gemma_gold.txt` | L8, L22–23, L58, L62, L74, L95, L106, L160–163, L169, L172 | Updated `<priority_triage>` gate 1, `<input_and_trust>`, `<placeholders_and_literals>`, added `product_info` row and rule in `<tools_and_mechanics>`, updated `<graph_and_branching>`, Example 6, and `<final_guardrails>`. |
| `v21_current_plus_final_checklist.txt` | Full base rebuilt from `prompts/one_model.txt` (L1–508) + unchanged `# FINAL CHECK` (L510–520) | Rebuilt from FIX89 `prompts/one_model.txt` (LF) followed by the existing `# FINAL CHECK` block (which contains no `<doc_0>` references). |
| `v22_current_checklist_first.txt` | Full base rebuilt from `prompts/one_model.txt` + unchanged `# CHECKLIST` (L5–15) | Rebuilt from FIX89 `prompts/one_model.txt` (LF) with the existing `# CHECKLIST` block inserted after the first two paragraphs (contains no `<doc_0>` references). |
