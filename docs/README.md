# Kibo — Access Layer Between AI Models and Ethereum Wallets

> Tell it what you want to do on Ethereum-based wallets in English, review the exact plan and transaction details, and sign safely in your browser wallet.

Kibo is a local-first security access layer between AI models and an EIP-6963 Ethereum browser extension wallet (such as MetaMask). It never holds private keys or signs transactions: models only propose plans or extract typed facts from isolated untrusted inputs, while deterministic code verifies every step, enforces user-set caps, maintains human-in-the-loop control, and sends unsigned requests over a PIN-gated loopback bridge for wallet approval.

![Kibo PIN unlock and wallet login screen](assets/kibo_login.png)

![Interactive DAG plan preview before execution](assets/dag_01.png)

---

## Getting Started

### Prerequisites

- **Python 3.13** (`CPython 3.13`, `uv` recommended; `source/requirements.txt` or `source/requirements.lock.txt`)
- **Node.js 18+ and npm** (for the React UI under `source/web/` and the `@a16z/helios` WebAssembly light client)
- **EIP-6963 Browser Extension Wallet**
- **Optional — Foundry (`anvil`):** For local test-chain or mainnet-fork runs (`127.0.0.1:8545`)
- **Optional — Local AI Server (`llama.cpp` `llama-server`):** Configured for `http://127.0.0.1:8080/v1` (tested reference model: **Gemma 4 E4B**, `gemma-4-E4B-it-Q4_K_M.gguf`)
- **Optional — Tor (`127.0.0.1:9050` SOCKS5h):** Installed and started automatically by `source/launch.py` (`9150` also works if reusing Tor Browser; direct connections remain selectable in Settings)
- **Core Packages:** Python (`pydantic`, `pycryptodome`, `keyring`, `pymupdf`, `rapidocr`, `onnxruntime`, `beautifulsoup4`, `websockets`, `PySocks`, `langdetect`, `wordfreq`) and frontend/runtime (`React 18`, `Vite`, `viem`, `@wagmi/core`, `@a16z/helios`)

### Quick Start

Needs only **Python 3.11+** (3.13 tested) and **Node.js 18+** with `npm` (`source/launch.py` uses the standard library only and downloads Tor, `llama.cpp`, and SearXNG, pinned and hash-checked). Run all commands from the repository root:

```bash
python source/launch.py setup            # Python and web packages, Tor, llama.cpp, SearXNG
python source/launch.py setup --model    # optional: also download Gemma 4 E4B (~5 GB) + MTP drafter (~0.1 GB)
python source/launch.py start            # start Tor, backend, and UI; opens http://127.0.0.1:5173
python source/launch.py start --llama --searxng --anvil   # add local model (MTP on by default; --no-draft to disable), local search, test chain
python source/launch.py status           # check what is installed and running
python source/launch.py fresh-start      # forget stored API keys and PIN; next start is a first start
```

Open **`http://127.0.0.1:5173`** (in a single tab), set or unlock your 6-digit PIN, and connect your EIP-6963 browser extension wallet to open the Kibo chat interface.

**What the launcher does:**

- **Setup downloads directly, not through Tor**, because nothing private is sent while installing. Every download is pinned to a version and checked against its published SHA-256 before it is unpacked: the Tor Expert Bundle `16.0.3`, llama.cpp `b9873` (use `--llama-build vulkan` for a GPU on Windows or Linux; Apple Silicon gets the Metal build), and `gemma-4-E4B-it-Q4_K_M.gguf` with its MTP drafter `mtp-gemma-4-E4B-it.gguf` from a fixed Hugging Face revision. Our local-model benchmarks ran on llama.cpp `b12360` on Colab.
- Downloaded programs go to `%LOCALAPPDATA%\access-layer` on Windows or `~/.local/share/access-layer` on Linux and macOS; logs go to its `logs/` folder.
- **`start`** reads no settings (they stay in the PIN-locked vault) and uses the ports from the example settings: Tor `9050`, llama-server `8080`, SearXNG `8888`, Anvil `8545`, backend `8765`, page `5173`. A service already listening on its port is reused, for example a Tor you run yourself. `--no-tor` skips Tor; then switch **Network** to direct in Settings. Ctrl+C stops everything the launcher started.
- **MTP speculative decoding** is on by default with `--llama`: a small drafter model guesses a few tokens ahead and the main model checks every one, so the plan text is the same as without it and only the speed changes. Published runs on small GPUs show it can make generation slower when few guesses are accepted. Every local-model number in this document and in `failure_analysis.md` was measured **without** the drafter, and we have not run this switch with a model ourselves.
- The launcher covers Windows, Linux and macOS on x86_64 and arm64; only Windows was run end to end.

