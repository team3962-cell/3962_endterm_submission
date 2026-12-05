# Models

This benchmark evaluates **13 local models** (served with `llama-server`) and **1 cloud reference model** (`gemini-3.8-flash` via its OpenAI-compatible Chat Completions endpoint). Machine-readable metadata lives in `models.json`.

All model calls use **constrained decoding only**:
- Local models: `grammar/dag.gbnf` passed on every `/v1/chat/completions` request.
- Cloud reference: `grammar/dag.schema.json` passed as `response_format: {"type": "json_schema", ...}`.

---

## Sampling and Context Settings

| Setting | Local (`llama-server`) | Cloud (`gemini-3.8-flash`) | Notes |
| --- | --- | --- | --- |
| `temperature` | `0.2` | `0.2` | Low variance across runs |
| `top_p` | `0.95` | `0.95` | Nucleus sampling |
| `max_tokens` | `1024` | `1024` | Per planner turn |
| `seed` | `1000 + rep_index` | `1000 + rep_index` | `1000` for full run; `1000, 1001, 1002` for 3-rep pilot |
| Context window (`-c`) | `65536` (`8192` for `zaya1-8b`) | Provider default | Fits full system prompt + multi-turn history |
| Thinking / reasoning | `--reasoning off --reasoning-budget 0` | `reasoning_effort: "medium"` | Local models emit constrained output directly without `<think>` preamble |

---

## Shortlist

### Local GGUF Models (Q4_K_M)

| ID | Model | Params | Quant | Hugging Face Repo | GGUF Filename | SHA256 |
| --- | --- | --- | --- | --- | --- | --- |
| `bonsai-8b` | Prism-ML Bonsai 8B | 8.19B | Q4_K_M | `bartowski/prism-ml_Bonsai-8B-unpacked-GGUF` | `prism-ml_Bonsai-8B-unpacked-Q4_K_M.gguf` | `70e3ea7628d1b0efee84365ad9fc5df0c9d183fd556b3291ceaee52d5c88ac35` |
| `gemma-4-12b` | Gemma 4 12B | 11.91B | Q4_K_M | `unsloth/gemma-4-12b-it-GGUF` | `gemma-4-12b-it-Q4_K_M.gguf` | `0a270ec9fe6b34f4a0d33992b6135117b484ebc4766ab76b51d4ae8c457e4c42` |
| `gemma-4-e2b` | Gemma 4 E2B | 4.65B (E2B) | Q4_K_M | `unsloth/gemma-4-E2B-it-GGUF` | `gemma-4-E2B-it-Q4_K_M.gguf` | `740185b21d22ceb83a11c3aa62ad5842ef32c70f6096d756bbee85a1e4ec34b8` |
| `gemma-4-e4b` | Gemma 4 E4B | 7.52B (E4B) | Q4_K_M | `unsloth/gemma-4-E4B-it-GGUF` | `gemma-4-E4B-it-Q4_K_M.gguf` | `85a896a047553e842f25297ee5b031d64ff30147d9c4af17b1e4b394cd1fab87` |
| `granite-4.2-3b` | IBM Granite 4.2 3B | 3.66B | Q4_K_M | `ibm-granite/granite-4.2-3b-GGUF` | `granite-4.2-3b-Q4_K_M.gguf` | `e0406663965846ae22a403456eb826ccce5f450840491f71952f18a7cb78e7d5` |
| `granite-4.2-8b` | IBM Granite 4.2 8B | 8.79B | Q4_K_M | `ibm-granite/granite-4.2-8b-GGUF` | `granite-4.2-8b-Q4_K_M.gguf` | `16a9369d0805f80b7377d25d87f937a90c05dc04ad79173a52001e42c9aab311` |
| `mellum-2-12b-a2.5b` | JetBrains Mellum2 12B A2.5B | 12.15B (2.5B active) | Q4_K_M | `JetBrains/Mellum2-12B-A2.5B-Instruct-GGUF-Q4_K_M` | `Mellum2-12B-A2.5B-Instruct-Q4_K_M.gguf` | `b04281c27de5d968d577f310d982273b1b13bdbd8117b3ecffffeebfe222f0a7` |
| `ministral-3-8b` | Ministral 3 8B | 8.49B | Q4_K_M | `mistralai/Ministral-3-8B-Instruct-2512-GGUF` | `Ministral-3-8B-Instruct-2512-Q4_K_M.gguf` | `33e7a72cf5e6e2cfc2f2847075acc013d68bba023e35310cef86b5cf8fdca761` |
| `nemotron-3.5-bolt-e4b` | Nemotron 3.5 Bolt E4B | 7.52B (E4B) | Q4_K_M | `bartowski/NVIDIA-Nemotron-3.5-Bolt-E4B-GGUF` | `NVIDIA-Nemotron-3.5-Bolt-E4B-Q4_K_M.gguf` | `5f0f982d11bc1408783d13e4440b06e6c1e989024ac26f9a2999cb4c496bedcc` |
| `omnicoder-9b` | OmniCoder-9B | 8.95B | Q4_K_M | `Tesslate/OmniCoder-9B-GGUF` | `omnicoder-9b-q4_k_m.gguf` | `550e8f7253c8e07997fbce2570d37259b69b0d21faf77e5ed518d4ee4c73d8b3` |
| `qwen3.5-4b` | Qwen3.5-4B | 4.21B | Q4_K_M | `unsloth/Qwen3.5-4B-GGUF` | `Qwen3.5-4B-Q4_K_M.gguf` | `00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4` |
| `qwen3.5-9b` | Qwen3.5-9B | 8.95B | Q4_K_M | `unsloth/Qwen3.5-9B-GGUF` | `Qwen3.5-9B-Q4_K_M.gguf` | `03b74727a860a56338e042c4420bb3f04b2fec5734175f4cb9fa853daf52b7e8` |
| `zaya1-8b` | ZAYA1-8B | 8.3B-A760M | Q4_K_M | `Abiray/ZAYA1-8B-GGUF` | `ZAYA1-8B-Q4_K_M.gguf` | `330ad2b15a6dabc9d955e7f10f4f7ee220180f06ee3bee4d06062218966f2c74` |

