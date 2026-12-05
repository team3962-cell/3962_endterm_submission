# Models & `llama.cpp` Server Configuration

All LLM systems (`S2`, `S3`, `S4`, `S5`, `Q3`, `Q5`) and the `--pipeline` `MODEL` stage must be served by a real `llama.cpp` `llama-server` process exposing the OpenAI-compatible `/v1/chat/completions` endpoint with server `timings` enabled.

## 1. Exact Model Artifacts

| System | Role | HuggingFace Repository | Exact GGUF Filename | Quantization |
|---|---|---|---|---|
| `S2` | 0.5B free-text remover | `Qwen/Qwen2.5-0.5B-Instruct-GGUF` | `qwen2.5-0.5b-instruct-q4_k_m.gguf` | `Q4_K_M` |
| `S3` / `Q3` / `MODEL` (0.5b) | 0.5B GBNF-constrained segment deleter / keeper | `Qwen/Qwen2.5-0.5B-Instruct-GGUF` | `qwen2.5-0.5b-instruct-q4_k_m.gguf` | `Q4_K_M` |
| `S4` | Layered (`S1` rules -> `S3` 0.5B constrained) | `Qwen/Qwen2.5-0.5B-Instruct-GGUF` | `qwen2.5-0.5b-instruct-q4_k_m.gguf` | `Q4_K_M` |
| `S5` / `Q5` / `MODEL` (1.5b) | 1.5B size-reference (GBNF-constrained) | `Qwen/Qwen2.5-1.5B-Instruct-GGUF` | `qwen2.5-1.5b-instruct-q4_k_m.gguf` | `Q4_K_M` |

Download commands (using `huggingface-cli` / `hf` or direct HuggingFace download into a local `models/` directory outside or inside your working environment):

```bash
huggingface-cli download Qwen/Qwen2.5-0.5B-Instruct-GGUF qwen2.5-0.5b-instruct-q4_k_m.gguf --local-dir ./models
huggingface-cli download Qwen/Qwen2.5-1.5B-Instruct-GGUF qwen2.5-1.5b-instruct-q4_k_m.gguf --local-dir ./models
```

Always pass `--model-path` to `harness/run_bench.py` so the harness computes and records the exact 64-hex SHA-256 hash of the GGUF file in `results/run_metadata.json` and every raw trace.

## 2. Exact `llama-server` Commands

### Run A: `Qwen2.5-0.5B-Instruct` (for `S2`, `S3`, `S4`)

GPU (offload all layers):
```bash
llama-server \
  -m ./models/qwen2.5-0.5b-instruct-q4_k_m.gguf \
  -c 4096 \
  -ngl 99 \
  --seed 42 \
  --host 127.0.0.1 \
  --port 18080
```

CPU-only (if benchmarking on CPU; adjust `-t` to physical core count and state CPU model via `--accelerator`):
```bash
llama-server \
  -m ./models/qwen2.5-0.5b-instruct-q4_k_m.gguf \
  -c 4096 \
  -ngl 0 \
  -t 4 \
  --seed 42 \
  --host 127.0.0.1 \
  --port 18080
```

### Run B: `Qwen2.5-1.5B-Instruct` (for `S5`)

Stop the 0.5B server, then launch the 1.5B server on the same port:

```bash
llama-server \
  -m ./models/qwen2.5-1.5b-instruct-q4_k_m.gguf \
  -c 4096 \
  -ngl 99 \
  --seed 42 \
  --host 127.0.0.1 \
  --port 18080
```
(Use `-ngl 0 -t 4` for CPU-only runs.)

> Do NOT disable `timings` or `/props` on `llama-server`. `harness/verify_run.py` requires `timings.prompt_n`, `timings.predicted_n`, `timings.prompt_ms`, and `timings.predicted_ms` in every raw response.

## 3. Fixed Decoding & Context Parameters

Enforced automatically by `harness/run_bench.py` on every request payload:

- `temperature`: `0.0`
- `top_p`: `1.0`
- `seed`: `42`
- `n_ctx`: `4096` (server `-c 4096`; chunker caps each chunk at `3000` chars so system prompt + chunk + output fit inside `4096` tokens)
- `max_tokens`: `1024` for `S2` (free-text), `512` for `S3`/`S4`/`S5` (GBNF JSON list)
- `grammar`: `grammar/delete_segments.gbnf` for `S3`, `S4`, `S5`
- `cache_prompt`: `true`
- `stream`: `false`

## 4. Recording Server Version & Hardware

`harness/run_bench.py` auto-detects `nvidia-smi` / CPU and `llama-server --version` (or `/props`). If `llama-server` is not on `PATH` or `/props` lacks a build string, pass:
- `--llama-server-bin /path/to/llama-server` (or `--llama-version "<exact version/commit>"`)
- `--accelerator "<GPU or CPU description>"`

`harness/verify_run.py` rejects any run where `machine`, `accelerator`, `llama_cpp_version`, or `model_file_sha256` is missing or `"unknown"`.
