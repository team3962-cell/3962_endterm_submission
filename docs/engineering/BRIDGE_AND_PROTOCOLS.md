# Bridge & Data Protocols (`v=1`)

> **Verified baseline:** `main` @ `7464b67` (3 Dec 2026, incorporating Red-Team Round 2 Fixes [`FL-107`](../../tests/FAILURE_LOG.md#FL-107)–[`FL-136`](../../tests/FAILURE_LOG.md#FL-136), PIN-Encrypted Vault, Exponential-Backoff Rate Limiter, 23 Tools). Describes the live `source/src/access_layer/bridge/server.py`, `source/src/access_layer/app/session.py`, `source/src/access_layer/app/egress.py`, `source/src/access_layer/app/run_record.py`, and `source/web/src/bridge.ts`.

---

## 1. Transport, Auth & Wire Limits

- **Loopback only:** `BridgeServer` binds strictly to `127.0.0.1` (default port `8765`, `ws://127.0.0.1:8765/`). Any non-loopback host raises `ModuleError("bridge", "non_loopback_host")`.
- **Origin & single-client lock:** HTTP `Origin` must be in `DEFAULT_ORIGINS = ("http://127.0.0.1:5173", "http://localhost:5173")` (HTTP `403` otherwise); only one active WebSocket connection is allowed at a time.
- **No URL token; PIN-gated session:**
  - Terminal prints plain `http://127.0.0.1:5173` (stays open across reconnects).
  - With `pin_required=True` / `pin_configured=True`, unauthenticated connections may send **only** `hello` and `pin_auth`. Any other message receives `pin_required`.
  - **PIN & Secrets Storage:** `KIBO_PIN_HASH` and API/search/RPC keys are stored in the OS keystore (`keyring==25.6.0`, service `"access-layer"`) with automatic startup migration (`migrate_secrets_on_start`) from legacy `.pin.key`/`.env` files (and `0o600` file fallback only on headless systems without a usable keystore). Pin keystore read errors fail closed. Vault settings support generation counters and `--reset-settings-vault` / `--accept-older-settings-vault` flags (`R2-C-1`/`G-1`, [`FL-112`](../../tests/FAILURE_LOG.md#FL-112)). `.oa_tickets.json` and `.pending.json` are AES-256-GCM encrypted using `OA_TICKETS_FILE_KEY` in the OS keystore. Standing permissions are logged to `approvals_record.json` (`0o600`, gitignored, containing no raw signatures or private keys). Credentials are never sent to the page.
  - **Lockout & end-of-session:** 5 consecutive wrong 6-digit PINs trigger a 30s lockout (`pin_attempts.json` uses AES-256-GCM under a per-computer keystore key with monotonic floor, [`FL-117`](../../tests/FAILURE_LOG.md#FL-117)). Refreshing, disconnecting, or sending `{"v":1,"type":"lock"}` destroys the in-memory session token, cancels any active run, and returns to the locked `hello` state. Lock/disconnect in the `next_prompt()` -> `begin_run()` gap cancels active runs, and `lockedPromptId` keeps run status visible on Lock.
- **Frame limits:** WebSocket `max_size = MAX_PROMPT_MESSAGE_BYTES` (`31,457,344` B: `2 * ceil_b64(15 MiB) + 64 KiB`). All non-`prompt` incoming messages are capped at `MAX_MESSAGE_BYTES = 64 KiB` (`65,536` UTF-8 bytes).

---

## 2. Client -> Server Messages (`"v": 1`)

| Type | Key Fields | Validation & Behaviour |
|---|---|---|
| `hello` | `address?`, `chainId?`, `wallet?` | Reports real wallet chain (`getAccount(config).chainId` via `walletChainId()`). Omitted/null/`""` `address` clears connected wallet (`not_connected` cancels active run). Changing `address` or chain ID (`wallet_changed`) cancels queued/starting prompts and active runs. |
| `pin_auth` | `mode: "setup"\|"existing"`, `pin: "^[0-9]{6}$"` | Verifies or initializes OS keystore PIN hash; on success emits `pin_result(ok: true)` + full unlocked `hello`. |
| `lock` | — | Clears session verification, cancels active run, emits locked `hello`, preserving `lockedPromptId`. |
| `prompt` | `id`, `text` (`<=4000`), `attachments?` (`<=2`), `reader?` (`"local"\|"cloud"`), `preview?`, `ask_before_every?`, `rpc?`, `rpc_verify?`, `model?`, `cloud_model?`, `exchange?`, `search?` | Accepted only when unlocked, wallet connected, and idle (`not_connected` / `busy` otherwise). Attachments accept strictly `kind="doc"`, `mime` in `{"text/plain","text/csv","application/pdf","image/png","image/jpeg"}`, optional `name` (ignored), decoded `<= 15 MiB`; `.md`/`.markdown` refused (`unsupported_attachment_type`). Attachments can open in a new tab on the UI. `<paste>...</paste>` blocks `<=10`, non-nesting. Pre-DAG clarification/Tor/cloud confirmation prompts run without timeout. Outgoing `request` messages carry `account` checked immediately before wallet signing. |
| `answer` | `id`, `value`, `text?` (`1..500` chars) | Matches active question only. Button questions reject extra `"text"`; free-text clarification accepts `{"value":"__text__","text":...}` or `{"value":"Cancel request"}`. |
| `stop` | `id` | Matches either `prompt_id` (queued/starting) or `run_id`. Cancels active question/request (`cancel` sent to page) and aborts run. |
| `wallet_pending` | `id` | Sent right before calling `sendTransaction` / `signTypedData` so timeouts distinguish `approval_timeout` vs `wallet_no_answer`. |
| `result` | `id`, `status` (`success\|reverted\|rejected\|pending\|error`), `hash?`, `block_number?` (int >=0), `block_hash?`, `receipt?`, `signature?`, `error?` | Final statuses cached in LRU (`MAX_STORED_RUNS = 20`) keyed by `(run_id, node_id, SignRequest)`. `block_number` sets `SyncedRpcClient` minimum block barrier. |
| `setup` | Strict `_SETUP_KEYS` (30 keys) | PIN-gated. Saves planner, cloud/local models, API keys (to OS keystore), OA chat ticket redemption, `network_mode`, `own_ip_fallback`, `receipt_source`, `ask_before_every_signing`, `permit_expiry_seconds`, `policy_caps`, `auto_approve_limit`, `address_book` (per `address_book_chain_id`), `add_token`/`remove_token`, `search`/`search_api_key`. Replies with `setup_result` + refreshed `hello`. |
| `defaults` | Subset of `rpc`, `model`, `cloud_model`, `exchange`, `search`, `rpc_verify`, `preview`, `reader` | PIN-gated. Persists composer dropdown/toggle choices (`*_default` + `page_defaults`) to settings JSON; replies with `defaults_result`. |
| `list_models` | `request_id`, `target`, `api_key?`, `option_id?` | PIN-gated. Fetches live models from provider / llama-server / OA chat price list (respecting Tor/`tor:false` rules). Replies `model_list`. |
| `token_lookup` | `request_id`, `chain_id`, `address` | PIN-gated. Reads `eth_getCode`, `symbol()`, `name()`, `decimals()` via configured RPC. Replies `token_info`. |
| `pong` | — | Optional keepalive response to `ping`. |

---

## 3. Server -> Client Messages (`"v": 1`)

- **`hello`:**
  - When locked: `{"v":1,"type":"hello","locked":true,"pin_configured":true|false}` (withholds all settings, models, RPCs, address book, caps).
  - When unlocked: adds `cloud_reader_available`, `cloud_setup` (`models` incl. OA chat `tickets: {active, spent_recent, spent_total, window_seconds, key_expires_at?, key_cost?}`, `tokens` per chain, `page_defaults`, `address_books`, `policy_caps`, `auto_approve_limit`, `network`, `helios_available`, etc.).
- **`status` (`phase`: `tagging | planning | checking | running | done | error`):**
  - `tagging`: `{"manifest": [...]}` + optional `"warnings"` + `"display_names": {"0x...": "Name"}`.
  - `planning`: `{"nodes": [...], "model": "local"|"cloud", "complexity": int, "clarification_round"?: 1..5}`.
  - `checking`: `{}` or `{"warnings": [...]}`.
  - `running`: `{"id", "status", "output"|"error", "source"?: "document"|"web"}` or `{"warnings": [...]}`.
  - `done`: `{"run_id", "rows": [...], "egress": {"records": [...], "local_model_calls": int}, "display_names": {...}}`.
  - `error`: `{"module", "code", "message", "hash"?, "egress"?}`.
- **`question`:** `{"v":1,"type":"question","id":"run-1:q1","text":"...","options":[...],"input"?:"text"}` — used for `ask_user`, clarification, `"Run this plan?"`, cloud escalation approval, `"Use my IP for this prompt"`, **OA chat fallback confirmation ([`FL-132`](../../tests/FAILURE_LOG.md#FL-132) `R2-D-1`)**, and Helios non-Tor confirmation. Runs without timeout.
- **`request`:** `{"v":1,"type":"request","id":"run-1:n6","kind":"transaction"|"typed_data","chain_id":int,"summary":str,"display":{...},"tx"| "typed_data":{...}}`. Carries `account` checked immediately before wallet signing.
  - `display.summary`: `title`, `lines`, `line_math`, `sources`, `authorises`, `auto_approved` (strict `bool`; `true` skips Approve/Deny click while still showing card), `display_names`.
- **`cancel`:** `{"v":1,"type":"cancel","id":"run-1:n6"}` — sent on timeout or `stop`; browser increments `activeSeq` and ignores late wallet settlements.

---

## 4. Egress Records & Per-Run Record Schema

- **Egress record (`app/egress.py`, max `50` records/run, `sent` truncated at `20,000` chars):**
  - Kinds: `cloud_model`, `oa_station`, `search`, `web_page`, `rpc`, `consensus_rpc`, `dns`, `wallet_broadcast`, `wallet_rpc`, `redirect`.
  - `EgressRecorder` replaces bulky planner prompts with a 1-line summary/length note.
  - Adds `kind="redirect"` dropping secret headers on cross-host redirects ([`FL-127`](../../tests/FAILURE_LOG.md#FL-127)), bounded error-body reads ([`FL-128`](../../tests/FAILURE_LOG.md#FL-128)), own-IP prompt restricted to configured host ([`FL-129`](../../tests/FAILURE_LOG.md#FL-129)), `ipaddress` SSRF block for loopback/link-local/unspecified ([`FL-130`](../../tests/FAILURE_LOG.md#FL-130)), whole-URL `websearch` check ([`FL-131`](../../tests/FAILURE_LOG.md#FL-131)), drops `dns` rows on blocked/failed requests, and exempts known tx hashes & URL paths from key redaction.
  - Each record includes `kind`, `host`, `purpose`, `sent`, `route` (`"tor"` / `"own_ip"` / `"wallet"` / `"direct"`), and optional `unencrypted: true`.
  - With Tor active, `dns` rows for Tor-routed hosts are suppressed.
- **Run record (`app/run_record.py`):**
  - Written when `run_record_dir` is set or downloaded via `"Save run record"` (`WhatLeftPanel.tsx`).
  - Schema: `"run_record/1"`, recording `id`, `mode`, `outcome`, `request`, `plan`, `nodes`, `questions`, `signing_cards`, `signed`, `egress`, `warnings`, `errors`, `logs`. Structural metadata fields are protected from placeholder scrub collision. Scrubs addresses and writes atomically `0o600`.
- **AutoApprover session totals:**
  - `AutoApprover._session_totals` is keyed per `(account.lower(), chain_id)` to isolate spending limits across different wallets and networks.
