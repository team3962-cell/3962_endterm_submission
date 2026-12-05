# Models

The five entries and their Hugging Face repositories, filenames, and SHA256 values are recorded in `models.json`. All llama.cpp servers use `--parallel 1 -c 65536`: b12360 corrupted multi-turn prompts with parallel slots, so one slot preserves the exact conversation.

| Model ID | Variants | Provider |
| --- | --- | --- |
| `qwen3.5-9b` | v0 | llama.cpp |
| `gemma-4-12b` | v1, v0 | llama.cpp |
| `qwen3.5-4b` | v0 | llama.cpp |
| `gemma-4-e4b` | v0 | llama.cpp |
| `gemini-3.8-flash` | v0 | Gemini OpenAI-compatible API |
