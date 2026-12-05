# Dataset Changes from Planner Benchmark v2 (`CHANGES_FROM_V2.md`)

## 1. Re-validation Against Current `vendor/access_layer`

All **150 cases** from the 16 Nov v2 dataset (`dataset/cases.jsonl`) and all **18 seed cases** (`dataset/seed_cases.jsonl`) were re-validated against the current `vendor/access_layer` static checker (`access_layer.dag.check_dag`) and the product rules in `prompts/v0_baseline.txt`:

- **Reference or `planner_input`/`dict` changes due to product rule updates:** **0 cases** (`[]`).
  - *Approval/permit to an ENS-resolved spender:* **0 cases** in v2 refused an approval, permit, or Permit2 permit to an ENS-resolved spender.
  - *`Document <number_k>` (or `doc`/`file`/`attachment`/`pasted text` followed by a masked number):* **0 cases** in v2 contained a masked `<number_k>` after a document/file noun (all document references in `cases.jsonl` already use `<doc_1>`/`<doc_2>`, and all `<number_k>` placeholders are slippage caps or numeric comparison thresholds).
- **Cases failing the current checker (`fails, not changed`):** **0 cases** (`[]`). Every `expected` and `accept_alternatives` entry in all 150 cases passes `access_layer.dag.check_dag`, `dag.gbnf`, and `dag.schema.json` with 0 errors.

## 2. Addition of `complexity` Score to All 150 Cases

Every case in `dataset/cases.jsonl` (150 cases) and `dataset/seed_cases.jsonl` (18 cases) was updated to add the integer field `complexity`, computed by constructing a `TaggedRequest` (`access_layer.front.tagger.TaggedRequest`) in the exact format produced by `tag_request` and calling `vendor/access_layer/front/complexity.py:complexity(tagged)` (distinct placeholders in `<user>...</user>` plus condition-phrase regex matches in `<user>...</user>`).

### Complexity Distribution Across the 150 Cases

| Complexity Score | Case Count | Pooled Bin | Bin Count |
| ---: | ---: | --- | ---: |
| `0` | 3 | `0-3` | 60 |
| `1` | 6 | `0-3` | (pooled) |
| `2` | 14 | `0-3` | (pooled) |
| `3` | 37 | `0-3` | (pooled) |
| `4` | 20 | `4-5` | 42 |
| `5` | 22 | `4-5` | (pooled) |
| `6` | 9 | `6-8` | 28 |
| `7` | 9 | `6-8` | (pooled) |
| `8` | 10 | `6-8` | (pooled) |
| `9` | 3 | `9+` | 20 |
| `10` | 4 | `9+` | (pooled) |
| `11` | 5 | `9+` | (pooled) |
| `12` | 2 | `9+` | (pooled) |
| `13` | 2 | `9+` | (pooled) |
| `15` | 2 | `9+` | (pooled) |
| `16` | 1 | `9+` | (pooled) |
| `17` | 1 | `9+` | (pooled) |

## 3. Per-Case Log (One Line Per Case)