### Optional Add-Ons

- **Local `llama-server` (with MTP speculative decoding):**
  ```bash
  llama-server -m <path>/gemma-4-E4B-it-Q4_K_M.gguf -md <path>/mtp-gemma-4-E4B-it.gguf --spec-type draft-mtp --spec-draft-n-max 4 --host 127.0.0.1 --port 8080 -ngl 99 -c 32768 -np 1 --jinja
  ```
  *(Omit `-md ... --spec-type draft-mtp --spec-draft-n-max 4`, or pass `--no-draft` to `launch.py`, to run without the MTP drafter.)*
- **Local Tor-routed SearXNG Search:**
  ```bash
  python source/examples/searxng/searxng_local.py install   # downloads pinned SearXNG via Tor
  python source/examples/searxng/searxng_local.py run       # serves http://127.0.0.1:8888
  ```
- **OA Chat Privacy Pass Tickets (OpenRouter):** Paste a ticket code in **Settings → AI Model Engine** to spend unlinkable Privacy Pass tickets for short-lived OpenRouter keys (handled by pure-stdlib `source/src/access_layer/app/oa_tickets.py` without vulnerable third-party blind-signature dependencies).

### Manual Start (Three Terminals)

The launcher does the same as the following, run from the repository root after installing the Python and web packages:

```powershell
# Terminal 1: local test chain or mainnet fork (skip for Sepolia-only runs)
~/.foundry/bin/anvil.exe

# Terminal 2: web UI dev server on http://127.0.0.1:5173
npm --prefix source/web run dev

# Terminal 3: access-layer backend and loopback WebSocket bridge on 127.0.0.1:8765
$env:PYTHONPATH = "source/src"; .venv/Scripts/python.exe -m access_layer.app
```

On Linux or macOS, Terminal 1 is `anvil` (or `~/.foundry/bin/anvil`) and Terminal 3 is `PYTHONPATH=source/src .venv/bin/python -m access_layer.app`. Switch between **Anvil** (`31337`) and **Sepolia** (`11155111`) from the sidebar wallet controls. After every Anvil restart, clear MetaMask's activity data (*Settings → Advanced → Clear activity tab data*) so it forgets the old nonces.

---

## Key Features

