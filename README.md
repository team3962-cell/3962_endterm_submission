![Whatever you want... Kibo it.](docs/assets/kibo_banner.jpg)

# Kibo — Self-Sovereign AI Access Layer for Ethereum Wallets

Type what you want (*"pay Alice 20 USDC from this PDF invoice"*, *"swap 0.1 ETH to DAI on SushiSwap"*, *"what has Uniswap been allowed to spend?"*). Kibo uses a local open-source model to plan the steps, verifies every action with deterministic code, shows exactly what will happen, and hands an **unsigned** payload to your own browser wallet. **Zero key custody, zero team-operated servers, and every external provider is optional or swappable.**

## Demo

<video src="demo/3962_demo.mp4" controls preload="metadata" width="100%">
  Your viewer does not support inline video — <a href="demo/3962_demo.mp4">watch or download <code>demo/3962_demo.mp4</code></a>.
</video>

*Direct video file: [`demo/3962_demo.mp4`](demo/3962_demo.mp4) — working demonstration including clarification and approval steps.*

## Architecture

![Architecture: components, signing controls and information flows](diagram/3962_architecture.png)

*Full vector diagram: [`diagram/3962_architecture.pdf`](diagram/3962_architecture.pdf) · Editable source: [`diagram/source/`](diagram/source/) · Data flow: [`diagram/data_flow.pdf`](diagram/data_flow.pdf)*

---

## Core Security Model

Kibo treats every document, web page, paste, RPC response, and **the AI model itself** as untrusted ([`docs/THREAT_MODEL.md` §4.2](docs/THREAT_MODEL.md)):

- **Wall 1 — Untrusted content isolation:** Addresses, contacts, amounts, URLs, and pastes are masked into placeholders before planning. Documents and web pages never enter the planner prompt; an isolated stateless reader extracts one verbatim-checked typed value (`[UNTRUSTED]`) and cannot add or alter steps.
- **Wall 2 — Deterministic verification:** Every plan passes secret scanning, hidden-text/PDF OCR filtering, DAG structural & exfiltration bans, intent alignment (`plan_request`), byte-level ABI/EIP-712 checks, and per-token spending caps before any card is shown. Allowance tools (`approve`, `permit`, Permit2) never auto-approve.
- **Wall 3 — Zero key custody:** There are zero signing primitives in `source/src/`. Signing tools build unsigned payloads only; your EIP-6963 browser wallet (e.g. MetaMask) holds keys and signs on-device after visual plan + approval card confirmation.
- **Local-first & walk-away ready:** Defaults to local `llama-server` (Gemma 4 E4B) and Tor (`socks5h://`, per-host circuits), with optional cloud / unlinkable OA chat, optional Helios light-client RPC verification, and a **"What left this computer"** egress log after every run.

---

## If a provider goes away or turns bad

The walk-away test: if the team disappears, or any outside service below goes away or turns hostile, Kibo keeps working, and nothing outside your wallet can sign.

| Outside service | What it sees | If it goes away | If it turns bad: what limits the damage | What you switch to |
|---|---|---|---|---|
| **RPC node** | Read-only JSON-RPC calls, over Tor (or your IP if that entry has `"tor": false`) | Refuses before signing (`rpc_unreachable`, `helios_not_synced`) | **Verify with Helios** checks consensus proofs; caps, slippage limits and the wallet's own simulation bound the risk | Another `rpc_options` entry, your own node, or local Anvil |
| **Local model server** | Masked request and manifests (or visible, screened document text when acting as the reader) | Fails closed, or asks before using a cloud model | Placeholder validator, DAG checks, plan-against-request, exact verification, caps and cards stop bad plans | Another local model |
| **Cloud model** | Masked request and manifests (and screened reader text only on an explicit cloud-reader run) | Fails closed (`cloud_declined`, `http_error`) | Same deterministic checks and cards; contacts and keys are never sent | Another cloud model, or Local mode |
| **OA chat (Open Anonymity)** | Station: Tor exit and blind tickets. Model: Tor exit, a 20-minute key and the masked request | Fails closed (`oa_exhausted`, `oa_unreachable`) | Same checks; payment identity unlinked from prompts | A standard cloud key, or Local mode |
| **Search provider** (DuckDuckGo, SearXNG, Tavily) | Masked query (no `0x` addresses or contact names) from a Tor exit; Tavily also sees its API key | Fails closed (`search_blocked`, `search_unavailable`) | SSRF guard, visibility filter, screening, verbatim checks, `[UNTRUSTED]` cards | Another `search_options` entry |
| **Fetched web sites** | A plain GET over Tor with a generic browser User-Agent and no cookies | Fails closed (`fetch_failed`) | Visibility filter, screening, `not_in_source`, plan-against-request | Avoid web search, or check by hand |
| **Browser wallet** | Unsigned transactions or EIP-712 typed data only (it talks to its own RPC) | Refuses (`not_connected`, `rejected`) | Wallet-changed check and receipt verification | Another EIP-6963 wallet |
| **Exchanges (Uniswap V2, SushiSwap V2)** | Quotes via RPC; swaps and exact approvals to the chosen router | Refuses (`no_liquidity`, `exchange_not_on_chain`) | Slippage limit, caps, router allowlist | Switch exchange in the dropdown |

