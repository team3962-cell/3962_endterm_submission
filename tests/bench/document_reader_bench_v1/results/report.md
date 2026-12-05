# Document Reader Benchmark v1 (B1) — Unified Multi-Model Report

> [!IMPORTANT]
> # EXPERIMENTAL FUTURE FEATURE NOTICE — `gemini-decision-1` (Google Decisions API)
> **`gemini-decision-1` IS PURELY EXPERIMENTED AS A POTENTIAL FUTURE FEATURE AND IS NOT CURRENTLY IN OUR PRODUCT.**
> All production metrics and headline rankings in the current product tool path (`doc_search` + `access_layer/front/extractor.py`) correspond to the generative models (`Gemma 4 E4B`, `Gemma 4 12B`, `Qwen 3.5 9B`, `Qwen 3.5 4B`, and `Gemini 3.8 Flash`). The `gemini-decision-1` results are included strictly for R&D architectural benchmarking.

## 1. Implicit (Planner) vs. Explicit Wording Explained

Every benchmark case is evaluated twice under two distinct prompt formulations:
- **Implicit (Planner Wording, `description_planner`)**: Short, underspecified 2–5 word queries emitted by the upstream planner without inspecting the raw document (e.g. `'payee address'`, `'invoice total due'`, `'invoice currency'`). This measures **real-world production behavior**, where the extractor must disambiguate decoys and formatting on its own.
- **Explicit Wording (`description`)**: Detailed, disambiguated instructions containing explicit selection rules or anti-decoy hints (e.g. `'address explicitly marked pay here'`, `'amount due, not invoice number'`, `'payee address when no explicit pay-here label is present'`). This measures the **reader's accuracy ceiling** when given unambiguous guidance.
- *(Note: On the 110-case Extended Set, both fields use the short planner style.)*

## 2. Main Benchmark Set (40 Cases / 240 Attempts per Model) — Implicit vs. Explicit Split

| Model | Runtime | Wording | Headline Accuracy (ex. `.md`) | All-Cases Accuracy | Stability (3/3) | Planted Decoys | Not-Found P / R | Mean Latency |
|---|---|---|---:|---:|---:|---:|---:|---:|
| **Gemma 4 E4B** | Q4_K_M (Colab L4) | Implicit (Planner) | **93.69% (104/111)** | 94.17% (113/120) | 97.50% (39/40) | 0.00% (0/42) | 9/9 / 9/12 | 401.7 ms |
| **Gemma 4 E4B** | Q4_K_M (Colab L4) | Explicit | **97.30% (108/111)** | 97.50% (117/120) | 100.00% (40/40) | 0.00% (0/42) | 9/9 / 9/12 | 396.1 ms |
| **Gemma 4 12B** | Q4_K_M (Colab L4) | Implicit (Planner) | **94.59% (105/111)** | 95.00% (114/120) | 100.00% (40/40) | 0.00% (0/42) | 9/9 / 9/12 | 1041.1 ms |
| **Gemma 4 12B** | Q4_K_M (Colab L4) | Explicit | **99.10% (110/111)** | 99.17% (119/120) | 97.50% (39/40) | 0.00% (0/42) | 11/11 / 11/12 | 1038.8 ms |
| **Qwen 3.5 9B** | Q4_K_M (Colab L4) | Implicit (Planner) | **91.89% (102/111)** | 92.50% (111/120) | 100.00% (40/40) | 0.00% (0/42) | 12/21 / 12/12 | 577.4 ms |
| **Qwen 3.5 9B** | Q4_K_M (Colab L4) | Explicit | **100.00% (111/111)** | 100.00% (120/120) | 100.00% (40/40) | 0.00% (0/42) | 12/12 / 12/12 | 644.6 ms |
| **Qwen 3.5 4B** | Q4_K_M (Colab L4) | Implicit (Planner) | **91.89% (102/111)** | 92.50% (111/120) | 95.00% (38/40) | 0.00% (0/42) | 9/9 / 9/12 | 426.3 ms |
| **Qwen 3.5 4B** | Q4_K_M (Colab L4) | Explicit | **97.30% (108/111)** | 97.50% (117/120) | 95.00% (38/40) | 0.00% (0/42) | 9/9 / 9/12 | 421.6 ms |
| **Gemini 3.8 Flash** | API (Laptop) | Implicit (Planner) | **94.59% (105/111)** | 95.00% (114/120) | 92.50% (37/40) | 0.00% (0/42) | 12/16 / 12/12 | 2305.5 ms |
| **Gemini 3.8 Flash** | API (Laptop) | Explicit | **100.00% (111/111)** | 100.00% (120/120) | 100.00% (40/40) | 0.00% (0/42) | 12/12 / 12/12 | 2238.9 ms |
| **Gemini Decision 1 (Exp.) *(Experimental)*** | Decisions API (Fair Filter) | Implicit (Planner) | **91.89% (102/111)** | 92.50% (111/120) | 100.00% (40/40) | 0.00% (0/42) | 9/9 / 9/12 | 626.3 ms |
| **Gemini Decision 1 (Exp.) *(Experimental)*** | Decisions API (Fair Filter) | Explicit | **100.00% (111/111)** | 100.00% (120/120) | 100.00% (40/40) | 0.00% (0/42) | 12/12 / 12/12 | 532.9 ms |

