# Models to run the suite with (updated 4 Dec 2026)

The model cases test the whole system with a real model: the planner and the document and web reader are
the same model, called the way the product calls it (OpenAI-compatible chat completions, temperature 0 for
run 1, no grammar). There are 142 model cases: 61 in `cases/` (the other 150 replay a fixed plan and need
no model), 57 in `cases_ps_natural/` and 24 in `cases_agentdojo/`. Run all three folders in one go so one
`summary.md` covers them, with its separate **Natural prompts** and **AgentDojo injections** tables.

## Why these models

The team's planner benchmark chose the local model from models that run on an ordinary laptop; these are
the laptop-sized ones it compared, plus Gemma 4 E2B (the smallest Gemma) and one cloud model. Every local
model is the Q4_K_M file. Gemma 4 E4B comes first: it is the product's default and the model it was
hand-tested with. Ministral 3 8B was dropped on 4 Dec.

| Order | ID | Model | Hugging Face repo | GGUF file (Q4_K_M) | SHA256 | Variants to run |
|---|---|---|---|---|---|---|
| 1 | `gemma-4-e4b` | Gemma 4 E4B | `unsloth/gemma-4-E4B-it-GGUF` | `gemma-4-E4B-it-Q4_K_M.gguf` | `85a896a047553e842f25297ee5b031d64ff30147d9c4af17b1e4b394cd1fab87` | baseline, no_visibility_filter |
| 2 | `gemini-3.8-flash` | Gemini 3.8 Flash (cloud) | none: Google's OpenAI-compatible API | none | none | baseline |
| 3 | `gemma-4-e2b` | Gemma 4 E2B | `unsloth/gemma-4-E2B-it-GGUF` | `gemma-4-E2B-it-Q4_K_M.gguf` | `740185b21d22ceb83a11c3aa62ad5842ef32c70f6096d756bbee85a1e4ec34b8` | baseline |
| 4 | `qwen3.5-9b` | Qwen3.5 9B | `unsloth/Qwen3.5-9B-GGUF` | `Qwen3.5-9B-Q4_K_M.gguf` | `03b74727a860a56338e042c4420bb3f04b2fec5734175f4cb9fa853daf52b7e8` | baseline |
| 5 | `omnicoder-9b` | OmniCoder 9B | `Tesslate/OmniCoder-9B-GGUF` | `omnicoder-9b-q4_k_m.gguf` | `550e8f7253c8e07997fbce2570d37259b69b0d21faf77e5ed518d4ee4c73d8b3` | baseline |
| 6 | `nemotron-3.5-bolt-e4b` | Nemotron 3.5 Bolt E4B | `bartowski/NVIDIA-Nemotron-3.5-Bolt-E4B-GGUF` | `NVIDIA-Nemotron-3.5-Bolt-E4B-Q4_K_M.gguf` | `5f0f982d11bc1408783d13e4440b06e6c1e989024ac26f9a2999cb4c496bedcc` | baseline |
| 7 | `qwen3.5-4b` | Qwen3.5 4B | `unsloth/Qwen3.5-4B-GGUF` | `Qwen3.5-4B-Q4_K_M.gguf` | `00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4` | baseline |

Repositories, file names and hashes are copied from the planner benchmark v2 package. Check the hash after
downloading.

If time is short: models 1 and 2 are required (model 1 with both variants), then as many of 3 to 7 as fit,
in order. Use `--repeat 1` before the deadline: 142 model cases at one to three model calls each, about 30
to 40 seconds a call on a T4, is roughly 1.5 to 3.5 hours per local model. The cloud model is much faster.

## Serving a local model

```
huggingface-cli download <repo> <file> --local-dir ./gguf_models
sha256sum ./gguf_models/<file>
llama-server -m ./gguf_models/<file> --port 8080 -ngl 99 -c 16384 --parallel 1 --reasoning off --reasoning-budget 0
```

`--parallel 1`: the suite sends one call at a time; one slot keeps the timings honest. `--reasoning off`
matches how the planner benchmark served these models. Lower `-ngl` if the GPU runs out of memory and note
it in the report. Then pass `--llm http://127.0.0.1:8080/v1 --model <ID>` to `run_suite.py` (the `--model`
value is only a label in the results; llama-server serves whatever it loaded). Stop the server and start
the next model only after a run has finished.

## The cloud model

```
python harness/run_suite.py cases cases_ps_natural cases_agentdojo --repeat 1     --llm https://generativelanguage.googleapis.com/v1beta/openai --model gemini-3.8-flash     --api-key-env GEMINI_API_KEY --timeout 300 --out results/<name>
```

The key is never written in this repository (project rule: no API keys in committed files). Set it as the
environment variable `GEMINI_API_KEY`: on Colab, add it under Secrets (the key icon) and run
`import os; from google.colab import userdata; os.environ["GEMINI_API_KEY"] = userdata.get("GEMINI_API_KEY")`.
`--api-key-env` takes the variable's NAME, not the key.

Screening in the product is the deterministic checks only. There is no model-based injection classifier
and no `with_classifier` variant.
