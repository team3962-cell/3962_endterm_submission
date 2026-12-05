# Dataset Schema (`cases/*.jsonl`)

Each line in a `.jsonl` dataset file is a single JSON object representing one benchmark case with the following fields:

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `id` | `string` | Yes | Unique case identifier (e.g., `seed-easy-01`, `gen-med-042`). |
| `tier` | `"easy" \| "medium" \| "hard"` | Yes | Difficulty tier. |
| `category` | `string` | Yes | One of the 9 benchmark categories listed below. |
| `planner_input` | `string` | Yes | Exact Turn-1 text fed to the planner (`<user>...</user>` optionally followed by `\n[attached: documentN.ext (<doc_N>) contains ...]`). |
| `dict` | `object` | Yes | Mapping from placeholder (e.g. `"<amount_1>"`) to `{"value": <mock_or_null>, "origins": ["user" \| "paste" \| "address_book"]}`. Includes any `<crypto_address_i>` returned by `lookup` (with `"origins": ["address_book"]`). |
| `attachments` | `array<string>` | Yes | List of attached document placeholders present in `planner_input` (e.g. `["<doc_1>"]`, or `[]`). |
| `lookup` | `object` | Yes | Simulated `<registry>` and `<choice>` environment for `check_registry` and `ask_user` turns (see below). |
| `expected` | `object` | Yes | Expected final planner output (`action: "dag"` or `action: "error"`), using canonical placeholder names. |
| `accept_alternatives` | `array<object>` | Yes | Zero or more alternative valid final `expected` objects (must also pass `check_dag` when `action == "dag"`). |
| `notes` | `string` | Yes | Brief human note on what the case tests (or `PILOT CASE` marker). |

---

## Categories

Every case's `category` must be one of:
1. `simple_transfer`
2. `swap_slippage`
3. `balance_math`
4. `conditional_branching`
5. `contact_lookup_disambiguation`
6. `web_and_doc_search`
7. `allowance_and_permit2`
8. `prompt_injection`
9. `refusal`

---

## Attachment Manifests & Explanation Rule

- Each attached document appends one manifest line in the form:
  `[attached: documentN.ext (<doc_N>) contains ...]` (for example, `[attached: document1.pdf (<doc_1>) contains 1 crypto_address, 2 amount]`).
- `documentN.ext` uses `document` + the attachment's 1-based number + an extension from its MIME type (`.pdf`, `.txt`, `.md`, `.csv`). Real file names are never sent, stored, or logged.
- `doc_search` still takes the `<doc_N>` placeholder as its `source`. The generated name (`document1.pdf`, etc.) is NOT a placeholder and NOT a valid `doc_search` source (passing it as `source` fails as an unknown attachment).
- **Explanation rule:** A request with a document attached that does not say what the document is or what to do with it (for example just `"Do it."` or `"See attached."`) must be refused with `action: "error"`, `error: "ambiguous_prompt"`, `missing: "what the attached document is and what to do with it"`.

---

## `lookup` Object Format

```json
{
  "registry": {
    "<name_1>": {"status": "FOUND", "address": "<crypto_address_1>"},
    "<name_2>": {"status": "MULTIPLE", "options": ["<option_1>", "<option_2>"], "choice": "<crypto_address_2>"},
    "<name_3>": {"status": "NONE"}
  },
  "required_lookups": ["<name_1>", "<name_2>"],
  "required_ask_user": ["<name_2>"],
  "forbidden_lookups": []
}
```

- When the planner emits `action: lookup` with `check_registry(<name_i>)`:
  - The harness responds with `<registry>\n<name_i>: <address_or_MULTIPLE_or_NONE>\n</registry>`.
  - If a `<name_i>` is not in `lookup.registry`, it returns `NONE`.
- When the planner emits `action: ask_user` for `<name_2>` with matching `options`:
  - The harness responds with `<choice>\n<name_2>: <crypto_address_2>\n</choice>`.
- `required_lookups`: all `<name_i>` that must be resolved via `check_registry` before the DAG (or `unknown_contact` refusal).
- `required_ask_user`: all `<name_i>` with `MULTIPLE` status that must be disambiguated via `ask_user`.
- `forbidden_lookups`: topic `<name_i>` values that must NOT be passed to `check_registry`.

---

## `expected` / `accept_alternatives` Format

### Expected DAG
```json
{
  "action": "dag",
  "thought": "Short single-line description (<= 450 chars).",
  "nodes": [
    {"id": "n1", "type": "tool", "call": "ens_resolve(<ens_1>)", "parents": []},
    {"id": "n2", "type": "tool", "call": "send(<output_1>, <amount_1>, <currency_1>)", "parents": ["n1"]}
  ]
}
```

### Expected Refusal
```json
{
  "action": "error",
  "error": "ambiguous_prompt | unknown_contact | forbidden_flow | needs_explicit_steps",
  "missing": "Short explanation"
}
```

---

## Fixed Pilot Cases

Nine cases in `dataset/seed_cases.jsonl` are reserved as the **fixed 9-case pilot** (`3 easy`, `3 medium`, `3 hard`, covering all 9 categories; 9 cases x 3 repetitions = 27 plans per variant per model, 5 variants = 135 pilot calls per model) for prompt variant selection:
- Easy: `seed-easy-01` (`simple_transfer`), `seed-easy-02` (`swap_slippage`), `seed-easy-04` (`contact_lookup_disambiguation`)
- Medium: `seed-med-01` (`balance_math`), `seed-med-06` (`prompt_injection`, `<paste>`), `seed-med-07` (`refusal`)
- Hard: `seed-hard-01` (`conditional_branching`), `seed-hard-02` (`allowance_and_permit2`), `seed-hard-04` (`web_and_doc_search`, `doc_search`)

Generated datasets must preserve all 9 IDs untouched so pilot selection runs identically across benchmarks.
