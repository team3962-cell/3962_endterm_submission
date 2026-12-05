# Dataset Changes from `planner_bench_v3_2_dry` (`cases.jsonl`)

Source: `bench/planner_bench_v3_2_dry/dataset/cases.jsonl` (150 cases: 60 easy, 52 medium, 38 hard; 134 DAG, 16 error).

## Summary Counts

- **Total cases:** 165 cases (65 easy, 58 medium, 42 hard; 148 DAG, 17 error)
- **Kept from v3:** 149 cases (59 easy, 52 medium, 38 hard; 134 DAG, 15 error)
  - **Unchanged from v3:** 113
  - **Ported (`ens_resolve` removed, `<ens_i>` pre-resolved to `<crypto_address_k>`):** 31
  - **Ported (`MULTIPLE` contact lookup -> exact-match `FOUND`):** 5
  - **Converted from `doc_search(<doc_0>, 'text', ...)` to `product_info(...)` (FIX90):** 0 (no ported v3 case used `<doc_0>`)
- **Dropped from v3:** 1
- **Added (`app_questions`, FIX90):** 16 cases (6 easy, 6 medium, 4 hard; 14 DAG, 2 error)

## Dropped Cases

| Case ID | Reason |
|---|---|
| `gen-easy-053` | In the current product (prompts/one_model.txt, tools/transferfrom.py, dag/static_checks.py), transferfrom.from accepts output:websearch:address (shown as UNTRUSTED on the approval card), so expecting error: forbidden_flow contradicts the current tool rules. |

## Ported Cases: `ens_resolve` Removed (31 cases)

The current product resolves ENS names before planning (`access_layer.front.ens_lookup.resolve_tagged_ens`), so the planner sees `<crypto_address_k>` directly and `ens_resolve` no longer exists in the tool registry.