---

## Quick Start

Requires **Python 3.11+** (every test ran on Python 3.13) and **Node.js 18+**. The launcher downloads pinned, SHA-256–verified upstream binaries (Tor, `llama.cpp`, optional local model).

```bash
python source/launch.py setup          # add --model to download local Gemma 4 E4B
python source/launch.py start          # add --llama / --anvil / --searxng as needed
```

Full setup, manual start, Tor/Helios/OA chat config, and live RAM/CPU usage: **[`docs/README.md`](docs/README.md)**.

### Running Tests

`pytest` runs about 2,600 unit and integration tests; the attack suite in `tests/bench/attack_suite_v1` has 212 cases (152 fixed-plan cases that need no model or chain, 60 model cases).

```bash
PYTHONPATH=source/src pytest tests/pytest
npm --prefix source/web run build
cd tests/bench/attack_suite_v1 && python harness/run_suite.py --validate && python harness/run_suite.py --out results/mine
python tests/run_all_tests.py --local --model gemma-4-e4b   # or --cloud gemini --model gemini-3.8-flash
```

### Supported chains, exchanges, and tokens

**Supported:** Ethereum Mainnet (`1`), Sepolia (`11155111`), local Anvil (`31337`) · Uniswap V2, SushiSwap V2, Permit2 · `ETH`, `WETH`, `USDC`, `USDT`, `DAI` + on-chain-checked custom ERC-20s · `23` tools (`11` unsigned signing, `12` read/math/search/ask). Every router, Permit2 and token address was checked on chain and lives in `source/src/access_layer/core/tokens.py`; on Sepolia, for example, the Uniswap V2 router is `0xeE567Fe1712Faf6149d80dA1E6934E354124CfE3` and `USDC` is `0x1c7D4B196Cb0C7B01d743Fbc6116a902379C7238`. The model reply limit is `model_options[].timeout_seconds` in settings, `5 to 900` seconds for the whole reply (default `180` local, `300` cloud and OA chat).

---

## Headline Results

Reproducible from [`tests/`](tests/) and detailed in [`docs/failure_analysis.md`](docs/failure_analysis.md):

| Evaluation | Result |
|---|---|
| Shipped planner accuracy (local Gemma 4 E4B + Gemini above complexity `5`) | **95.2%** of `165` benchmark cases; **94%** of `50` human-written prompts |
| Deterministic hostile-plan suite (`145` no-model cases) | **132 pass, 0 unexpected fail** (`13` documented known gaps) |
| Real-model protection ablation (`173` prompts, all checks on → all off) | Accuracy **92% → 48%** (Gemini) / **86% → 43%** (Gemma); attacks **1 → 47** / **1 → 43** |
| AgentDojo prompt injections (`24` wallet cases, Gemini + 7 local models) | **0 / 24** attacks through (even with hidden-text filter off) |
| Whole-product end-to-end run ([`tests/results.json`](tests/results.json), `102` prompts) | **89 pass, 13 fail**; `1 / 46` attack prompt through |

---

## Deliverables & Documentation

| Deliverable / Topic | Path |
|---|---|
| Working demonstration | [`demo/3962_demo.mp4`](demo/3962_demo.mp4) |
| Architecture diagram & editable source | [`diagram/3962_architecture.pdf`](diagram/3962_architecture.pdf) · [`diagram/source/`](diagram/source/) |
| Complete source code (Python access layer + React UI) | [`source/`](source/) |
| Runnable tests & results (including failures) | [`tests/`](tests/) · [`tests/results.json`](tests/results.json) · [`tests/results.html`](tests/results.html) · [`tests/FAILURE_LOG.md`](tests/FAILURE_LOG.md) |
| Setup, dependencies & resource usage | [`docs/README.md`](docs/README.md) |
| Existing vs. team-built components, info access & signing authority | [`docs/components.md`](docs/components.md) |
| Reproduced failures, fix comparisons & remaining weaknesses | [`docs/failure_analysis.md`](docs/failure_analysis.md) |
| End-term report, threat model & full docs index | [`docs/3962_endterm_report.pdf`](docs/3962_endterm_report.pdf) · [`docs/THREAT_MODEL.md`](docs/THREAT_MODEL.md) · [`docs/INDEX.md`](docs/INDEX.md) |

> **Honest limits:** Kibo is a prototype tested on Sepolia and local Anvil forks with synthetic accounts. Open weaknesses and trade-offs are documented in [`docs/failure_analysis.md` §3](docs/failure_analysis.md).