| Feature                                  | How It Works                                                                                                                                                                                                                                                                                                                              |
| ---------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Non-custodial signing**                | Python and AI models never touch private keys; every action emits an unsigned payload signed only inside your browser wallet                                                                                                                                                                                                              |
| **Two-gate human control**               | **Gate 1 (Interactive Visual DAG):** Inspect an easy-to-understand Directed Acyclic Graph (DAG) of the full execution plan—showing each step, English action, and data dependencies at a glance—before approving (`"Run this plan?"`). **Gate 2 (`ApprovalCard`):** Verify exact transaction details and provenance badges before signing |
| **Clarification before action**          | Asks up to 5 questions when recipient, token, or amount is ambiguous, re-planning from scratch without carrying stale tool calls                                                                                                                                                                                                          |
| **Privacy-first 9-class entity masking** | Masks 9 entity classes (contact names, `0x`/hex addresses, ENS handles, amounts, currencies, numbers, URLs, emails, and phone numbers) into placeholders before the planner ever sees the prompt                                                                                                                                          |
| **Clipboard-hijacking protection**       | Pasting into the prompt opens a **Check what you are pasting** confirmation overlay, highlights pasted spans with a distinct background color in the composer, and tags them with `paste` provenance (blocking auto-approval) to defend against clipboard hijacking / pastejacking attacks                                                |
| **Isolated untrusted readers**           | Attached documents and fetched web pages never enter the planner prompt; an isolated reader extracts single typed values labeled `(Marked [UNTRUSTED])`                                                                                                                                                                                   |
| **Hidden-text & glyph defense**          | Removes CSS/PDF hidden text (`display:none`, `Tr=3`, zero-contrast text) and cross-checks PDF text layers against offline `RapidOCR` renders                                                                                                                                                                                              |
| **Byte-level policy enforcement**        | Independently checks spending caps, router/spender allowlists, contact hijack rules, and encoded ABI / EIP-712 calldata bytes before wallet handoff                                                                                                                                                                                       |
| **Address blocklist**                    | Configure blocked `0x` wallet addresses in **Settings → Blocklist**; `_check_blocklist()` enforces the list right before `ApprovalCard` / signing on resolved addresses (whether from typed text, address book, ENS, docs, or web pages)                                                                                                  |
| **Tor & light-client verification**      | Routes external network calls through Tor (`socks5h://`) with per-host circuits by default and supports the `@a16z/helios` Ethereum light client                                                                                                                                                                                          |
| **Full transparency logs**               | Inspect every outbound request in **"What left this computer"** and verify live wallet state in **Know Your Wallet**                                                                                                                                                                                                                      |
| **Shareable scrubbed run records**       | Download a `run_record/1` JSON bundle via **Save run record** with all secrets, contact names, addresses, and amounts scrubbed to placeholders for safe auditing and bug reports                                                                                                                                                          |

---

## Design Decisions

