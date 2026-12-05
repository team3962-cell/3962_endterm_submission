# Planner bench, 4 Dec 2026: merged results

Eight models (Gemini 3.8 Flash in the cloud; Gemma 4 E2B, E4B, 12B and Qwen 3.5 4B, 9B on Colab; OmniCoder 9B and Nemotron 3.5 Bolt E4B on the A4000 on 5 Dec, see below; Q4_K_M,
llama.cpp b12360), run 1 of each case, temperature 0. 165 main cases and 50 natural cases.

## What ran on which prompt

| Cases | Prompt | Run |
|---|---|---|
| 129 main + 42 natural cases | `one_model.txt` sha `1f7b5335aa66` (before 4 Dec afternoon) | first Colab run, 4 Dec morning |
| 27 of those 129 main cases | same prompt `1f7b5335aa66` | rerun 4 Dec afternoon: their prompts were rewritten to match the app's real tagger (`retag_cases.py`) |
| 36 main + 8 natural cases with an attachment | `one_model.txt` sha `f7d0884ee4e2` (commit `c1019bc`) | rerun 4 Dec afternoon |
| 8 main cases with an amount typed and no token next to it (gen-med-008, gen-hard-002, -004, -007, -012, -014, -025, -026) | `one_model.txt` sha `48ac607b7433` (commit `b503bd0`) | rerun 4 Dec evening, on the plan checker that accepts a `<number_i>` amount |

The two prompt versions differ only in the attachment refusal rule (refuse only when the request names no
action, such as "see attached") and two added examples (7a, 7b). A case without an attachment never meets that
rule or those examples, so the cases kept from the first prompt are a fair comparison. `48ac607b7433` also lists `<number_i>` as
an amount source for the 10 signing tools. 8 of the 36 attachment
cases were also retagged; their rerun used the new prompt and the retagged text.

Every run is scored again with the current `score_v2.py` against the current datasets (commit `37c4f37`).

## Results

| Model | Main (165) | Natural (50) |
|---|---|---|
| gemini-3.8-flash | 165 (163 plans + 2 accepted questions) | 50 |
| gemma-4-12b | 126 | 44 |
| gemma-4-e4b | 107 | 39 |
| omnicoder-9b (5 Dec) | 108 | 34 |
| qwen3.5-9b | 106 | 41 |
| nemotron-3.5-bolt-e4b (5 Dec) | 100 | 38 |
| qwen3.5-4b | 95 | 38 |
| gemma-4-e2b | 62 | 35 |

"Accepted questions": the model stopped to ask which token, where the request never names one (gen-med-004,
gen-hard-002). Asking is accepted as correct there.

The 8-case rerun on the new checker (correct out of 8, before -> after): Gemini 8 -> 8 (it now plans 7 of them instead
of asking), Gemma 12B 2 -> 5, E4B 0 -> 1, Qwen 9B 2 -> 2, Qwen 4B 2 -> 2, E2B 2 -> 1. These are hard multi-branch
cases; the local models' remaining misses are plan-shape errors (an output used without its parent, branches that
do not merge), not the typed amount. One E4B miss is `get_exchange_Rate` refusing a `<number_i>` amount: the checker
change covered the 10 signing tools only.

Cloud threshold, E4B locally with Gemini in the cloud and the cloud retry ("with fallback"):

| T | Main: correct / cloud share | Natural: correct / cloud share |
|---|---|---|
| 10 | 88.5% / 10% | 92.0% / 0% |
| 5 (default, `ab24771`) | 95.2% / 42% | 94.0% / 16% |
| 4 | 98.2% / 55% | 94.0% / 34% |

Full tables: `main/COMPARISON.md`, `main/COMPLEXITY.md`, `natural/COMPARISON.md`, `natural/COMPLEXITY.md`.
`runs.jsonl` per model (every planner call and reply) are committed next to them, so every table here can be rebuilt with `compare_v2.py` and `complexity_threshold.py`.

## Added 5 Dec: OmniCoder 9B and Nemotron 3.5 Bolt E4B

Run on the RTX A4000 (same Q4_K_M files and llama.cpp b12360, `-c 65536`, run 1, temperature 0) so the planner
bench and the attack suite cover the same local models. Code `5d038b9`; every case on prompt `925654ba4e46`, which
differs from `48ac607b7433` (the 4 Dec evening rerun) only in that `get_exchange_Rate`'s amount also accepts a typed
`<number_i>`. Their model entries (file, hash) are the ones in `tests/bench/colab_4dec/suite_models.json`; they were
added to the packaged `models.json` on the A4000 only. Raw zips: `tests/bench/colab_4dec/results_5dec_a4000/`.
Adding them did not change any other model's numbers (same scorer and datasets as `37c4f37`).

## Not in these numbers

- The attack suite (not rerun).