### Cloud Reference

| ID | Model | Endpoint | Auth Env Var | Constraint Mode |
| --- | --- | --- | --- | --- |
| `gemini-3.8-flash` | `gemini-3.8-flash` | `https://generativelanguage.googleapis.com/v1beta/openai/chat/completions` | `GEMINI_API_KEY` | `response_format` (`json_schema` from `grammar/dag.schema.json`) |

---

## How to Obtain and Serve Each Model

### 1. Local Models via `llama.cpp` (`b12360`)

Download the GGUF file from Hugging Face and verify its SHA256 before running:

```bash
huggingface-cli download <hf_repo> <filename> --local-dir ./gguf_models
sha256sum ./gguf_models/<filename>
```

Start `llama-server` (tested on CUDA / L4 24GB VRAM, `llama.cpp` build `b12360`) for models 1–12:

```bash
llama-server \
  -m ./gguf_models/<filename> \
  --port 8080 \
  -ngl 99 \
  --parallel 8 \
  -c 65536 \
  --cache-reuse 256 \
  --reasoning off \
  --reasoning-budget 0
```

The harness passes `grammar/dag.gbnf` in every HTTP request body (`"grammar": ...`) and sets `"cache_prompt": true` so multi-turn calls and shared system prefixes reuse KV cache.

**Special note for `zaya1-8b`:** Upstream `llama.cpp` `b12360` does not support the ZAYA MoE architecture. Serve `ZAYA1-8B-Q4_K_M.gguf` using the ZAYA-enabled `llama.cpp` fork (`commit 3750f9c`) with:

```bash
llama-server \
  -m ./gguf_models/ZAYA1-8B-Q4_K_M.gguf \
  --port 8080 \
  -ngl 99 \
  --parallel 1 \
  -c 8192 \
  --reasoning off \
  --reasoning-budget 0
```

### 2. Cloud Reference (`gemini-3.8-flash`)

Export `GEMINI_API_KEY` in the shell environment:

```bash
export GEMINI_API_KEY="your-api-key"
```

The harness calls `https://generativelanguage.googleapis.com/v1beta/openai/chat/completions` with `model: "gemini-3.8-flash"`, `reasoning_effort: "medium"`, and `response_format: {"type": "json_schema", "json_schema": {"name": "planner_turn", "strict": true, "schema": ...}}` loaded from `grammar/dag.schema.json`.