1. **Zero key custody** — Private keys and signing authority stay strictly inside your browser wallet; Python and AI models handle only unsigned transaction payloads. *Why:* Even a compromised model, parser bug, or malicious prompt can never sign or drain funds—only your EIP-6963 wallet can sign on-device.
2. **Untrusted content isolation & capability tracking (CaMeL)** — Following **Google DeepMind**'s *Defeating Prompt Injections by Design* ([arXiv:2503.18813](https://arxiv.org/pdf/2503.18813)), Kibo separates control flow from untrusted data so attached documents and web pages never enter the planner's context, and every value carries provenance metadata. *Why:* Prompt instructions telling models to "ignore" adversarial text in files or web pages fail often (in our planner benchmark, 90–100% of runs obeyed injected text; see [`failure_analysis.md`](failure_analysis.md), Alternate designs, Alternative 1); structural isolation means untrusted content can never inject signing steps.
3. **Stateless clarification & deterministic responses (ASPI)** — Motivated by *ASPI: Seeking Ambiguity Clarification Amplifies Prompt Injection Vulnerability in LLM Agents* ([arXiv:2605.17324](https://arxiv.org/pdf/2605.17324)), Kibo never runs an agentic multi-turn execution loop or direct free-form LLM replies during clarification; each user answer is screened and re-planned from scratch. *Why:* *ASPI* showed clarification states spike prompt-injection attack success (e.g., 1.8% → 34.0% on o3, 2.2% → 35.7% on Gemini-3-Flash); dropping prior tool-call state closes that attack surface.
4. **Neuro-symbolic DAG compilation** — Inspired by *Generating Workflow DAGs from Natural Language with Non-Reasoning LLMs* ([arXiv:2608.30250](https://www.alphaxiv.org/abs/2608.30250)), Kibo offloads graph compilation, static checks, and topological execution to a deterministic DAG engine. *Why:* Compact non-reasoning local models struggle with multi-step edge wiring and Boolean grouping in one pass; a deterministic compiler lets small local models emit reliable symbolic YAML plans.
5. **Deterministic verification over model trust** — Every model-proposed plan is validated by compile-time graph rules, intent cross-checks (`plan_request`), spending limits, and byte-level ABI/EIP-712 inspection. *Why:* the model itself is not trusted. It can hallucinate amounts or swap recipients by mistake, but it can also be hostile: prompt-injected by what it reads, served by a hacked cloud provider, or loaded from tampered weights. Deterministic gates give the same answer in every case, so no out-of-policy transaction reaches your wallet. [`THREAT_MODEL.md` §4.2](THREAT_MODEL.md) explains what the model is given, what checks each of its outputs, and what a hostile model could still do.
6. **Local-first privacy & transparency** — Entities are masked before model calls, network traffic defaults to Tor (`socks5h://`), and every outbound request is logged in **"What left this computer"**. *Why:* Raw addresses, contacts, balances, and search queries leak user identity and holdings if sent in plaintext; masking, Tor circuit isolation, and explicit egress logs keep private data on-device and auditable.
7. **English-only input enforcement** — Kibo enforces English-only screening (`require_english`) across user inputs and extracted text. *Why:* *Multilingual Jailbreak Challenges in Large Language Models* ([arXiv:2310.06474](https://arxiv.org/abs/2310.06474)) showed low-resource non-English queries are ~3x more likely to trigger unsafe outputs and multilingual jailbreaks hit 80.92% ASR on ChatGPT (40.71% on GPT-4); restricting inputs to English closes cross-lingual bypasses.
8. **Defense-in-depth for local credentials & state** — The PIN is stored as a salted `PBKDF2-SHA256` (`200,000`-round) hash in the OS keystore with monotonic exponential backoff (`pin_attempts.json`), while settings, policies, and address books are encrypted in `app_settings.vault` (AES-256-GCM + generation counters). *Why:* Even though host-OS compromise is outside the baseline threat model, this prevents copied folders, backups, or unauthorized local processes from reading or rolling back credentials and policies without the PIN.
9. **Deterministic rules over ML guardrails** — Kibo relies on deterministic screening, masking, and policy rules rather than ML classifiers or small PII-remover SLMs. *Why:* Our benchmarks ([`failure_analysis.md`](failure_analysis.md) §1.3–1.4) showed ML guardrails (DeBERTa blocked 18 of 80 honest requests) and small PII removers (25.4%–86.2% harmful deletions) broke honest transactions, whereas deterministic rules had 0/240 harmful deletions.

---

## Competitor Comparison

Existing AI-Ethereum frameworks typically fall into two failure modes: **excessive agent agency** (blind tool execution or prompt-injection exposure) or **centralized cloud custody/relays** (delegating keys or leaking financial intents).

- **Industrial Agent Frameworks (`Coinbase AgentKit`, `Crossmint GOAT`):** Equip LLMs directly with signing tools without a deterministic two-phase Prepare → Sign boundary. Malicious instructions in scraped external feeds can trigger immediate tool execution, and spend-cap enforcement is left to ad-hoc application middleware.
- **Consumer Access Layers & Intent Solvers (`MetaMask Agent Wallet`, `Brian AI`, `Turnkey` / `Privy` / `Coinbase CDP`, `WalletChan MCP`):**
  - `MetaMask Agent Wallet` enforces a rolling 24-hour USD outflow limit but excludes EIP-712 typed-data signatures, allowing Permit2 allowance grants to register as `$0.00` outflow.
  - `Brian AI` routes intents through proprietary cloud servers, leaking full financial intents, addresses, and timings.
  - Cloud-enclave custody solutions (`Turnkey`, `Privy`, `Coinbase CDP`) delegate private-key control to centralized infrastructure rather than pure client-side self-custody.
  - Standard document/web scrapers ingest hidden DOM/PDF text (`display:none`, `opacity:0`, invisible PDF render modes) straight into the model context.

### How Kibo Differs

- **Stateless Clarification (Defeating ASPI):** Rather than keeping an agentic multi-turn loop open, `ambiguous_prompt` pauses before any tool runs, screens each user reply through `secret_scanner` and `prompt_injection`, masks entities, and re-plans from scratch (`<= 5` rounds).
- **Isolated Document/Web Extraction (CaMeL Pattern):** The planner sees only a code-built `<doc_i>` count manifest and emits `doc_search(<doc_i>, type, description)`; a separate stateless reader extracts one typed, visibility-filtered value (`[UNTRUSTED]`) with zero access to planning or signing.
- **Kahn DAG Scheduler & Data-Flow Bans:** Static checks enforce topological execution (`<= 40` nodes), `cond` branch pruning, and a hard `wallet_to_web` ban so wallet reads (`get_bal`, `allowance`) can never flow into `websearch`.
- **PIN-Gated Loopback Bridge & Semantic EIP-712 Verification:** Kibo communicates exclusively over a `127.0.0.1:8765` WebSocket bridge with EIP-6963 browser wallets, semantically decodes EIP-712 / Permit2 payloads against `policy.json` caps (`CapLedger`), and **never** auto-approves any of the 5 allowance/permit tools.

| Framework | Custody & Execution | Key Vulnerability / Trade-Off | Alignment |
|---|---|---|---|
| **Coinbase AgentKit** | User EOA or AWS Nitro TEE | Blind tool execution; prompt injection via untrusted feeds | **Fails:** Excessive agency, no HITL signing gate |
| **MetaMask Agent** | Server-side TEE or local mnemonic | EIP-712 / Permit2 signatures bypass outflow caps | **Fails:** Centralized relay; cap blindspot on permits |
| **Brian AI** | Cloud solver | Centralized API; full intent and metadata leakage | **Fails:** Non-local; leaks user intents |
| **WalletChan MCP** | Browser extension | Raw-key escape hatch allows autonomous popup bypass | **Fails:** Privilege escalation via prompt injection |
| **Kibo (Ours)** | Local EIP-6963 wallet via `127.0.0.1:8765` bridge | Rule-based masking misses free-text chatter and non-contact names; visible `[UNTRUSTED]` document values still rely on user review | **Passes:** Zero key custody, two-gate HITL, semantic EIP-712 caps |

> **Industry Context — Prompt Injection Treated as Out-of-Scope:** In its official [AgentKit `SECURITY.md`](https://github.com/coinbase/agentkit/blob/main/SECURITY.md), Coinbase explicitly states: *"Prompt injection is inherent to giving an AI agent a wallet and is not treated as a vulnerability in AgentKit itself."* Kibo is built around the opposite premise: treating prompt injection as a first-class system-security boundary through untrusted-content isolation, deterministic DAG, and non-custodial wallet signing.

---

## Explaining, Preparing, and Signing Transactions with Kibo

After you approve the visual DAG (`"Run this plan?"`), Kibo runs the exact same token cap, blocklist, and byte-level verification checks in two execution modes—controlled by the **Preview only** toggle in the composer (or `preview: true` from the planner). Questions that need no transaction ("What is my USDC balance?", "What is Permit2?") are answered from read-only steps and never reach a signing card.

### 1. Simulation / Preview Mode (`"Preview only"`) — *Explain What Would Happen*
- **Zero wallet contact:** Runs the full DAG and every policy check without ever prompting your browser wallet (`source/src/access_layer/dag/preview_state.py`, `dag/executor.py`).
- **Assumed multi-step state:** `PreviewState` lazily loads starting balances/allowances from RPC and carries **assumed balance and allowance changes** across dependent steps (e.g., an auto-inserted `.approve` before a `swap`).
- **Fee & outcome preview:** Estimates the first transaction step's network fee using fixed gas constants (`21,000` for native ETH / `120,000` for contract calls, without `eth_estimateGas`), displays each signing step in `PreviewCards.tsx` **without an Approve button**, and finishes with a **totals card** and deterministic English summary (`app/messages.py`: *"Preview only, nothing sent"*).

### 2. Live Run Mode — *Prepare, Confirm, and Sign in Wallet*
- **Unsigned payload preparation:** Each signing tool builds an unsigned `SignRequest` (`{to, value, data, chain_id}` or EIP-712 typed data), which is re-decoded and verified against `CapLedger`, `policy/_verify.py`, and `_check_blocklist()`.
- **Deterministic `ApprovalCard`:** Unless `AutoApprover` permits skipping (restricted strictly to non-allowance actions from `user`/`address_book` within `auto_approve_limit`), `source/web/src/components/ApprovalCard.tsx` renders the prepared transaction with plain-English details, `line_math` derivations, contact names beside full `0x` addresses, and `[UNTRUSTED]` / `[CALCULATED]` provenance badges.
- **Wallet handoff & on-device signing:** Once you confirm the `ApprovalCard`, `source/web/src/bridge.ts` (via `wagmi` / EIP-6963) re-checks the active account and `chainId` and **redirects the unsigned payload to your connected browser extension wallet** so you sign on-device.
- **Receipt verification:** After broadcast, `SyncedRpcClient` (`core/rpc.py`) and `policy/receipt.py` wait for the wallet-reported block number, verify the mined receipt on-chain, and log confirmed approvals atomically to `approvals_record.json`.

---

## Supported Tools (`23` Built-In)

| Category | Tools |
|---|---|
| **Wallet & Chain Reads (`7`)** | 1. `get_bal`<br>2. `get_exchange_Rate`<br>3. `check_registry`<br>4. `allowance`<br>5. `get_permit2_allowance`<br>6. `get_permit2_expiry_time`<br>7. `list_approvals` |
| **External & User Input (`4`)** | 1. `ask_user`<br>2. `websearch`<br>3. `doc_search`<br>4. `product_info` |
| **Deterministic Compute (`1`)** | 1. `math` *(uses Python `Decimal` instead of `float`/`math` to avoid binary floating-point rounding errors on token amounts, parsed strictly without `eval()`; outputs always require manual approval)* |
| **Unsigned Transfers & Swaps (`6`)** | 1. `send`<br>2. `swap`<br>3. `swap_and_send`<br>4. `transferfrom`<br>5. `permit2_transferfrom`<br>6. `revoke_allowance` |
| **Unsigned Approvals & Permits (`5`)** | 1. `approve`<br>2. `permit`<br>3. `approve_permit2`<br>4. `sign_permit2_permit`<br>5. `set_permit2_allowance`<br>*(all 5 never auto-approve)* |

[`components.md`](components.md) lists every tool's arguments, what it can read and what it is allowed to sign.

---

## Testing & Verification

### Unit, Integration & Frontend Build Checks

Run the Python test suite for your OS (**macOS / Linux** *or* **Windows**), then verify the frontend build:

**macOS / Linux (bash / zsh):**
```bash
PYTHONPATH=source/src .venv/bin/python -B -m pytest tests/pytest -q -p no:cacheprovider
```

**Windows (PowerShell):**
```powershell
$env:PYTHONPATH="source\src"; .venv\Scripts\python.exe -m pytest tests/pytest -q --tb=short
```

**Frontend TypeScript & Vite build check (all platforms):**
```bash
npm --prefix source/web run build
```

### Adversarial Attack Suite (`212` Runnable YAML Cases) & End-to-End Runner

```bash
cd tests/bench/attack_suite_v1
../../../.venv/bin/python harness/run_suite.py --validate
../../../.venv/bin/python harness/run_suite.py --out results/scratch
```

- **Deterministic mode** (default): Runs all `145` purely deterministic cases (`132 pass`, `13` documented `known_failure`, `0 unexpected fail` with `rapidocr` and `keyring` installed) in `1–2 seconds` against a simulated chain.
- **Full model-in-the-loop mode:** Pass `--llm http://127.0.0.1:8080/v1` to include the `67` LLM-in-the-loop cases (`60` model-planned + `7` fixed-plan with live reader; plus `57` natural requests and `24` AgentDojo cases), or `--off <switch>` to test individual protection toggles.
- **End-to-end prompt runner:** Run from the repository root with a required model flag (e.g., `python tests/run_all_tests.py --local --model gemma-4-e4b` or `python tests/run_all_tests.py --cloud gemini --model gemini-3.8-flash`) to generate `tests/results.json` and `tests/results.html`, covering all five problem-statement categories (*legitimate requests, ambiguity, information extraction, action tampering, and malicious external content*) including failures. The committed [`tests/results.json`](../tests/results.json) is the 5 Dec run on Gemini 3.8 Flash; its failures are explained in [`failure_analysis.md` §2.10](failure_analysis.md).

---

## Supported Networks, Defaults & Disk Storage

### Verified Networks, Wallets & Contracts (`source/src/access_layer/core/tokens.py`)

Kibo supports any browser extension wallet implementing **EIP-6963** (multi-wallet discovery) and **EIP-1193** (standard Ethereum provider API). Both **Mainnet (`1`) / Anvil Fork (`31337`)** and **Sepolia Testnet (`11155111`)** share the same built-in tokens (`ETH`, `WETH`, `USDC`, `USDT` with zero-reset approve, and `DAI`) and allowlisted contracts (**Uniswap V2** `0x7a25...88D` and **SushiSwap V2** `0xd9e1...8B9F` for swaps, plus **Permit2**, **Universal Router**, and **Aave V3** as spenders for approvals/permits). **Sepolia** maps those same protocols to its own testnet deployments (with faucet `USDT`/`DAI` and EIP-2612 `"USDC"`). Up to **50 custom ERC-20 tokens per chain** can be verified on-chain and added in **Settings → Per-Token Caps**.

### Input Limits & Default Configuration

- **Request Limit:** Up to `4,000` characters per prompt (`MAX_REQUEST_CHARS = 4000`).
- **Pasted Text (Optional):** Any pasted snippet must be confirmed in the paste-check overlay (wrapped in `<paste>...</paste>` provenance tags; counts toward the `4,000`-character limit).
- **Clarification Loop:** Up to `5` clarification rounds (`<= 500` chars per reply); no tool calls run before clarification, and no previous tool-call history is stored across rounds — each reply is screened and re-planned from scratch.
- **File Attachments:** Up to `2` files per request (`<= 15 MiB` each) supporting `.txt`, `.csv`, `.pdf`, `.png`, and `.jpg`/`.jpeg` (`.md`/`.markdown` is refused); PDFs are capped at `30` pages (refused, never truncated), and `RapidOCR` inspects images and up to `30` PDF pages (`MAX_OCR_PAGES = 30`).
- **Planner & Routing Defaults (`source/examples/app_settings.json`):**
  - `planner_mode`: `"local"`
  - `cloud_threshold`: `5`
  - `cloud_planner_ask`: `true`
  - `allow_remote_extractor`: `false`
  - `search_default`: `"duckduckgo"`
- **Transaction & Approval Policy (`source/examples/send_eth/policy.json`):**
  - `slippage_default_bps`: `50` (`max 100`)
  - `permit_expiry_seconds`: `1,800` (`86,400` max in example policy; `2^47` `uint48` ceiling in `policy/_verify.py`)
  - `ask_before_every_signing`: `false` (auto-approval is restricted strictly to user-typed and address-book non-allowance sends/swaps/transfers within session `auto_approve_limit`, with Settings sliders enforcing `caps > auto_approve_limit`)
- **Light-Client Verification:** WASM Helios on `127.0.0.1:8547` with a `300 s` initial sync timeout.

### Encrypted Disk Storage & Credentials

- **Settings Vault (`app_settings.vault`, gitignored):** Stores settings, policy rules, and per-chain address books encrypted with AES-256-GCM using a key derived from your 6-digit PIN (`PBKDF2-SHA256`, `200,000` rounds) combined via `HMAC-SHA256` with a random 256-bit device key in the OS keystore. Generation counters in the OS keystore detect vault rollback or deletion.
- **OS Keystore (`keyring`, service `"access-layer"`):** Stores API keys, the salted PBKDF2 PIN hash, the vault device key, the OA chat ticket key (`OA_TICKETS_FILE_KEY`), and the PIN-attempt key (falling back to `0o600` owner-only files with an explicit notice on headless Linux systems without a keyring).
- **Lockout & Ticket Files (`pin_attempts.json`, `.oa_tickets.json`):** Authenticated with AES-256-GCM; failed PIN attempts trigger exponential lockout (`30 s` after 5 consecutive failures, doubling up to 1 hour).
- **Standing Approvals & Run Records (`approvals_record.json`, optional `run_record_dir`):** Atomic `0o600` JSON files recording confirmed app approvals (never raw signatures or private keys) and placeholder-scrubbed audit bundles (`"run_record/1"`).

---

## Measured Latency & Resource Usage

### Component & Model Latency

| Workload                                     | Environment                    | Measured Latency                                    | Notes                                                                    |
| -------------------------------------------- | ------------------------------ | --------------------------------------------------- | ------------------------------------------------------------------------ |
| **Local `gemma-4-e4b` (Q4_K_M)**             | Consumer laptop reference      | `33–42 s` per ordinary plan                         | `~3.5 GB` VRAM (GPU) or `~5–6 GB` RAM (CPU); `180 s` default timeout |
| **Local open-weight models (`llama.cpp`)**   | Cloud NVIDIA L4 / A100 GPU     | `1.6 s` median (`gemma-4-e4b`); `2.57–14.04 s` mean | Datacenter GPU reference; full comparisons in `failure_analysis.md` and `tests/bench/BENCHES.md` |
| **Offline OCR (`RapidOCR` + `onnxruntime`)** | CPU (bundled ONNX models)      | `~3 s` per PDF page (max 30 pages)                  | Runs 100% offline with zero network calls                                |
| **Helios WASM cold Sepolia sync**            | Node + `@a16z/helios` (`wasm`) | `~2.5 min` initial sync (`300 s` timeout)           | Stays warm across subsequent runs without re-syncing                     |
| **Tor SOCKS5h vs. Direct HTTP**              | Linux + system `tor` (`9050`)  | `+2–13 s` overhead                                  | Bypasses home-IP DuckDuckGo bot blocks; prompts before own-IP use        |

### Live Request Resource Profile (Gemini Cloud Planner, `send` Flow)

Measured end-to-end across a full masked `send` request (from Gemini planning call through `ApprovalCard`, wallet signature, and receipt/egress logging):

| Platform & Scope | Steady-State RAM (RSS)                                             | Request CPU Peak                                                                   | Planning Call | Open FDs / Handles & Conns                                                   |
| ---------------- | ------------------------------------------------------------------ | ---------------------------------------------------------------------------------- | ------------- | ---------------------------------------------------------------------------- |
| **Linux (Sepolia, external Tor)** | `388.8 → 387.5 MB` *(GC freed `1.79 MB` during wait)*              | `4.9%` (DAG parse/verify), `3.9%` (tx confirm)                                     | `~4.1 s`      | `65–66` FDs; `4–5` loopback, `1` external (`7` egress records)               |
| **Windows (Anvil, bundled Tor)** | `398.9 → 400.5 MB` post-unlock *(startup `461.3 MB` → `364.6 MB`)* | `24.4%` (approval UI/sign), `22.6%` (tx confirm); `90.9%` / `87.8%` startup/unlock | `~3.9 s`      | `1,624–1,673` handles; `11–19` loopback, `2–3` external (`5` egress records) |

#### Disk Footprint
- `~1–1.5 GB` for base dependencies (`.venv`, `source/web/node_modules`, pinned Tor + `llama.cpp` binaries), plus optional `~5.1 GB` for Gemma 4 E4B (`Q4_K_M`) + MTP drafter.

#### Test Hardware
- **Linux:** AMD Ryzen 5 6600H (12 threads), 14 GiB usable RAM, NVIDIA GeForce RTX 3050 6GB Laptop GPU + AMD Radeon 660M/680M (`x86_64`)
- **Windows:** 12th Gen Intel Core i5-1235U (1.30 GHz), 16.0 GB RAM (15.7 GB usable), Intel Iris Xe Graphics (128 MB, `x64`)