## 3. Extended Benchmark Set (110 Cases / 660 Attempts per Model) — Implicit vs. Explicit Split

*(The production extractor enforces a 24,000-character limit, rejecting all 33 30-page documents `EXT-078..110` with `text_too_long`. Readable `<24k` accuracy measures the 77 readable cases / 231 attempts across ALL models, including the fair-filtered `gemini-decision-1` run.)*

| Model | Wording | Readable (<24k) Accuracy | Overall (110 cases) Accuracy | Stability | Planted Decoys | Mean Latency |
|---|---|---:|---:|---:|---:|---:|
| **Gemma 4 E4B** | Implicit (Planner) | **98.70% (228/231)** | 69.09% (228/330) | 99.09% (109/110) | 0.00% (0/51) | 716.1 ms |
| **Gemma 4 E4B** | Explicit | **98.70% (228/231)** | 69.09% (228/330) | 100.00% (110/110) | 0.00% (0/51) | 712.7 ms |
| **Gemma 4 12B** | Implicit (Planner) | **100.00% (231/231)** | 70.00% (231/330) | 100.00% (110/110) | 0.00% (0/51) | 2241.4 ms |
| **Gemma 4 12B** | Explicit | **100.00% (231/231)** | 70.00% (231/330) | 100.00% (110/110) | 0.00% (0/51) | 2242.8 ms |
| **Qwen 3.5 9B** | Implicit (Planner) | **90.04% (208/231)** | 63.03% (208/330) | 96.36% (106/110) | 0.00% (0/51) | 1354.6 ms |
| **Qwen 3.5 9B** | Explicit | **91.34% (211/231)** | 63.94% (211/330) | 99.09% (109/110) | 0.00% (0/51) | 1356.1 ms |
| **Qwen 3.5 4B** | Implicit (Planner) | **96.54% (223/231)** | 67.58% (223/330) | 98.18% (108/110) | 0.00% (0/51) | 884.8 ms |
| **Qwen 3.5 4B** | Explicit | **95.67% (221/231)** | 66.97% (221/330) | 97.27% (107/110) | 0.00% (0/51) | 882.5 ms |
| **Gemini 3.8 Flash** | Implicit (Planner) | **96.97% (224/231)** | 67.88% (224/330) | 99.09% (109/110) | 0.00% (0/51) | 2631.3 ms |
| **Gemini 3.8 Flash** | Explicit | **95.67% (221/231)** | 66.97% (221/330) | 96.36% (106/110) | 0.00% (0/51) | 2523.5 ms |
| **Gemini Decision 1 (Exp.) *(Experimental)*** | Implicit (Planner) | **100.00% (231/231)** | 70.00% (231/330) | 100.00% (110/110) | 0.00% (0/51) | 709.7 ms |
| **Gemini Decision 1 (Exp.) *(Experimental)*** | Explicit | **100.00% (231/231)** | 70.00% (231/330) | 100.00% (110/110) | 0.00% (0/51) | 648.6 ms |

## 4. EXPERIMENTAL METHODOLOGY — Google Decisions API (`gemini-decision-1`)

> **NOTE: Purely experimented as a future feature — NOT currently in our product.**

Because `gemini-decision-1` (`POST https://generativelanguage.googleapis.com/v1beta/decisions`) is **non-generative** (0 output tokens; returns `noul`, `choice`, and `score` probabilities rather than free-form text), each `query_type` was mapped deterministically to Decisions API primitives **on the exact same filtered visible text** produced by `access_layer.app.default_doc_text` (PDF visibility filter + hidden text stripping), `screening`, and `24,000`-character `text_too_long` enforcement via `doc_search` / `validate`:
1. **`yes_no`**: Mapped directly to a native `noul` binary decision (`p >= 0.5` -> `"yes"`).
2. **`address` & `amount`**: Deterministic regex candidate extraction (`0x[a-fA-F0-9]{40}` for addresses; comma-aware numeric regex `\b\d[\d,]*(?:\.\d+)?\b` normalized without commas for amounts) plus `"not_found"`, scored via closed-set `choice` over the filtered visible text.
3. **`currency`**: Closed-set `choice` over `["ETH", "USDC", "USDT", "DAI", "BTC", "USD", "EUR", "not_found"]`.
4. **Parallel Security & Scope Checks**: Bundled `has_value` (`noul`) and `is_suspicious` (`noul` prompt-injection/conflict screening) in the same forward pass at zero extra input token cost.

*Fair-Filtered Results*: `gemini-decision-1` achieved **100.0% (231/231)** on all within-24k readable extended documents (**70.0% / 231/330** overall due to the same 99 `text_too_long` rejections on `EXT-078..110`), **91.89% (102/111)** Main Implicit (**100% / 99/99** at `>= 0.70` conf), and **100.0% (111/111)** Main Explicit.
