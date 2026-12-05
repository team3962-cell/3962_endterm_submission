# System Components & Information Boundaries

> How Kibo separates third-party infrastructure from our team-built access layer and bounds what every component can see and do.

**Kibo** is designed so that neither scripts nor any AI model ever holds private keys or gains unchecked signing authority. This document breaks down which libraries and engines we reuse, what our team built from scratch, and what each of the 23 tools is allowed to access (see [`failure_analysis.md`](failure_analysis.md) for reproduced failures, design comparisons, remaining weaknesses, and what each outside party can see).

> **A note on naming:** the cloud option paid with unlinkable Privacy Pass tickets appears in this repository under three names. **OA chat** is its current name in the app; **OpenRouter Tickets** and **zk-API / zkAPI** are earlier names that some sections, settings and result files still use. All three mean the same feature: tickets from the Open Anonymity station buy short-lived OpenRouter keys, and the model runs on OpenRouter.

![Kibo architecture: components, signing controls and information flows](../diagram/3962_architecture.png)

*Full diagram: [`diagram/3962_architecture.pdf`](../diagram/3962_architecture.pdf), with its editable source in [`diagram/source/`](../diagram/source/).*

---

## Open-Source & External Components

#### Wallet & Blockchain Infrastructure

Kibo integrates directly with existing EIP-6963 (Multi-Injected Provider Discovery) browser extension wallets so private keys never leave your wallet extension. On the frontend, `@wagmi/core` and `viem` handle provider discovery, Application Binary Interface (ABI) encoding dispatch, and live EIP-1193 balance reads. For local simulation and mainnet fork testing (a simulated test environment rather than live mainnet usage), we use Foundry `anvil`, while `@a16z/helios` serves as an optional WebAssembly or native Ethereum consensus light client that verifies remote Remote Procedure Call (RPC) state proofs against the Beacon Chain.

#### AI Inference & Unlinkable OpenRouter Access (OA chat)

For default local reasoning, Kibo connects to a self-hosted `llama.cpp` (`llama-server`) instance running open-weight models. When users opt into cloud routing, Kibo supports standard OpenAI-compatible cloud endpoints as well as **Open Anonymity Privacy Pass tickets (OA chat)** under the `org.openanonymity.ai` architecture—implementing the unlinkable inference concept referenced in the Problem Statement. Rather than a single service, this flow splits trust across two distinct parties:
- **Open Anonymity Ticket Station (`org.openanonymity.ai`):** Acts as the blind-signature issuer (implementing RFC 9578 Privacy Pass tokens). It handles ticket redemption and mints short-lived (~20-minute) ephemeral OpenRouter keys without ever seeing user prompts or wallet activity.
- **OpenRouter (`openrouter.ai`):** Acts purely as the model inference relay. It accepts the ephemeral key over an isolated Tor circuit to run the cloud model, seeing only the placeholder-masked prompt with no payment or account link back to the user.

#### Networking & Web Search

All non-loopback network requests route by default through a local Tor SOCKS5 proxy (`127.0.0.1:9050` via `PySocks`) using `socks5h://` so Domain Name System (DNS) resolution happens inside the Tor exit rather than on your machine. For web lookups, Kibo defaults to keyless DuckDuckGo HTML search and also supports a self-hosted SearXNG metasearch instance or the Tavily Search API.

#### Core Python & Frontend Libraries

The backend relies on `pydantic` for strict runtime data contracts, `pyyaml` for action-graph parsing, `websockets` for the local loopback bridge, and `pycryptodome` plus `keyring` for Keccak-256 hashing, AES-256-GCM vault encryption, and Operating System (OS) credential-store integration. Document and web screening use `pymupdf` for static PDF geometry inspection, `beautifulsoup4` for HTML filtering, `langdetect` and `wordfreq` for language and token screening, and `rapidocr` with `onnxruntime` (using bundled models) for local Optical Character Recognition (OCR). The browser client is built with `React 18`, `Vite 5`, and `TypeScript`.

### External Components — Information Access & Signing Authority