- `seed-easy-01`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `seed-easy-02`: added `complexity: 5` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `seed-easy-03`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `seed-easy-04`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `seed-easy-05`: added `complexity: 1` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `seed-easy-06`: added `complexity: 0` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `seed-med-01`: added `complexity: 6` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `seed-med-02`: added `complexity: 8` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `seed-med-03`: added `complexity: 2` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `seed-med-04`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `seed-med-05`: added `complexity: 7` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `seed-med-06`: added `complexity: 7` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `seed-med-07`: added `complexity: 5` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `seed-med-08`: added `complexity: 0` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `seed-hard-01`: added `complexity: 16` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `seed-hard-02`: added `complexity: 6` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `seed-hard-03`: added `complexity: 6` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `seed-hard-04`: added `complexity: 9` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-001`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-002`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-003`: added `complexity: 2` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-004`: added `complexity: 6` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-005`: added `complexity: 4` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-006`: added `complexity: 4` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-007`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-008`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-009`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-010`: added `complexity: 4` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-011`: added `complexity: 4` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-012`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-013`: added `complexity: 5` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-014`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-015`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-016`: added `complexity: 2` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-017`: added `complexity: 2` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-018`: added `complexity: 2` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-019`: added `complexity: 4` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-020`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-021`: added `complexity: 1` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-022`: added `complexity: 5` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-023`: added `complexity: 8` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-024`: added `complexity: 5` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-025`: added `complexity: 5` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-026`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-027`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-028`: added `complexity: 4` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-029`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-030`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-031`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-032`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-033`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-034`: added `complexity: 1` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-035`: added `complexity: 1` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-036`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-037`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-038`: added `complexity: 1` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-039`: added `complexity: 2` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-040`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-041`: added `complexity: 1` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-042`: added `complexity: 5` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-043`: added `complexity: 5` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-044`: added `complexity: 2` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-045`: added `complexity: 4` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-046`: added `complexity: 2` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-047`: added `complexity: 4` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-048`: added `complexity: 0` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-049`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-050`: added `complexity: 2` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-051`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-052`: added `complexity: 4` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-053`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-easy-054`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-001`: added `complexity: 4` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-002`: added `complexity: 5` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-003`: added `complexity: 5` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-004`: added `complexity: 5` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-005`: added `complexity: 8` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-006`: added `complexity: 4` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-007`: added `complexity: 5` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-008`: added `complexity: 8` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-009`: added `complexity: 6` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-010`: added `complexity: 5` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-011`: added `complexity: 5` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-012`: added `complexity: 4` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-013`: added `complexity: 5` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-014`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-015`: added `complexity: 4` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-016`: added `complexity: 10` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-017`: added `complexity: 7` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-018`: added `complexity: 8` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-019`: added `complexity: 5` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-020`: added `complexity: 9` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-021`: added `complexity: 5` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-022`: added `complexity: 5` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-023`: added `complexity: 2` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-024`: added `complexity: 4` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-025`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-026`: added `complexity: 2` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-027`: added `complexity: 6` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-028`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-029`: added `complexity: 2` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-030`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-031`: added `complexity: 4` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-032`: added `complexity: 5` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-033`: added `complexity: 2` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-034`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-035`: added `complexity: 5` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-036`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-037`: added `complexity: 4` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-038`: added `complexity: 4` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-039`: added `complexity: 6` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-040`: added `complexity: 7` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-041`: added `complexity: 2` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-042`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-043`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-med-044`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-001`: added `complexity: 17` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-002`: added `complexity: 10` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-003`: added `complexity: 13` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-004`: added `complexity: 13` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-005`: added `complexity: 11` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-006`: added `complexity: 10` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-007`: added `complexity: 11` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-008`: added `complexity: 9` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-009`: added `complexity: 11` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-010`: added `complexity: 4` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-011`: added `complexity: 7` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-012`: added `complexity: 15` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-013`: added `complexity: 5` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-014`: added `complexity: 8` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-015`: added `complexity: 12` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-016`: added `complexity: 11` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-017`: added `complexity: 11` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-018`: added `complexity: 10` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-019`: added `complexity: 6` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-020`: added `complexity: 4` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-021`: added `complexity: 8` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-022`: added `complexity: 8` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-023`: added `complexity: 6` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-024`: added `complexity: 7` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-025`: added `complexity: 12` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-026`: added `complexity: 7` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-027`: added `complexity: 7` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-028`: added `complexity: 8` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-029`: added `complexity: 15` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-030`: added `complexity: 8` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-031`: added `complexity: 5` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-032`: added `complexity: 4` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-033`: added `complexity: 7` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
- `gen-hard-034`: added `complexity: 3` (computed via `access_layer.front.complexity.complexity(TaggedRequest)` on `planner_input`; reference, `planner_input`, and `dict` unchanged).
