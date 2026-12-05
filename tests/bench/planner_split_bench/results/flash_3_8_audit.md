# `gemini-3.8-flash-medium` Cloud Reference Baseline & Audit Report

- **Audited Model:** `gemini-3.8-flash-medium` (raw drafts in `scratch/draft_*.json`)
- **Auditor Model:** `gemini-4-hydrogen-high` (10 shards in `scratch/hh_audit_1..10.json`)
- **Dataset (`dataset/cases.jsonl`) SHA256:** `21d58072e57c372eecdf8da143a2ecc5570cbb7642b616e111a1fbfba1b4a2a9`
- **Total Cases Audited:** 52 (`prompt_and_script_ok`: 52/52, `post_hoc_modified`: 0/52)
- **Strict Scoring Policy:** Strict primary-reference evaluation: any case/mode where gemini-4-hydrogen-high found a mistake/discrepancy or where the raw draft diverged from the corrected primary ground-truth reference is marked WRONG (not rescued via accepted_variants).

## Per-Tier & Per-Mode Strict Accuracy

| Tier | Mode A (`mode_a`) | Mode B Call 1 Planner (`mode_b_planner`) | Mode B Call 2 Builder (`mode_b_ref_builder`) | Mode B End-to-End (`mode_b_e2e`) |
|---|---:|---:|---:|---:|
| `low` | 100.0% (20/20) | 100.0% (20/20) | 100.0% (20/20) | 100.0% (20/20) |
| `high` | 95.0% (19/20) | 100.0% (20/20) | 95.0% (19/20) | 95.0% (19/20) |
| `protocol` | 100.0% (12/12) | 100.0% (12/12) | 100.0% (7/7) | 100.0% (12/12) |
| `all` | 98.1% (51/52) | 100.0% (52/52) | 97.9% (46/47) | 98.1% (51/52) |

## Strict Accuracy by Prompt Complexity (`placeholders_plus_cond_words`)

| Complexity Bucket | Mode A | Mode B Planner | Mode B Ref-Table Builder | Mode B End-to-End |
|---|---:|---:|---:|---:|
| `<=5` | 100.0% (21/21) | 100.0% (21/21) | 100.0% (16/16) | 100.0% (21/21) |
| `6-9` | 100.0% (12/12) | 100.0% (12/12) | 100.0% (12/12) | 100.0% (12/12) |
| `10-14` | 100.0% (6/6) | 100.0% (6/6) | 100.0% (6/6) | 100.0% (6/6) |
| `15+` | 92.3% (12/13) | 100.0% (13/13) | 92.3% (12/13) | 92.3% (12/13) |
| `overall` | 98.1% (51/52) | 100.0% (52/52) | 97.9% (46/47) | 98.1% (51/52) |

## Mistakes & Discrepancies in `gemini-3.8-flash-medium` Drafts

### `high-14` (tier=`high`, audit shard #7, affected modes: `mode_a`, `mode_b_ref_builder`, `mode_b_e2e`)
- **Audit Finding:** Minor Issue 2 inconsistency in both mode_a_turns and mode_b_c2_yaml: n12 (swap_and_send) uses literal D5.4 parents [n9, n11] while n6 (math) and n7 (send) in the first branch use Option 1 parents [n5] and [n6] (omitting n2), diverging from the primary Option 1 reference in two_model_2_dag_builder.txt Full Example. Structurally valid and accepted via accepted_variants[0].
- **Primary Reference Alignment:** Aligned n12 (swap_and_send) parents in both mode_a_dag and mode_b_dag from [n9, n11] to [n11] so primary reference follows Option 1 (TEST_CASES.md Case 8 / two_model_2_dag_builder.txt Full Example n6->n7, ISSUES.md Issue 2), since data parent n11 (ens_resolve) is already inside branch n9. Literal D5.4 [n9, n11] and root ens_resolve (Issue 3) are retained in accepted_variants.

## Dataset `accepted_variants` Findings Reconciled from `hh-audit-1..10`

### `high-10` (tier=`high`, audit shard #6)
- accepted_variants covers Issue 3 root-vs-branch placements for websearch(<url_1>, 'address') and ens_resolve(<ens_1>) under Issue 2 Option 1, and covers Issue 2 Option 2 ([cond, ...]) for the primary (both-in-branch) placement, but omits the Issue 2 Option 2 x Issue 3 root-placement cross-products: e.g., when ens_resolve is at root (parents: []), the second send under the < cond uses an outside-branch data parent and under literal D5.4 may list [cond, prev_send, ens_resolve] (in both accepted_variants[1] and accepted_variants[2]), and similarly when address is at root and ens_resolve is in-branch (accepted_variants[0]), the second send may list [cond, prev_send, ens_resolve] (or in accepted_variants[2] the first send may list [cond, address_ws, amount_ws]).

### `high-14` (tier=`high`, audit shard #7)
- Missing valid accepted_variant combining Issue 3 Option 2 (root ens_resolve at n2 with parents: []) with Issue 2 Option 2 (literal D5.4 in branch 1: n7 math with parents [n3, n6] and n8 send with parents [n3, n7], alongside n12 swap_and_send with parents [n10, n2]); accepted_variants[1] only covers root ens_resolve with Issue 2 Option 1 in branch 1.