| External Component | Information Access | Signing Authority |
|---|---|---|
| **Local LLM (`llama-server`, default)** | Masked planner prompt + manifest; screened doc/web text when used as local reader. | **None** (emits symbolic YAML / single typed fields only). |
| **Cloud LLM (`cloud_llm`, optional)** | Masked prompt + manifest; screened doc/web text only if opted into Cloud reader. | **None**. |
| **Open Anonymity Ticket Station** | Tor exit IP, blind RSA Privacy Pass tokens, mint time (zero prompt text). | **None**. |
| **OpenRouter (`openrouter.ai`)** | Tor exit IP, ~20-minute ephemeral key, masked prompt text (no payment identity). | **None**. |
| **Tor Network (`127.0.0.1:9050`)** | Entry guard sees home IP; exit node sees destination TLS hostname (`socks5h://`). | **None**. |
| **Execution RPC & Helios** | Read-only chain queries (balances, allowances, quotes); Beacon queries if Helios enabled. | **None**. |
| **Search & Fetched Websites** | Masked search query (no `0x`/contacts); Tor-routed HTTP(S) `GET` requests. | **None**. |
| **EIP-6963 Browser Wallet** | Only final unsigned `{to, value, data, chain_id}` or EIP-712 payloads (plus wallet's own RPC traffic). | **Sole signing authority** (private keys never leave wallet). |

## Team-Built Access Layer

Our access layer is organized into 12 modular Python packages and a sandboxed React + TypeScript interface. The table gives an overview; the safeguards for each package are listed in detail below it.

| Package / Layer | Responsibilities | Key Safeguards & Information Access | Signing Authority | Uses AI Model? |
|---|---|---|---|---|
| **`core/`** | Defines immutable internal data records, Ethereum ABI encoders, per-chain token/spender registries, ENS hashing, and `file_overlay`. | Frozen records; waits for the RPC node to catch up (`SyncedRpcClient`) before reading balances or receipts. *Sees: typed action specs, chain registries, and RPC responses (never private keys).* | **None** | No (Deterministic) |
| **`visibility/`** | Extracts human-visible text from HTML web pages and PDF documents before any AI reader sees them. | Strips hidden CSS and bidirectional text tricks; ignores invisible PDF text; cross-checks PDFs against offline `RapidOCR`. *Sees: raw attached files and fetched HTML bytes (never wallet state or keys).* | **None** | No (Deterministic + Offline OCR) |
| **`screening/`** | Scans user inputs, clarification replies, and external files for secrets, Unicode spoofing, and invalid placeholders. | Detects seed phrases, private keys, and API keys before number conversion; normalizes Unicode; validates placeholders. *Sees: user text, clarification replies, and visible file/web text.* | **None** | No (Deterministic) |
| **`front/` (Tagger)** | Masks 9 entity classes before any model call, preserves `<paste>...</paste>` provenance tags, and builds the `<doc_0>` live manifest. | Rule-based entity masking; isolates user vs. paste origins. *Sees: screened prompt text and address book names/addresses.* | **None** | No (Deterministic) |
| **`front/` (Planner)** | Scores request complexity to route between local `llama-server` and optional cloud / OA chat, and generates a symbolic YAML action graph (or asks up to 5 clarifying questions). | Stateless re-planning across clarification rounds; plain YAML output, checked by a strict parser and schema checks, with one retry after an invalid plan. *Sees: only masked prompt, opaque placeholders, and tool schemas (never raw secrets, contacts, or document text).* | **None** | Yes (Planner LLM) |
| **`front/` (Isolated Reader)** | Extracts a single typed field (`address`, `amount`, `currency`, `yes_no`, `text`) from screened attachments or web pages. | Runs in a stateless call with zero access to wallet tools or planning. *Sees: screened file/page text and one extraction question (never wallet state or contacts).* | **None** | Yes (Stateless Extractor LLM — local or hosted) |
| **`webfetch/` & `net/`** | Handles all outbound HTTP(S) web fetches and search queries. | Tor (`127.0.0.1:9050`) with per-host circuit isolation by default; blocks local-network SSRF, cross-host redirects, and non-HTTP schemes. *Sees: masked search queries, target URLs, and HTTP responses.* | **None** | No (Deterministic) |
| **`dag/`** | Compiles the model's YAML output into a Directed Acyclic Graph (DAG), checks structural rules, simulates balances, and executes steps. | 9 compile-time checks; balance pre-check; automatic gas reserve on full-balance ETH sends. *Sees: DAG topology, placeholders/resolved values, and tool outputs (never private keys).* | **None** | No (Deterministic) |
| **`policy/`** | Tracks value provenance (`user`, `address_book`, `chain`, `doc`, `web`, `ens`, `paste`, `calculated`), runs `plan_request`, enforces caps, and verifies raw bytes. | Origin taint lattice; whole-plan intent check; byte-level ABI/EIP-712 calldata verification. *Sees: resolved tx parameters, caps, allowlists/blocklists, and spend history (never private keys).* | **None** | No (Deterministic) |
| **`tools/`** | Implements the 23 tools (11 read/ask/search tools, 1 `Decimal` math tool, and 11 unsigned transaction/typed-data builders). | Allowlisted tokens, routers, and spenders; unsigned payloads only. *Sees: resolved tool arguments and read-only RPC/local approval records.* | **None** (unsigned `SignRequest` only) | Mixed (20 deterministic; `websearch`, `doc_search`, `product_info` invoke Isolated Reader) |
| **`app/` & `runner/`** | Coordinates session lifecycle, clarification loop, `settings_vault` (AES-256-GCM), PIN lockout, OS keyring, OA chat tickets, and Helios light client. | Stateless re-planning; exponential PIN lockout; tamper and rollback detection. *Sees: decrypted vault, address book, policy, and secrets in RAM (never forwarded raw to models).* | **None** | No (Deterministic) |
| **`bridge/`** | Runs the local WebSocket server (`127.0.0.1:8765`) connecting Python to the React browser interface. | Origin-checked connections; PIN gate; wallet and chain re-check before signing. *Sees: unsigned EIP-1559/EIP-712 payloads and signed tx hash/receipt from browser (never private keys).* | **None** | No (Deterministic) |
| **`source/web/src/`** | Provides the React + TypeScript UI (`127.0.0.1:5173`), wallet connection, interactive DAG preview, `ApprovalCard`, Settings center, and audit panels. | No `innerHTML`; strict CSP; provenance badges; **"What left this computer"** egress log. *Sees: user prompts, approval previews, and scrubbed egress records (never private keys or raw secrets).* | **None** (dispatches to EIP-6963 wallet) | No (React + TypeScript) |

#### Safeguard details by package

**`core/`**

- Freezes validated records so data cannot be altered mid-run.
- Waits for the app's RPC node to catch up to the wallet's mined block (`SyncedRpcClient`) before checking balances or receipts.

**`visibility/`**

- Strips hidden CSS elements (`display:none`, `opacity:0`, off-screen shifts, `:root` CSS variables, matching text/background colors) and removes bidirectional text overrides (`<bdo>`, `unicode-bidi`).
- Ignores invisible PDF render modes (`Tr=3`) and tiny or covered text.
- Cross-checks PDF text layers against `RapidOCR` (Optical Character Recognition) renders, stopping on mismatches.

**`screening/`**

- Detects BIP-39 (Bitcoin Improvement Proposal 39) 12–24 word seed phrases, raw or split hex private keys, WIF (Wallet Import Format) keys, PEM (Privacy-Enhanced Mail) certificates/keys, extended private keys (`xprv`), and API keys _before_ any word-to-number conversion runs.
- Normalizes Unicode (`NFKC`) and blocks lookalike or invisible formatting characters.
- Ensures the planner only uses placeholders present in the request.

**`front/`**

- Uses deterministic rules for nine privacy entity/value placeholder types defined in `tagger.py`:
    1. crypto addresses (`<crypto_address_i>`)
    2. ENS `.eth` handles (`<ens_i>`)
    3. token/fiat amounts (`<amount_i>`)
    4. plain numbers (`<number_i>`)
    5. currency/token symbols (`<currency_i>`)
    6. URLs (`<url_i>`)
    7. email addresses (`<email_i>`)
    8. phone numbers (`<phone_i>`)
    9. contact names (`<name_i>`)
- Also uses attachment IDs (`<doc_i>`) and boundary wrappers (`<paste>`, `<user>`), while `app/messages.py` resolves DAG node-output references (`<output_k>`).
- Intentionally leaves 1–2 digit counts unmasked directly before one of 26 allowlisted count words, so the planner knows how many nodes to generate: `people`, `persons`, `person`, `recipients`, `recipient`, `payees`, `payee`, `payments`, `payment`, `transfers`, `transfer`, `sends`, `transactions`, `addresses`, `address`, `wallets`, `wallet`, `contacts`, `friends`, `names`, `rows`, `entries`, `lines`, `invoices`, `accounts`, `times`.
- Runs the untrusted file/web reader in a separate, stateless call with zero access to wallet tools or planning.

**`webfetch/` & `net/`**

- Routes all outbound traffic through Tor (`socks5h://`) by default with isolated circuits per host.
- Blocks private and local-network IP addresses (preventing Server-Side Request Forgery, or SSRF) both before connecting and across redirects.
- Blocks cross-host redirects and non-HTTP schemes (`file://`, `ftp://`, `data:`) and sends a uniform Firefox 140 ESR (Extended Support Release) User-Agent header.

**`dag/`**

- Enforces **9 compile-time checks** (`source/src/access_layer/dag/static_checks.py`):
    1. Sequential node IDs & topological order (`parent < child`, acyclic).
    2. Call grammar, tool registration, and `enabled_tools` enforcement.
    3. Placeholder existence, parent output availability, and `<doc_i>` restricted to `doc_search[0]`.
    4. Accepted argument types per position (text isolation, descriptions, spenders, `<doc_0>` isolation, `exchange` literals, `math`/`cond` operands).
    5. `cond` branch pairing (matching true/false branches).
    6. Branch merge safety check (`branch_merge`).
    7. Exfiltration & parent rules (no `wallet-read -> websearch` path, query/description output isolation, parentless `doc_search`).
    8. Bounded literals allowed only in `math`/`cond`.
    9. Graph size limit (`MAX_NODES = 40`).
- Runs a dry-run balance pre-check across all runs (with live DEX `getAmountsOut` quote reads and fixed-gas `21k`/`120k` preview estimation when preview mode is enabled).
- Enforces the user's address blocklist (`app/blocklist.py` + `_check_blocklist()` in `dag/executor.py`) right before `ApprovalCard` / signing on resolved addresses.
- Automatically reserves gas on full-balance ETH sends using the EIP-1559 formula `2 * baseFee + tip` (minimum `3 gwei` floor) without `eth_estimateGas`, and checks cancellation flags before every step.

**`policy/`**

- Labels every value with its origin (`user`, `address_book`, `chain`, `doc`, `web`, `ens`, `paste`, `calculated`) and flags `math` outputs so they never auto-approve.
- Runs **whole-plan intent cross-checking (`plan_request`)** before `"Run this plan?"` to verify the compiled graph matches the user's explicit request (blocking contact hijacks, unauthorized protocol substitutions, unintended swaps, duplicate-action cap bypasses, and document-token mismatches).
- Verifies exact encoded ABI calldata and EIP-712 typed-data fields byte-for-byte before signing.

**`tools/`**

- Validates every input against allowlisted token, router, and spender tables for the active network.
- Emits strictly unsigned transaction and typed-data payloads.

**`app/` & `runner/`**

- Re-plans from scratch after each clarification reply without storing prior tool calls.
- Enforces exponential PIN retry lockouts (`30 s` after 5 wrong attempts, doubling up to `1 hour`, and jumping immediately to the `1 hour` maximum lockout if the vault or PIN lockout file is tampered with) and uses OS-keystore generation counters to detect vault deletion or rollback.
- Handles Open Anonymity Privacy Pass blind-RSA tickets using Python's standard library only (no third-party blind-signature packages) to lease ephemeral OpenRouter keys.

**`bridge/`**

- Accepts connections only from `127.0.0.1:5173` (checking the HTTP `Origin` header) and puts no authentication tokens in URLs.
- Blocks all settings and prompts until the 6-digit PIN is verified.
- Re-checks the connected wallet address and chain ID immediately before triggering a signature.

**`source/web/src/`**

- Built with zero `innerHTML` / `dangerouslySetInnerHTML` and a strict Content Security Policy (CSP), exposing **Kibo Settings** only after PIN unlock.
- Displays an interactive plan preview (`"Run this plan?"`) and provenance badges (`[CALCULATED]`, `[UNTRUSTED]`, OCR badges) on approval cards.
- Provides a **Know Your Wallet** live state viewer and a **"What left this computer"** outbound traffic log.

---

### Request Pipeline

The data-flow diagram shows the same path with what each stage reads and writes: the masked and untrusted channels, where the plan is built, and the execution loop.

![Kibo data flow: preprocessing, masked and untrusted channels, DAG construction and the execution loop](../diagram/data_flow.png)

*Full diagram: [`diagram/data_flow.pdf`](../diagram/data_flow.pdf).*

---

## Signing Authority & Custody Boundary

- **Zero Key Custody (Hard Boundary):** Private keys, seed phrases, and cryptographic signing functions do not exist anywhere in Python or inside any AI model context. Every signing tool produces strictly an **unsigned** `SignRequest` payload (`{to, value, data, chain_id}` for standard transactions, or `{domain, types, primaryType, message}` for EIP-712 typed-data signatures).
- **The AI Model Is Outside the Trust Boundary:** Every model, local or cloud, planner or reader, is treated as a possible attacker (a prompt injection it read, a hostile or hacked provider, tampered weights, or plain mistakes). It can only propose a plan or fill one typed value; it never sees keys, the address book or a contact's address, and the planner never sees document or web text. Code checks everything it returns, chat answers and approval cards are written by code rather than by the model, and no tool lets it change settings, caps or the address book. [`THREAT_MODEL.md` §4.2](THREAT_MODEL.md) lists what each model output is checked by, and what a hostile model could still do.
- **Two-Gate Human Control:** Every action graph passes the 9 compile-time structural checks (see `dag/` above) and whole-plan intent cross-checking (`plan_request`) before displaying an interactive graph preview (`"Run this plan?"`). During execution, every token approval, untrusted document/web value, calculated `math` amount, pasted block, ENS-resolved address, or transfer above the session's `auto_approve_limit` (and every signing action when **"Ask before every signing action"** is enabled) displays a deterministic `ApprovalCard` before your browser wallet opens for the final signature.
- **Zero Team Infrastructure:** Our team operates no servers, relays, or user accounts. Even with all team infrastructure offline, users can inspect, modify, and run the entire stack locally using a self-hosted model server, local `anvil` (for local simulation) or any Ethereum RPC / Helios node, and their browser wallet.

---

## Network & Tor Behaviour

Every outbound request in Kibo goes through one transport layer (`net/transport.py`), so the same rules apply to the model, RPC, search and page fetches.

- **Tor by default, one circuit per host.** Requests to anything other than the local machine go through Tor at `127.0.0.1:9050` using `socks5h://`, so DNS names are resolved inside Tor rather than on your machine. Within a run, each destination host gets its own circuit (the SOCKS credentials are derived from a per-run secret and the host name), and every newly minted OA chat key gets a fresh circuit, so a single exit node cannot link your requests across hosts or runs. Direct connections ignore any system proxy variables. Kibo does not poll the internet in the background, and every outbound client sends the same Firefox 140 ESR User-Agent.
- **Fails closed.** If Tor is not answering, network steps stop with `tor_unavailable`. Kibo never falls back to your own IP on its own; a local model and a local Anvil chain keep working without the network.
- **Asking before using your IP.** Some services block Tor exits. When a site refuses a Tor request, Kibo retries once on a new circuit. If that also fails, only services you configured yourself (RPC nodes, cloud models and their model lists, the web search provider, the OA chat ticket station, and receipt watching) may ask, once per host per prompt, *"Use my IP for this prompt"* or *"No, skip"*. A yes lasts only for the rest of that prompt and is never stored. Endpoints marked `"tor": false` in settings, such as the Google Gemini API and the Pocket Sepolia RPC, which block Tor exits, skip the Tor attempt and go straight to that question. Arbitrary web pages fetched during a run never ask and never go direct while Tor mode is on; they fail with `tor_blocked`.
- **Redirects and schemes.** FTP, `file:` and `data:` handlers are removed, non-HTTP(S) schemes are refused, and redirects to another host or to the local machine are blocked (`tor_blocked`), each logged as a `redirect` row in "What left this computer".
- **Traffic outside our transport.** The Helios light client makes its own connections and asks once before contacting the execution and consensus RPCs directly. MetaMask talks to its own RPC (Infura by default) from the browser, so that traffic carries your real IP. Both appear in "What left this computer" so the panel is complete about what left the machine.

[`failure_analysis.md` §1.5](failure_analysis.md) summarizes Tor's latency cost and which services refuse it, and its last section lists what each outside party can see.

---

## Tool Access, Information Flow & Signing Authority (`23` Tools)

> **Argument Notation:** In the tables below, `!` marks a **required** argument (e.g., `token!`) and `?` marks an **optional** argument (e.g., `amount?`, `exchange?`).

### Read, Search, Ask & Compute Tools (`12`)

|Tool|Arguments|Access to Information|Authority & Constraints|
|---|---|---|---|
|`get_bal`|`(token!)`|Reads the connected wallet's native ETH balance or ERC-20 `balanceOf` on the active network.|Read-only; tags output with `chain` origin.|
|`get_exchange_Rate`|`(base!, quote!, amount?, exchange?)`|Queries `getAmountsOut` on the active or named decentralized exchange (`uniswap` or `sushiswap`, with an optional exact input `amount`).|Read-only; tags output with `chain` origin.|
|`check_registry`|`(name!)`|Performs an exact, case-insensitive lookup in the active network's local address book.|Read-only; marks resolved address as `address_book` origin.|
|`allowance`|`(token!, owner!, spender!)`|Queries on-chain ERC-20 `allowance(owner, spender)`.|Read-only; tags output with `chain` origin.|
|`get_permit2_allowance`|`(token!, owner!, spender!)`|Queries Permit2 `allowance(owner, token, spender)` on the active network.|Read-only; keeps amount with an `(expired)` label if its deadline has passed; tags output with `chain` origin.|
|`get_permit2_expiry_time`|`(token!, owner!, spender!, display!)`|Queries the expiration timestamp of a Permit2 grant (`<:days_until:SECONDS>` display marker when `display='yes'`).|Read-only; tags output with `chain` origin.|
|`list_approvals`|`(period!, kind!, count?)`|Reads local `approvals_record.json` (`0o600`, zero network calls) to list permissions granted through Kibo.|Read-only; marked untrusted (`output_trusted=False`) so it cannot feed into signing tools or `websearch`. **Does not include grants signed outside Kibo or reflect post-spend remaining balances.**|
|`ask_user`|`(question!)`|Pauses **inside a compiled DAG** (after any read predecessors) to ask the user a Yes/No confirmation question.|Read-only (`output_trusted=True`, `origins={"user"}`); returns `'yes'` or `'no'` to drive `cond` branches (distinct from the 5-round pre-DAG `ambiguous_prompt` clarification loop).|
|`websearch`|`(source!, type!, description?)`|Runs a Tor-routed, SSRF-guarded web search or fetches a web page through HTML visibility filters and an isolated reader.|Read-only; asks confirmation before sending contact names; blocked from receiving wallet-read ancestors so wallet balances cannot leak into search queries; tags output with `web` origin.|
|`doc_search`|`(source!, type!, description!)`|Extracts one typed field (`address`, `amount`, `currency`, `yes_no`, `text`) from an attached file (`<doc_1>` or `<doc_2>`) after visibility filtering, Base-14 font map verification, and selective `RapidOCR` verification.|Read-only; stops on OCR mismatches; tags output with `doc` origin (plus an OCR badge when read from images/scans).|
|`product_info`|`(question!)`|Queries the live app-status manifest (`<doc_0>`) covering `{{account}}`, `{{wallet_name}}`, `{{network}}`, `{{chain_id}}`, `{{rpc_in_use}}`, `{{rpc_verified}}`, `{{exchange}}`, `{{exchange_router}}`, `{{planner_mode}}`, `{{local_model}}`, `{{cloud_model}}`, `{{enabled_tools}}`, `{{caps}}`, `{{auto_approve}}`, `{{permit_expiry}}`, `{{tokens}}`, `{{token_addresses}}`, and `{{spender_addresses}}` (never contact books or secrets).|Read-only; uses a standardized `{{slot}}` template under cloud reading to prevent configuration fingerprinting; output is text-only and blocked from feeding into action inputs.|
|`math`|`(expression!)`|Evaluates safe Python `Decimal` arithmetic and comparisons (`+`, `-`, `*`, `/`, `^`, bounded exponents up to `1,000`, `<= 60` operand digits, result `<= 10^78`).|Compute-only; combines origin labels of all inputs and sets `meta["calculated"]=True` so outputs **always require manual `ApprovalCard` confirmation**.|

### Signing Tools (`11` — Unsigned Payloads Only)

|Tool|Arguments|Access to Information|Authority, Limits & Auto-Approve Rules|
|---|---|---|---|
|`send`|`(to!, amount!, token!)`|Reads validated recipient, token metadata, and current balance/baseFee when reserving gas.|Builds an unsigned native ETH or ERC-20 `transfer`; automatically subtracts a gas reserve (`2 * baseFee + tip`, minimum `3 gwei` floor) on full-balance ETH sends. Eligible for auto-approval **only** when all inputs come strictly from `user` or `address_book`, the amount is not `math`-calculated, and the total fits within the session `auto_approve_limit`.|
|`swap`|`(from!, to!, amount!, slippage?, exchange?)`|Reads validated token metadata, DEX router config, and current allowance.|Builds an unsigned DEX swap on the active or named DEX (`uniswap` or `sushiswap`) returning tokens to the connected wallet; automatically prepends an exact `.approve` (and a zero `.reset` first for non-zero USDT changes), checks `expected_router` calldata, and caps slippage at `<= 100` basis points (`1%`).|
|`swap_and_send`|`(from!, to!, amount!, to_address!, slippage?, exchange?)`|Reads validated token metadata, DEX router config, recipient address, and current allowance.|Builds an unsigned DEX swap forwarding proceeds to `to_address`; enforces swap intent, contact hijack protection, and router calldata checks.|
|`transferfrom`|`(token!, from!, to!, amount!)`|Reads validated token metadata and owner/recipient addresses.|Builds an unsigned ERC-20 `transferFrom` pulling tokens from an owner who has already approved the connected account.|
|`permit2_transferfrom`|`(token!, from!, to!, amount!)`|Reads validated token metadata, Permit2 contract address, and on-chain Permit2 allowance state.|Builds an unsigned `Permit2.transferFrom` pulling permitted tokens (`< 2^160 - 1`) to `to!` or `'me'`; verifies both ERC-20 Permit2 allowance and an active Permit2 grant before building the payload.|
|`revoke_allowance`|`(token!, spender!)`|Reads validated token metadata and spender address.|Builds an unsigned ERC-20 `approve(spender, 0)` to revoke a token allowance.|
|`approve`|`(token!, spender!, amount!)`|Reads validated token metadata, spender address, and current allowance.|**Never auto-approved.** Builds an unsigned ERC-20 `approve` (automatically prepending a zero `.reset` when changing a non-zero USDT allowance).|
|`permit`|`(token!, spender!, amount!)`|Reads validated token domain (`chainId`, token name), nonce, and spender address.|**Never auto-approved.** Builds an off-chain EIP-2612 typed-data `Permit` signature (USDC on Mainnet/Anvil/Sepolia; verifies matching `domain.chainId` and bounded deadline).|
|`approve_permit2`|`(token!, amount!)`|Reads validated token metadata and Permit2 contract address.|**Never auto-approved.** Builds an unsigned ERC-20 `approve(PERMIT2, amount)` granting Permit2 access to a token.|
|`sign_permit2_permit`|`(token!, spender!, amount!)`|Reads validated token metadata, Permit2 domain, nonce, and spender address.|**Never auto-approved.** Builds an off-chain EIP-712 `PermitSingle` typed-data signature (`<= max_permit_deadline_seconds`).|
|`set_permit2_allowance`|`(token!, spender!, amount!)`|Reads validated token metadata, Permit2 contract address, and configured expiry policy.|**Never auto-approved.** Builds an on-chain `Permit2.approve(token, spender, amount, expiration)` transaction (`< 2^160 - 1`, using `policy.permit_expiry_seconds`).|

---

Taken together, Kibo's architecture enforces defense in depth across every boundary between untrusted inputs, AI reasoning, network relays, and on-chain execution. By keeping private keys strictly inside your EIP-6963 browser wallet, masking sensitive entities before any model sees a prompt, isolating web and document extraction, and gating every plan behind 9 structural DAG invariants, intent cross-checks, byte-level ABI verification, and explicit human approval cards, Kibo ensures that no external model, compromised web source, or third-party RPC can ever move funds or alter allowances without your informed cryptographic signature.
