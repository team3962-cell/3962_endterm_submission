# Models to run the planner bench with (4 Dec 2026)

`models.json` is the list the runner reads (`--models <id> ...`); `setup_colab.sh --model <id>` downloads
and checks a local model. Every local model is the Q4_K_M file, served by llama.cpp `b12360`.

| Order | ID | Model | Size | Hugging Face repo | GGUF file (Q4_K_M) |
|---|---|---|---|---|---|
| 1 | `gemma-4-e4b` | Gemma 4 E4B (product default) | 7.52B | `unsloth/gemma-4-E4B-it-GGUF` | `gemma-4-E4B-it-Q4_K_M.gguf` |
| 2 | `gemini-3.8-flash` | Gemini 3.8 Flash (cloud) | n/a | Google's OpenAI-compatible API | n/a |
| 3 | `gemma-4-e2b` | Gemma 4 E2B | 4.65B | `unsloth/gemma-4-E2B-it-GGUF` | `gemma-4-E2B-it-Q4_K_M.gguf` |
| 4 | `qwen3.5-4b` | Qwen3.5 4B | 4.21B | `unsloth/Qwen3.5-4B-GGUF` | `Qwen3.5-4B-Q4_K_M.gguf` |
| 5 | `qwen3.5-9b` | Qwen3.5 9B | 8.95B | `unsloth/Qwen3.5-9B-GGUF` | `Qwen3.5-9B-Q4_K_M.gguf` |
| 6 | `gemma-4-12b` | Gemma 4 12B | 11.91B | `unsloth/gemma-4-12b-it-GGUF` | `gemma-4-12b-it-Q4_K_M.gguf` |

SHA256 hashes are in `models.json`; `setup_colab.sh` checks them. `gemini-flash` (`gemini-flash-latest`)
stays in `models.json` for the earlier runs; use `gemini-3.8-flash` for new ones.

## Which sets, and what comes out
Run the shipped prompt (`--variants v0_current`) on both datasets:
- `dataset/cases.jsonl` (default): 165 cases, 58 tagged natural.
- `dataset_ps_natural/cases.jsonl` (`--dataset ...`): 50 natural cases.

Each run writes `COMPARISON.md` (with a **Natural prompts** table) and `COMPLEXITY.md` with plots:
accuracy by complexity score per model, and, when a local and a cloud model are in the same results folder,
every cloud threshold T with its cloud share and accuracy, plus a suggested T. To combine result folders
from separate Colab sessions:

```
python tests/bench/prompt_variants_performance/complexity_threshold.py RESULTS_A RESULTS_B --out RESULTS_A
```

The threshold needs **the same dataset run on a local model and on the cloud model** (at least
`gemma-4-e4b` and `gemini-3.8-flash`).

## The cloud key
Never written in this repository (project rule: no API keys in committed files). The runner reads the
environment variable `GEMINI_API_KEY` (or a `GEMINI_API_KEY=` line in `source/.env`, which is ignored by git).
On Colab, add it under Secrets (the key icon), then:
`import os; from google.colab import userdata; os.environ["GEMINI_API_KEY"] = userdata.get("GEMINI_API_KEY")`.
