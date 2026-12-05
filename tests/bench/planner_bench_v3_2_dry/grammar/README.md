# Grammar Specification (`dag.gbnf` and `dag.schema.json`)

All benchmark runs use **constrained decoding only**:
- **Local models (`llama-server`):** Pass `grammar/dag.gbnf` via `"grammar"` on every `/v1/chat/completions` request. Output is restricted to valid single-document YAML in one of the four protocol shapes.
- **Cloud reference (`gemini-3.8-flash`):** Pass `grammar/dag.schema.json` via `response_format: {"type": "json_schema", "json_schema": {"name": "planner_turn", "strict": true, "schema": ...}}`. Output is valid JSON representing the exact same four shapes and fields.

Both formats parse into identical Python dictionaries (`yaml.safe_load` handles YAML 1.2 as well as JSON), so the scoring and static-check pipeline is identical for local and cloud models.

---

## 1-to-1 Correspondence Table

| Action | Field | `dag.gbnf` (YAML) | `dag.schema.json` (JSON Schema) |
| --- | --- | --- | --- |
| `lookup` | `action` | `"action: lookup"` | `"enum": ["lookup"]` |
| `lookup` | `calls` | `1+` lines `"  - \"check_registry(<name_i>)\""` | `array`, `minItems: 1`, `pattern: "^check_registry\\(<name_[1-9][0-9]*>\\)$"` |
| `ask_user` | `action` | `"action: ask_user"` | `"enum": ["ask_user"]` |
| `ask_user` | `questions` | `1+` items `{question, options}` | `array`, `minItems: 1`, items require `question` + `options` |
| `ask_user` | `options` | `[<option_1>, <option_2>, ...]` (`1+`) | `array`, `minItems: 1`, `pattern: "^<option_[1-9][0-9]*>$"` |
| `error` | `action` | `"action: error"` | `"enum": ["error"]` |
| `error` | `error` | `ambiguous_prompt \| unknown_contact \| forbidden_flow \| needs_explicit_steps` | matching `enum` of the 4 error codes |
| `error` | `missing` | `quoted-str` (non-empty) | `string`, `minLength: 1` |
| `dag` | `action` | `"action: dag"` | `"enum": ["dag"]` |
| `dag` | `thought` | `thought-str` (`1..450` chars/escapes, single-line) | `string`, `minLength: 1`, `maxLength: 450` |
| `dag` | `nodes` | `1..40` flow-mapping lines (`id`, `type`, `call`, `parents`) | `array`, `minItems: 1`, `maxItems: 40`, objects requiring `id`, `type`, `call`, `parents` |
| `dag` node | `id` | `"n" [1-9] [0-9]*` | `pattern: "^n[1-9][0-9]*$"` |
| `dag` node | `type` | `"tool" \| "math" \| "cond"` | `enum: ["tool", "math", "cond"]` |
| `dag` node | `call` | `quoted-str` (non-empty, single-line) | `string`, `minLength: 1` |
| `dag` node | `parents` | `[n1, n2]` or `[]` | `array` of `pattern: "^n[1-9][0-9]*$"` |

Note on `thought` length limit: `v2_reasoning_first` and `v4_small_model_reasoning` instruct the model to fill `thought` with a compact structured summary before generating `nodes`. Both `dag.gbnf` (`thought-char{1,450}`) and `dag.schema.json` (`maxLength: 450`) cap `thought` at 450 characters so models cannot exhaust tokens rambling.

---

## Checking Seed Answers Against the Grammars

1. **Built-in dataset check (pure Python):**
   ```bash
   python dataset/validate_cases.py --cases dataset/seed_cases.jsonl --check-grammar
   ```
   This serializes every seed answer (including `accept_alternatives` and multi-turn `lookup`/`ask_user` steps) to both canonical YAML and JSON and validates both against the exact schema/GBNF structural rules.

2. **Direct `llama.cpp` GBNF verification (optional, on the benchmark machine with `llama.cpp` built):**
   If `llama-cli` or `test-grammar-parser` from `llama.cpp` is installed, you can verify `grammar/dag.gbnf` parses cleanly and accepts serialized seed outputs using `llama-cli --grammar-file grammar/dag.gbnf` or `llama.cpp`'s grammar test binary.

3. **JSON Schema check with Gemini OpenAI-compatible API note:**
   If a provider endpoint rejects `"anyOf"` at the top level or `"additionalProperties": false` in older schema validators, check the error returned by the API before running the full sweep. Standard Gemini OpenAI-compatible `response_format` supports `anyOf` with `strict: true`; if needed, the harness falls back to `strict: false` only if reported, or errors cleanly—always log the API response if testing a new endpoint version.