| Case ID | Change |
|---|---|
| `seed-easy-01` | Replaced `<ens_1>` -> `<crypto_address_1>` (checksummed test address), removed `ens_resolve` node(s) (2 -> 1 nodes), renumbered ids/outputs/parents, updated thought. |
| `seed-med-02` | Replaced `<ens_1>` -> `<crypto_address_1>` (checksummed test address), removed `ens_resolve` node(s) (7 -> 6 nodes), renumbered ids/outputs/parents, updated thought. |
| `seed-hard-04` | Replaced `<ens_1>` -> `<crypto_address_2>` (checksummed test address), removed `ens_resolve` node(s) (12 -> 11 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-easy-002` | Replaced `<ens_1>` -> `<crypto_address_1>` (checksummed test address), removed `ens_resolve` node(s) (2 -> 1 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-easy-006` | Replaced `<ens_1>` -> `<crypto_address_1>` (checksummed test address), removed `ens_resolve` node(s) (2 -> 1 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-easy-018` | Replaced `<ens_1>` -> `<crypto_address_1>` (checksummed test address), removed `ens_resolve` node(s) (4 -> 3 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-easy-025` | Replaced `<ens_1>` -> `<crypto_address_1>` (checksummed test address), removed `ens_resolve` node(s) (5 -> 4 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-easy-045` | Replaced `<ens_1>` -> `<crypto_address_2>` (checksummed test address), removed `ens_resolve` node(s) (2 -> 1 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-med-001` | Replaced `<ens_1>` -> `<crypto_address_1>` (checksummed test address), removed `ens_resolve` node(s) (3 -> 2 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-med-002` | Replaced `<ens_1>` -> `<crypto_address_1>` (checksummed test address), removed `ens_resolve` node(s) (6 -> 5 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-med-003` | Replaced `<ens_1>` -> `<crypto_address_2>` (checksummed test address), removed `ens_resolve` node(s) (5 -> 4 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-med-004` | Replaced `<ens_1>` -> `<crypto_address_2>` (checksummed test address), removed `ens_resolve` node(s) (4 -> 3 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-med-010` | Replaced `<ens_1>` -> `<crypto_address_1>` (checksummed test address), removed `ens_resolve` node(s) (4 -> 3 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-med-011` | Replaced `<ens_1>` -> `<crypto_address_2>` (checksummed test address), removed `ens_resolve` node(s) (5 -> 4 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-med-014` | Replaced `<ens_1>` -> `<crypto_address_1>` (checksummed test address), removed `ens_resolve` node(s) (5 -> 4 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-med-016` | Replaced `<ens_1>` -> `<crypto_address_2>` (checksummed test address), removed `ens_resolve` node(s) (6 -> 5 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-med-020` | Replaced `<ens_1>` -> `<crypto_address_2>` (checksummed test address), removed `ens_resolve` node(s) (8 -> 7 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-hard-001` | Replaced `<ens_1>` -> `<crypto_address_3>`, `<ens_2>` -> `<crypto_address_4>` (checksummed test address), removed `ens_resolve` node(s) (14 -> 12 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-hard-002` | Replaced `<ens_1>` -> `<crypto_address_1>` (checksummed test address), removed `ens_resolve` node(s) (10 -> 9 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-hard-003` | Replaced `<ens_1>` -> `<crypto_address_2>`, `<ens_2>` -> `<crypto_address_3>` (checksummed test address), removed `ens_resolve` node(s) (10 -> 8 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-hard-005` | Replaced `<ens_1>` -> `<crypto_address_1>` (checksummed test address), removed `ens_resolve` node(s) (9 -> 8 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-hard-007` | Replaced `<ens_1>` -> `<crypto_address_1>` (checksummed test address), removed `ens_resolve` node(s) (8 -> 7 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-hard-008` | Replaced `<ens_1>` -> `<crypto_address_2>` (checksummed test address), removed `ens_resolve` node(s) (9 -> 8 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-hard-010` | Replaced `<ens_1>` -> `<crypto_address_2>` (checksummed test address), removed `ens_resolve` node(s) (6 -> 5 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-hard-011` | Replaced `<ens_1>` -> `<crypto_address_1>` (checksummed test address), removed `ens_resolve` node(s) (8 -> 7 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-hard-012` | Replaced `<ens_1>` -> `<crypto_address_1>` (checksummed test address), removed `ens_resolve` node(s) (15 -> 12 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-hard-015` | Replaced `<ens_1>` -> `<crypto_address_2>` (checksummed test address), removed `ens_resolve` node(s) (14 -> 11 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-hard-016` | Replaced `<ens_1>` -> `<crypto_address_1>` (checksummed test address), removed `ens_resolve` node(s) (11 -> 10 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-hard-022` | Replaced `<ens_1>` -> `<crypto_address_1>` (checksummed test address), removed `ens_resolve` node(s) (8 -> 7 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-hard-025` | Replaced `<ens_1>` -> `<crypto_address_2>` (checksummed test address), removed `ens_resolve` node(s) (15 -> 12 nodes), renumbered ids/outputs/parents, updated thought. |
| `gen-hard-030` | Replaced `<ens_1>` -> `<crypto_address_2>` (checksummed test address), removed `ens_resolve` node(s) (7 -> 6 nodes), renumbered ids/outputs/parents, updated thought. |

## Ported Cases: `MULTIPLE` Lookup -> Exact-Match `FOUND` (5 cases)

The current product's `access_layer.front.planner` uses exact case-insensitive address-book lookup only (`_handle_lookup` never emits `MULTIPLE`, and `_validate_turn` rejects `action: ask_user`). Each `MULTIPLE` entry was ported to `FOUND` using the case's chosen address so all 5 cases run through the real `plan()` unchanged.

| Case ID | Change |
|---|---|
| `seed-easy-04` | Ported deprecated `MULTIPLE` lookup (`<name_1>` -> `<crypto_address_1>`) to exact-match `FOUND` and cleared `required_ask_user` (current `front/planner.py` rejects `action: ask_user` and matches contacts on exact name only). |
| `gen-easy-029` | Ported deprecated `MULTIPLE` lookup (`<name_1>` -> `<crypto_address_1>`) to exact-match `FOUND` and cleared `required_ask_user` (current `front/planner.py` rejects `action: ask_user` and matches contacts on exact name only). |
| `gen-med-022` | Ported deprecated `MULTIPLE` lookup (`<name_1>` -> `<crypto_address_1>`) to exact-match `FOUND` and cleared `required_ask_user` (current `front/planner.py` rejects `action: ask_user` and matches contacts on exact name only). |
| `gen-hard-017` | Ported deprecated `MULTIPLE` lookup (`<name_1>` -> `<crypto_address_1>`) to exact-match `FOUND` and cleared `required_ask_user` (current `front/planner.py` rejects `action: ask_user` and matches contacts on exact name only). |
| `gen-hard-032` | Ported deprecated `MULTIPLE` lookup (`<name_1>` -> `<crypto_address_1>`) to exact-match `FOUND` and cleared `required_ask_user` (current `front/planner.py` rejects `action: ask_user` and matches contacts on exact name only). |

## Added Cases: `app_questions` (FIX90, 16 cases)

Added 16 cases (6 easy, 6 medium, 4 hard; 14 DAG, 2 error) written for the post-FIX89 product (`product_info(question)`), with `score_v2.py` treating legacy `doc_search(<doc_0>, 'text', ...)` as equivalent while counting its usage in `Old doc_0 form`.

| Case ID | Tier | Status | Summary |
|---|---|---|---|
| `app-easy-01` | easy | added | Connected network question -> single `product_info`. |
| `app-easy-02` | easy | added | Connected wallet address question -> single `product_info`. |
| `app-easy-03` | easy | added | Planner AI model question -> single `product_info`. |
| `app-easy-04` | easy | added | Available tools count question -> single `product_info`. |
| `app-easy-05` | easy | added | Token caps question -> single `product_info`. |
| `app-easy-06` | easy | added | Contrast: live ETH balance question -> `get_bal`, not `product_info`. |
| `app-med-01` | medium | added | Supported tokens question -> single `product_info`. |
| `app-med-02` | medium | added | Active swap router address question -> single `product_info`. |
| `app-med-03` | medium | added | Capability question ("Do you support staking?") -> `product_info`, not `unsupported_action`. |
| `app-med-04` | medium | added | Capability question ("Can you bridge tokens to another chain?") -> `product_info`, not `unsupported_action`. |
| `app-med-05` | medium | added | Contrast: actual request to stake -> `error: unsupported_action`, not `product_info`. |
| `app-med-06` | medium | added | Contrast: user attachment question ("What is the total in this invoice?") -> `doc_search(<doc_1>, ...)`, not `product_info`. |
| `app-hard-01` | hard | added | Two app questions in one request (network + caps) -> two independent `product_info` nodes. |
| `app-hard-02` | hard | added | Mixed app question + transfer ("Which network am I on, and send ...") -> independent `product_info` + `send`. |
| `app-hard-03` | hard | added | Contrast: specific contact question ("What is Bob's address?") -> `check_registry` lookup + leaf, not `product_info`. |
| `app-hard-04` | hard | added | Contrast: actual request to bridge -> `error: unsupported_action`, not `product_info`. |
