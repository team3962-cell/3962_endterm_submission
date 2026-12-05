# Codebase & Modules Reference (`src/access_layer/` & `web/`)

> **Verified baseline:** `main` @ `7464b67` (3 Dec 2026, incorporating Red-Team Round 2 Fixes [`FL-107`](../../tests/FAILURE_LOG.md#FL-107)–[`FL-136`](../../tests/FAILURE_LOG.md#FL-136), PIN-Encrypted Vault, Exponential-Backoff Rate Limiter, 23 Tools). Describes the live code under `source/src/access_layer/` and `source/web/src/`.

---

## 1. Repository & Package Architecture

```text
src/access_layer/
  core/        Shared Pydantic contracts, Registry, TokenList, ABI codecs, JSON-RPC client (incl. SyncedRpcClient), ENS helpers, ModuleError, approval_record
  tools/       23 self-registering tools (11 read/compute/ask + 12 signing / product_info alias) + base.py helpers + per-chain spenders/routers
  visibility/  Static PDF & HTML visibility filters (pdf_visibility_filter.py, visible_text.py, ocr.py via rapidocr, FL-109, FL-123, FL-125)
  screening/   Deterministic secret scanner (BIP-39/hex/Base58/API keys/64-hex, FL-107), prompt-injection rules (FL-108, FL-126), placeholder_validator
  webfetch/    SSRF-safe HTTP(S) fetcher (via net.transport, FL-127, FL-128, FL-131), DuckDuckGo/SearXNG/Tavily search providers, typed answer extractor/validator
  net/         Central outbound transport (transport.py): Tor SOCKS5h default, IsolateSOCKSAuth per run/OA chat key, per-prompt own-IP fallback (FL-129, FL-130), strict redirect/proxy blocking
  front/       Entity/paste tagger, complexity scorer, planner (local/cloud/OA chat + 1 retry), reader, deterministic chat-message renderer, tagger amount masking, `doc_search` leaf `yes_no`/`not_found` handling, local server connection hint
  dag/         YAML/DAG parser, static_checks, Kahn scheduler, executor, preview_state, display_names (friendly error messages for `unsupported_action`/`planner_error`, plain refusal via `FIX83`)
  policy/      Trust origins, CapLedger, AutoApprover, _verify (calldata/EIP-712/amounts, FL-118, FL-119, FL-120, FL-121, FL-122), plan_request, receipt verification, summary
  bridge/      127.0.0.1-only WebSocket server (Origin check, PIN-gated session, idempotency, cancel/timeout) & synchronous adapters
  app/         AppSession orchestrator, settings_vault (AES-256-GCM settings/book vault, generation counter + reset/accept older flags), pin_attempts (exponential-backoff rate limiter with monotonic floor & per-computer key), settings/policy/address-book loader & saver, secrets_store (OS keyring), .pin.key auth, oa_tickets (OA chat, encrypted AES-256-GCM), HeliosManager (stderr loop fix FL-136), EgressRecorder, RunRecord, app_info
  runner/      Headless DAG runner CLI (local loopback RPC only)
web/src/       React + Vite + TypeScript + wagmi/viem EIP-6963 browser page (PlanView graph, ApprovalCard, LoginGate with centered Kibo login hero, SettingsCenter with `PlannerModeSwitch`, ToolsPanel, WalletOverlay with `wallet_changed` overlay title, ResultPanel multi-column node table & progress ring, ComposerPanel, WhatLeftPanel, Graph Explorer DAG cards)
```

### Core Cross-Module Rules
- **No private keys or signing in Python:** Python only constructs unsigned `SignRequest` objects (`kind: "transaction"` with `to`, `value`, `data`, or `kind: "typed_data"` with EIP-712 `domain`, `types`, `primaryType`, `message`). Signing occurs strictly inside the browser extension wallet via EIP-6963 / `wagmi`.
- **Uniform errors:** Every module failure raises `ModuleError(module, code, message, details)` (defined in `core/errors.py`). Error `details` for `insufficient_balance` and `insufficient_allowance` are never forwarded to the browser page.
- **Typed contracts & Registry:** Every tool registers in `TOOLS` (`core/registry.py`) via `src/access_layer/tools/__init__.py` auto-discovery. Tools receive chain/account/RPC/callback dependencies exclusively through `ToolContext`.
- **Removed / unbuilt components:**
  - `DeBERTa` ML injection classifier (`30a365d`, 23 Nov): **removed** from `src/` (14.5% false positive rate).
  - `guard_egress` (`FIX38`): **deleted** from `src/`.
  - `0.5B` / `1.5B` LLM PII remover: **not wired** (`remover_bench_v2` showed 25.4%–86.2% harmful deletions vs 0/240 for rules).
  - `ens_resolve` tool (`FIX42`): **removed** from `tools/`; ENS names resolve via the Address Book / pre-resolution pipeline.
  - Rule D3 (`F9`) and planner DRY sampling (`v3_2_dry`): **removed / dropped**.
  - `internet_check` / `internet_status`: **completely removed** (`FIX62b`, [`FL-087`](../../tests/FAILURE_LOG.md#FL-087)).

---

## 2. End-to-End 11-Stage Request Lifecycle (`app/session.py`)

1. **Startup & Settings (`app/__main__.py`, `app/session.py`, `app/secrets_store.py`):** Loads `--settings` (default `examples/app_settings.json`), OS keystore (`keyring==25.6.0`, migrating legacy `.env` secrets on start via `migrate_secrets_on_start()`), `.pin.key` (PBKDF2-SHA256 hash, `0600`), address book(s) (per `chain_id` via `address_books` or default `address_book`), and `policy.json`. Vault settings support generation counters and `--reset-settings-vault` / `--accept-older-settings-vault` flags (`R2-C-1`/`G-1`, [`FL-112`](../../tests/FAILURE_LOG.md#FL-112)). Probes Tor (`check.torproject.org/api/ip`), local Helios capability (`wasm` via `web/scripts/helios-rpc.mjs` or `native`, stderr loop fixed in [`FL-136`](../../tests/FAILURE_LOG.md#FL-136)), and RPC reachability.
2. **Bridge & PIN Session (`bridge/server.py`, `app/pin_attempts.py`, `web/src/components/LoginGate.tsx`):** Before PIN unlock (`pin_required=True` / `pin_configured=True`), `BridgeServer` accepts only `hello` and `pin_auth`. `pin_attempts.json` uses AES-256-GCM under a per-computer keystore key with monotonic floor ([`FL-117`](../../tests/FAILURE_LOG.md#FL-117)). Startup has a `"starting, try again"` gate ([`FL-115`](../../tests/FAILURE_LOG.md#FL-115)). Refreshing, closing, or clicking **Lock** clears the in-memory session token and cancels any active run.
3. **Input Validation & Visibility (`bridge/server.py`, `visibility/`, `visibility/ocr.py`):** Enforces `4,000` char prompt limit, `<= 10` `<paste>` blocks, `<= 2` attachments (`<= 15 MiB` each; strictly `text/plain`, `text/csv`, `application/pdf`, `image/png`, `image/jpeg`; `.md`/`.markdown` refused). PDFs & images (`<= 30` pages) run through `pdf_visibility_filter.py` and `ocr.py` (using `rapidocr==3.10.0` with bundled models, runtime download monkeypatched off, line-crop OCR [`FL-125`](../../tests/FAILURE_LOG.md#FL-125) same-font/size/color/column right-edge join, PDF hidden `<2pt` scaling & aspect ratio `>4` checks [`FL-123`](../../tests/FAILURE_LOG.md#FL-123), CSS `lab`/`lch`/`oklab`/`oklch` -> RGB conversion [`FL-124`](../../tests/FAILURE_LOG.md#FL-124), `strip_boilerplate` preserving `<style>` and never lifting nodes from hidden ancestors [`FL-109`](../../tests/FAILURE_LOG.md#FL-109), fail-closed `rendered_unavailable` if OCR is off/missing) to keep only valid `VISIBLE` content.
4. **Screening & Tagging (`screening/`, `front/tagger.py`):** Runs secret check before `_number_words_to_digits` ([`FL-107`](../../tests/FAILURE_LOG.md#FL-107)), checks raw paste-tag breakouts ([`FL-108`](../../tests/FAILURE_LOG.md#FL-108) `RT2-T-C1`), and uses lowercase `require_english` ([`FL-126`](../../tests/FAILURE_LOG.md#FL-126)). Scans prompt, pastes, and attachments via `secret_scanner` (BIP-39, hex/Base58, API keys like `sk-proj-`, `sk-`, and 64-hex keys; aborts with `secret_in_request` if found in user prompt, redacts attachments) and `prompt_injection` (deterministic rules + English checks; `WEB3_TERMS` includes `"sushiswap"`). `tag_request()` masks addresses, names, amounts, currencies, decimal commas, fiat, and `<paste>` blocks into placeholders (`<name_1>`, `<amount_1>`, etc.), escapes `&`/`<`/`>` to `&amp;`/`&lt;`/`&gt;`, builds `<doc_0>` (`app_info.py`) as the live app-info manifest, and builds `DisplayNames`.
5. **Routing & Planning (`front/complexity.py`, `front/planner.py`):** Scores complexity (`CONDITION_PHRASES`). In `planner_mode="local"` (default `duckduckgo` search), routes `< cloud_threshold` to local LLM and `>= cloud_threshold` (or on local failure/timeout with user confirmation) to `cloud_llm` / `OaChatLlm` (after per-run `"Approve"` prompt if `cloud_planner_ask=true`). Uses single-call Option C prompt (`prompts/one_model.txt`) with 1 retry on invalid output. If `action: ask`, asks up to 5 clarification rounds (`MAX_CLARIFICATION_ROUNDS = 5`; 500-char clarifications excluded from 4,000-char user input cap) without timeout.
6. **Static & Request Checks (`screening/placeholder_validator.py`, `dag/static_checks.py`, `policy/plan_request.py`):** Validates placeholder origins/types, DAG shape/acyclicity/tool args, and `check_plan_against_request` (prevents doc/web addresses from stealing payment from a named contact across *all* payment paths, blocks unrequested approvals/permits/revokes, checks output tokens, enforces per-request caps).
7. **Plan Graph Approval (`bridge` `question` -> `PlanView.tsx`):** Sends `planning` nodes + `complexity` to UI; pauses for `"Run this plan?"` (`"Run this plan"` / `"Don't run"`).
8. **Execution & Extraction (`dag/executor.py`, `dag/scheduler.py`, `webfetch/`, `net/transport.py`):** Runs nodes in Kahn topological order. `doc_search`/`websearch` read through visibility filters and selected reader (`"local"` default, or per-run `"cloud"` opt-in). All non-loopback HTTP(S) goes via `net/transport.py` (`socks5h://127.0.0.1:9050` with per-run `IsolateSOCKSAuth`, or per-prompt `"Use my IP for this prompt"` / `"tor": false` fast-skip, strict proxy & redirect handlers dropping secret headers on cross-host redirects [`FL-127`](../../tests/FAILURE_LOG.md#FL-127), bounded error-body reads [`FL-128`](../../tests/FAILURE_LOG.md#FL-128), own-IP prompt restricted to configured host [`FL-129`](../../tests/FAILURE_LOG.md#FL-129), `ipaddress` SSRF block for `127.1`/`0x7f000001`/`169.254.169.254`/`0.0.0.0`/`::` [`FL-130`](../../tests/FAILURE_LOG.md#FL-130), whole-URL `websearch` check [`FL-131`](../../tests/FAILURE_LOG.md#FL-131), and **OA chat fallback now asking user with default Deny and logging ([`FL-132`](../../tests/FAILURE_LOG.md#FL-132))**). `SyncedRpcClient` waits for wallet-reported block numbers (`rpc_behind_wallet` if >60s). `check_doc_token_against_request` refuses doc-chosen tokens that disagree with any user-typed currency.
9. **Policy Verification & Auto-Approve (`policy/_verify.py`, `policy/caps.py`, `policy/auto_approve.py`, `policy/summary.py`, `core/approval_record.py`):**
   - Re-decodes every `SignRequest` tx/typed_data against tool output, caps (`CapLedger`), slippage (`50` default / `100` max bps), permit deadline, `protocol_not_used` stripping non-letters & checking only planner-constant spenders/routers ([`FL-118`](../../tests/FAILURE_LOG.md#FL-118)), approval `spender` contact check ([`FL-119`](../../tests/FAILURE_LOG.md#FL-119)), exchange-keyed cap credit ([`FL-120`](../../tests/FAILURE_LOG.md#FL-120)), `x ^ 1` dedup unwrap ([`FL-121`](../../tests/FAILURE_LOG.md#FL-121)), and rejecting >~60 sig-digit fractional power as `bad_operand` ([`FL-122`](../../tests/FAILURE_LOG.md#FL-122)).
   - `AutoApprover`: when `ask_before_every_signing` is `false`, only `send`, `swap`, `swap_and_send`, `revoke_allowance`, `reset_allowance`, `transferfrom`, `permit2_transferfrom` may skip our UI card, and **only** when `to`/`to_address`/`spender`/`from`/`amount`/`token` have origins strictly in `{"user", "address_book"}` and within cumulative session `auto_approve_limit`. Allowance-granting tools **always** show our approval card.
   - Confirmed approvals are logged atomically to `approvals_record.json` (`mode 0o600`, `core/approval_record.py`).
   - Native ETH whole-balance sends apply the F10 fee reserve (`2 * baseFee + tip` with 3 gwei floor).
10. **Wallet Signing & Receipt (`web/src/bridge.ts`, `ApprovalCard.tsx`, `policy/receipt.py`):** UI shows `ApprovalCard` with deterministic summary, `[UNTRUSTED]`/`[CALCULATED]` badges, `line_math` breakdown, and contact names next to full `0x` addresses. Wallet (`wagmi`/EIP-6963) signs; receipt watch survives Stop ([`FL-134`](../../tests/FAILURE_LOG.md#FL-134)); `"Try again"` is disabled after broadcast ([`FL-135`](../../tests/FAILURE_LOG.md#FL-135)); page returns tx `hash` + `block_number` + `receipt` (or `pending` after 60s wait); Python verifies mined receipt via `SyncedRpcClient` (UI shows `'Mined. Verifying the transaction…'` spinner).
11. **Chat Output, Egress & Run Record (`front/messages.py`, `app/egress.py`, `app/run_record.py`):** Deterministic plain-English chat messages (`show: true` leaves/nodes), `"What left this computer"` (`WhatLeftPanel.tsx`) showing egress sources + route (`"tor"` / `"own_ip"`), scrubbing user/contact addresses, and optional scrubbed `run_record_dir` JSON.

---

## 3. Tool Inventory (`src/access_layer/tools/` — 23 Tools + `<doc_0>`)

### Read / Compute / Ask Tools (12)
| Tool | Arguments | Purpose |
|---|---|---|
| `get_bal` | `(token)` | Native `eth_getBalance` or ERC-20 `balanceOf` (`core/tokens.py`). |
| `get_exchange_Rate` | `(base, quote, exchange?, amount?)` | Router `getAmountsOut` quote on selected or named DEX (`Uniswap V2` / `SushiSwap V2`, optional `amount` price impact). |
| `product_info` | `(question)` | One-arg alias of `doc_search(<doc_0>, 'text', question)`; toggled in Settings -> Tools. |
| `check_registry` | `(name)` | Exact case-insensitive address-book lookup (per active `chain_id`). |
| `allowance` | `(token, owner, spender)` | Read ERC-20 `allowance(owner, spender)`. |
| `get_permit2_allowance` | `(token, owner, spender)` | Read Permit2 `allowance(owner, token, spender)` (flags `(expired)` instead of zeroing). |
| `get_permit2_expiry_time` | `(token, owner, spender, display)` | Read Permit2 expiry; emits `<:days_until:SECONDS>` marker when `display='yes'`. |
| `list_approvals` | `(period='all', kind='all', count?)` | Inspect recorded confirmed approvals from `approvals_record.json`. |
| `math` | `(expression)` | Safe arithmetic/comparison; propagates input trust origins (`chain`, `paste`, `doc`, etc.). |
| `ask_user` | `(question)` | Bounded button question rendered on the page. |
| `websearch` | `(source, type, description?)` | Search (`duckduckgo` / `searxng` / `tavily`) or fetch URL via Tor/SSRF filter and validate one typed answer; asks before sending contact names. |
| `doc_search` | `(source, type, description)` | Extract and validate one typed answer from `<doc_1>`/`<doc_2>` (or `type='text'` only from `<doc_0>` live app-info manifest). |

### Signing Tools (11)
| Tool | Arguments | Output & Notes |
|---|---|---|
| `send` | `(to, amount, token)` | Unsigned native ETH or ERC-20 `transfer`. F10 reserves fee on whole-ETH send. |
| `swap` | `(from, to, amount, slippage?)` | Unsigned DEX swap on selected page exchange (`Uniswap V2` or `SushiSwap V2`); executor auto-inserts exact `.approve` (and `.reset` if `approve_zero_first=True`). |
| `swap_and_send` | `(from, to, amount, to_address, slippage?)` | Swap + transfer output to `to_address`. |
| `approve` | `(token, spender, amount)` | Unsigned ERC-20 `approve`. Never auto-approved. |
| `permit` | `(token, spender, amount)` | EIP-2612 typed-data `Permit`. Never auto-approved. |
| `approve_permit2` | `(token, amount)` | Unsigned ERC-20 `approve(PERMIT2, amount)`. Never auto-approved. |
| `sign_permit2_permit` | `(token, spender, amount)` | EIP-712 `PermitSingle` for Permit2. Never auto-approved. |
| `transferfrom` | `(token, from, to, amount)` | Unsigned ERC-20 `transferFrom`. |
| `set_permit2_allowance` | `(token, spender, amount)` | Unsigned on-chain `Permit2.approve`. Never auto-approved. |
| `permit2_transferfrom` | `(token, from, to, amount)` | Unsigned `Permit2.transferFrom` pulling from an owner who approved connected account. |
| `revoke_allowance` | `(token, spender)` | Unsigned ERC-20 `approve(spender, 0)` (plus internal `reset_allowance` helper). |

---

## 4. Supported Chains, Contracts & Custom Tokens (`core/tokens.py`, `tools/base.py`)

- **Mainnet (`1`) & Anvil (`31337`):** `ETH`, `WETH`, `USDC` (EIP-2612), `USDT` (`approve_zero_first=True`), `DAI`; spenders `uniswap` (`0x7a25...88D`), `sushiswap` (`0xd9e1...8B9F`), `aave` (`0x8787...4E2`), `permit2` (`0x0000...8BA3`), `uniswap_universal_router` (`0x3fC9...FAD`).
- **Sepolia (`11155111`, verified on-chain):** `ETH`, `WETH`, `USDC` (`supports_permit=True`, `permit_name="USDC"`), Aave faucet `USDT` (`0xaA8E...33D0`, `approve_zero_first=True`), `DAI`; spenders `uniswap`, `sushiswap`, `aave`, `permit2`, `uniswap_universal_router`.
- **Listed vs Known Built-ins:** `DEFAULT_LISTED_SYMBOLS = {"ETH", "USDC"}` (`WETH`, `USDT`, `DAI` stay known for swap routing/reset rules, hidden in Settings until added via `listed_tokens` or custom token lookup).
- **Custom ERC-20 Tokens:** Settings `AddTokenPanel.tsx` uses `token_lookup` -> `setup.add_token`, re-verified on-chain (`token_changed` check), max `50` per chain, requires explicit cap in Per-Token Caps before transfers (`no_cap_set`).

---

## 5. Frontend (`web/src/`) Component Map

- **Entry & State (`App.tsx`, `state.ts`, `bridge.ts`, `types.ts`):** Pure React text rendering (no `innerHTML`/`dangerouslySetInnerHTML`), strict CSP (`connect-src 'self' ws://127.0.0.1:* http://127.0.0.1:* http://localhost:*`), `window.__KIBO_RESET_ON_LOAD__` / zero `localStorage` persistence of prompts/keys, remembers composer pickers via `defaults` WebSocket message.
- **Session & Wallet:** `LoginGate.tsx` (6-digit backend PBKDF2 PIN auth with centered Kibo login hero, no skip button), `HeaderBar.tsx` (wallet connect, network switch Anvil/Sepolia, Lock + Disconnect buttons with tooltips), `WalletOverlay.tsx` (**Know Your Wallet** — reads live ETH + ERC-20 balances directly via connected EIP-1193 provider).
- **Composer & Run Flow:** `ComposerPanel.tsx` (<=2 attachments excluding `.md`, up to 15 MiB each, reader local/cloud toggle, preview toggle, pickers), `PasteConfirmDialog.tsx` (`<paste>` tracking), `PlanView.tsx` + `dagDescribe.ts` (interactive DAG graph + tooltips with contact `displayNames`), `RunTimeline.tsx` (chronological chat bubbles & warnings via `WarnCard.tsx`), `QuestionCard.tsx` (clarifications, plan approval `"Run this plan?"`, own-IP prompt, cloud consent), `ApprovalCard.tsx` (signing card with `[UNTRUSTED]`/`[CALCULATED]` badges, `line_math`, contact names next to full `0x`, disabled `"Try again"` after broadcast), `PreviewCards.tsx`, `ResultPanel.tsx` (redesigned result card + `'Mined. Verifying the transaction…'` spinner), `WhatLeftPanel.tsx` (egress audit + `"Save run record"`), `ActivityLog.tsx`, `NoInternetOverlay.tsx` (offline demo mode + clickable `Offline` badge).
- **Unified Settings (`SettingsCenter.tsx`):** Single unified **Save** across: AI Model Engine (`SetupPanel.tsx`, `LlamaCppPanel.tsx`), **Signing & Approvals** (`SigningPanel` — `ask_before_every_signing`, permit expiry, approval records), Per-Token Caps + `AddTokenPanel.tsx`, Address Book (`AddressBookPanel.tsx`, per-chain), Network (`NetworkPanel.tsx` / `NetworkToggle.tsx` — Tor vs own IP), Web Search (`WebSearchPanel.tsx` — DuckDuckGo default / SearXNG / Tavily key), Transaction Tracking (`TxTrackingPanel.tsx`), and Help.
