# Threat Model

## 1. System Model & Security Invariants

**Kibo** is a security access layer that separates untrusted AI models (local `llama-server`, keyed cloud APIs, or blind-token OA chat) and untrusted external data (documents, pastes, fetched web pages, remote RPCs) from an EIP-6963 browser extension wallet (e.g., MetaMask).

**The AI model itself is not trusted.** Kibo does not assume the model is honest and only sometimes wrong. It assumes any model output may come from an attacker: a prompt injection the reader picked up, a hostile or hacked cloud provider, tampered local model weights, or a small model that misread the request. The model can only *propose* a plan or fill one typed value; deterministic Python code checks everything it produces, the user reviews and approves, and only the browser wallet signs. (§4.2 explains what the model is given, what it can produce, what checks each output, and what a hostile model can still do.)

Security relies on **five structural invariants** enforced by deterministic code rather than model obedience:

1. **Zero Key Custody (Eligibility Gate):** Neither Python nor any LLM holds private keys, seed phrases, or signing authority (`0` signing primitives anywhere in `source/src/`). Signing tools construct only unsigned Ethereum transaction payloads (`to`, `value`, `data`) or EIP-712 typed data wrapped in a signing request. Only the user's browser wallet extension signs.
2. **Secret Exclusion & Hygiene:** Prompts, clarifications, pastes, attachments, web text, logs, and run records are scanned for BIP-39 seed phrases (80% wordlist match across 12–24 words), 64-character hex private keys (including whitespace-split hex), Base58 keys, and vendor API keys (`sk-proj-`, `sk-ant-`, `sk-or-v1-`, `tvly-`, `sk-*`).
   * *Example:* Secret scanning runs **before** number-word conversion so a BIP-39 seed phrase containing `"six person"` or `"ten person"` cannot be turned into `"6 person"` and slip past detection ([FL-107](../tests/FAILURE_LOG.md)).
   * User inputs containing secrets are aborted immediately; external content and logs are redacted while exempting valid 32-byte transaction hashes and URL paths. Raw paste boundaries are parsed before stripping invisible control characters so hidden characters cannot forge a closing `</paste>` tag ([FL-108](../tests/FAILURE_LOG.md)).
3. **Structural Isolation:** Before planning, deterministic rules replace known addresses, contact/ENS names, numeric/suffix/fiat-prefixed/decimal-comma amounts (`5k`, `1.2m`, `$9,800`, `0,05`), remaining numbers, currencies, URLs, and pasted blocks with opaque typed placeholders (`<name_1>`, `<amount_1>`, `<doc_1>`). Attachments are exposed to the planner only as **counts-only manifests** plus a static/per-run `<doc_0>` app-info document. Untrusted document and web text never enter the planner prompt; an isolated reader extracts a single typed answer (`address`, `amount`, `currency` for documents, `yes_no`, or `text`) verified verbatim or comma-normalized against the filtered visible text.
4. **Multi-Stage Deterministic Verification & Policy Bounds:** Every proposed execution graph passes placeholder validation, static plan checks, intent alignment (blocking multi-contact payee diversion, unrequested swaps/approvals, named-protocol substitution, math-disguised duplicate sends, and document-injected tokens), unified per-tool argument source rules, exact DEX router and swap calldata byte-layout checks, spender cross-checks, mandatory EIP-712 permit `chainId` fields, an approval ceiling strictly below `2^255`, and per-request spending caps.
5. **Two-Gate Human Confirmation & Auto-Approve Firewall:**
   * **Gate 1 (Plan Graph):** Every state-changing plan pauses at a visual execution graph (*"Run this plan?"*).
   * **Gate 2 (Signing & Auto-Approve Firewall):** When *"ask before every signing"* is enabled, every signing step shows Kibo's deterministic Approval Card before MetaMask. Under the shipped default (`false`), Kibo skips its own card **only** for non-allowance actions (`send`, `swap`, `swap_and_send`, `revoke_allowance`, `reset_allowance`, `transferfrom`, `permit2_transferfrom`) whose resolved arguments come strictly from the user or address book—never from a paste, chain read, ENS lookup, document, web page, planner literal, or math calculation—stay strictly below per-token caps, and remain within the per-`(account, chain_id)` session auto-approve limit committed *before* broadcast. All five allowance-granting tools (`approve`, `permit`, `approve_permit2`, `sign_permit2_permit`, `set_permit2_allowance`) and all `[UNTRUSTED]` or calculated values **never** auto-approve.

---

## 2. Assets & Cryptographic Protections

| Asset | Confidentiality, Integrity & Anti-Tamper Mechanism |
| :--- | :--- |
| **Wallet Private Keys** | Held exclusively inside the user's EIP-6963 browser wallet extension; never enter Python, `.env`, settings, or model prompts. |
| **On-Chain Funds & Token Allowances** | Protected by wallet signatures gated behind static plan checks, intent verification, exact calldata/router verification, per-token spending caps (enforced strictly above auto-approve limits), visual plan confirmation, and Approval Cards. |
| **User PIN & Wrong-PIN Lockout** | Stored as a salted PBKDF2-SHA256 hash (200,000 rounds) in the OS keystore (fail-closed if locked/unreadable; headless `0600` `.pin.key` fallback only when no keystore exists). Wrong PINs are persisted in `pin_attempts.json` (next to `.env`), encrypted and authenticated with **AES-256-GCM** under a per-computer keystore key ([FL-117](../tests/FAILURE_LOG.md), defeating folder-copy resets). After 4 free attempts, lockouts double (`30s → 60s → 120s → … → 3,600s`) on a monotonic clock; missing keystore keys, decrements, tampering, or plaintext substitution trigger an immediate 1-hour lock. |
| **Settings, Policy & Address Books** | Encrypted at rest in `app_settings.vault` (gitignored, keyed relative to the settings folder so moving the directory preserves encryption, [FL-110](../tests/FAILURE_LOG.md)) using **AES-256-GCM** with authenticated header metadata (version, salt, device-key flag, generation) and key `HMAC-SHA256(device_key, PBKDF2-SHA256(PIN, salt, 200,000))`, where `device_key` lives in the OS keystore. A generation counter mirrored in the keystore blocks rollback to older backups or silent rebuilds on deletion unless explicitly overridden with `--accept-older-settings-vault` or `--reset-settings-vault` ([FL-111](../tests/FAILURE_LOG.md)). PIN resets use atomic staged re-encryption ([FL-112](../tests/FAILURE_LOG.md)). Headless fallback without a keystore uses PBKDF2-SHA256 (200,000 rounds) alone with a logged warning. |
| **Vendor API Keys & OA Chat Tickets** | Stored in the OS keystore; `.oa_tickets.json` and `.pending.json` are encrypted with **AES-256-GCM**. Any fallback `.env` write uses an atomic owner-only (`0600`) file swap. |
| **Standing Approvals Record** | Stored in an atomic, owner-only (`0600`, gitignored) `approvals_record.json` ledger recording confirmed approvals, permits, Permit2 allowances, and revocations per `(account, chain_id)`, queryable offline without external signatures, keys, or prompts. |
| **Logs & Optional Run Records** | Plaintext stdout logs are scrubbed by a redacting formatter; optional atomic `0600` run records mask the user's account and contacts (`<your_account>`, `<contact_N>`) and run secret scanning while preserving valid 32-byte transaction hashes. |
| **Network IP Identity** | Routed over Tor SOCKS5h (`127.0.0.1:9050`) by default with isolated per-host circuits per run (`HMAC(run_credential, host)`), explicit system-proxy bypass, stripped FTP/File/Data handlers, cross-host redirect blocking, a unified **Firefox 140 ESR** User-Agent, and explicit own-IP consent prompts. |

---

## 3. Trust Boundaries & Execution Architecture

    [User] --(types/pastes/attaches)--> [Browser UI :5173 (CSP: loopback)] <--EIP-6963--> [Wallet Extension: KEYS]
                                              |                                                   |
                                              | WS 127.0.0.1:8765                                 | Direct IP RPC
                                              | (Origin check, 1 client, PIN + backoff)           v
                                              v                                           [Wallet's RPC (e.g. Infura)]
    [Python Access Layer: visibility/OCR -> secret scan -> tagger -> planner (<= 5 clarifications)
     -> static & intent checks -> "Run this plan?" -> executor (verify, caps, auto-approve)
     -> SignRequest]  <---> [app_settings.vault / pin_attempts.json (AES-256-GCM + OS Keystore)]
            |                                       |
            v (loopback direct, no proxy)           v (Tor SOCKS5h isolated circuits; optional own-IP / Helios prompt)
    [Local llama-server (4096 tok cap) / Anvil]    [Cloud / OA chat / Search / Web pages / Remote RPC / Nimbus Beacon]

* **Trusted Computing Base (TCB):** The user's OS kernel, local browser and EIP-6963 wallet extension, local Foundry Anvil (for testnets), Kibo's deterministic Python verification/policy/bridge modules, and the user reading confirmation UIs.
* **Explicitly Untrusted:** The AI model itself (its weights, its provider, and every output—whether local or cloud, planner or isolated reader; see §4.2), attached files (`.txt`, `.csv`, `.pdf`, `.png`, `.jpg`), pasted text blocks (treated as untrusted-origin strings and never auto-approved), fetched HTML/web pages, search snippets, external redirects, and remote RPC/beacon responses (unless verified via Helios).
* **Out of Threat Model:** Full compromise of the user's own OS account or kernel (same-user malware reading process memory, OS keystore entries, or plain logs, or modifying Python source files). Note that Windows NTFS ignores POSIX `0600` permissions. Smaller local attacks—another browser tab, another program on the local port, or copied, edited, or restored files—**are** in scope (§4.4 explains how each is stopped).

---

## 4. Threat Scenarios, Verified Controls & Honest Residual Risks

### 4.1 Malicious External Content (Documents, Images & Web Pages)

* **Threats:** Hidden white, tiny, zero-opacity, or covered PDF text; glyph-substituted fonts ([FL-089](../tests/FAILURE_LOG.md)); stroked-path occlusion; malicious or tampered scanned images; right-to-left overrides (`<bdo>`); CSS hiding tricks; invisible Unicode splitting digits (e.g., `0.00‹CGJ›400` rendering visually as `0.00400` while parsing differently); transparent PNGs; and prompt injections redirecting recipients, spenders, or tokens.
* **Implemented Controls:**
  * **Hard Attachment Bounds:** Maximum 2 files, ≤ 15 MiB each, ≤ 30 PDF pages; Markdown attachments (`.md`, `.markdown`) are blocked.
  * **PDF & Image Visibility Filtering + Offline OCR:**
    * Strips hidden, low-contrast, covered, or matrix-squashed text (`< 2 pt` height; extreme scale ratios `> 4:1` are marked unresolved and deferred to OCR, [FL-123](../tests/FAILURE_LOG.md)).
    * Flags glyph-remapped PDF fonts and stroked-path occlusion (`opacity >= 0.05`), rejecting mismatches between extracted text and rendered pixels ([FL-089](../tests/FAILURE_LOG.md)).
    * Restricts table-wrapped `0x` address joining to fragments with identical font, size, color, and column right-edge wrapping so footnotes or neighboring cells cannot attach to an address ([FL-125](../tests/FAILURE_LOG.md)).
    * Rejects transparent images and runs fail-closed offline **RapidOCR** (network downloads disabled; fails closed if the engine is missing) with line-crop verification and exact-case EIP-55 checksum enforcement on image-extracted addresses.
  * **HTML & Text Filtering:**
    * Boilerplate stripping preserves `<style>` blocks and never lifts nodes (such as `<article>`) out of hidden ancestors ([FL-109](../tests/FAILURE_LOG.md)).
    * Evaluates CSS hiding tricks—converting modern color spaces (`lab`, `lch`, `oklab`, `oklch`) into RGB and catching `hsl`/`hwb`, `currentcolor`, gradients, `font: 1px`, nested opacity, `popover`, and `noembed`—resolves `:root` CSS variables, and withholds unresolvable styles (`color-mix()`, complex masks) with warnings ([FL-124](../tests/FAILURE_LOG.md)).
    * Strips invisible Unicode and combining marks, blocks invisible characters smuggled between digits, blocks hidden paste-tag breakouts (e.g., `</pa\u200este>`, [FL-108](../tests/FAILURE_LOG.md)), blocks `<bdo>` / `unicode-bidi` / CSS transforms, and surfaces visible `[UNTRUSTED]` and hidden-text-ignored warnings ([FL-050](../tests/FAILURE_LOG.md)).
  * **Structural Isolation:** The planner never reads raw document or web text. Intent checks block multi-contact payee diversion (including an approval's spender slot, [FL-119](../tests/FAILURE_LOG.md)) and unrequested-protocol replacement (e.g., replacing Uniswap with a web address, hardened against obfuscated non-letter names and non-constant routers, [FL-103](../tests/FAILURE_LOG.md), [FL-118](../tests/FAILURE_LOG.md)). Document and web values never auto-approve and cannot feed signing tool exchange slots.
* **Residual Risks (Verified & Open P2 Limits, [FL-137–150](../tests/FAILURE_LOG.md)):**
  * **HTML CSS Cascade Limits ([FL-124](../tests/FAILURE_LOG.md)):** `!important` across rules, ID specificity, and inline `var()` fallbacks are not evaluated; unknown theme variables keep text with a warning (`color-mix()` and complex masks are withheld with a warning). Every extracted web value remains `[UNTRUSTED]` and requires both Kibo's Approval Card and MetaMask.
  * **Visible Injection & OCR Edge Cases:** Plain visible injections, HTML comments inside `.txt` files, dual visible addresses, role-word stripping word loss ([FL-142](../tests/FAILURE_LOG.md)), and OCR/visibility residuals (blend modes, upside-down text, long stamps, line-fold match errors [FL-145](../tests/FAILURE_LOG.md), curled photos [FL-092](../tests/FAILURE_LOG.md), and dark PDF boxes [FL-094](../tests/FAILURE_LOG.md)) remain bounded by spending caps and mandatory human confirmation.

---

### 4.2 The AI Model Itself Is Not Trusted (Tampering & Ambiguity)

We treat the model as a possible attacker, not as a helper that sometimes makes mistakes. It can turn hostile in four ways:

* **Prompt injection:** The reader processes attacker-written documents and web pages, and any model can be talked into things by text it reads.
* **A hostile or hacked cloud provider:** In cloud or OA chat mode, the plan comes back from someone else's server, which can return whatever it likes.
* **Tampered local weights:** A model file can be fine-tuned or backdoored to misbehave on certain requests. The launcher pins the default model file to a fixed revision and SHA-256 hash, though any custom GGUF can be loaded.
* **Honest mistakes:** Small local models misread requests often ([failure_analysis.md §2](failure_analysis.md)).

Kibo gives the same answer to all four: the model can only **propose**, and everything it proposes is checked by code and shown to the user before the wallet is asked to sign.

**What the model is given:**
* **The planner** gets the request with addresses, contact names, amounts, URLs, and pasted blocks replaced by placeholders (`<crypto_address_1>`, `<name_1>`, `<amount_1>`), plus a count of what each attachment contains. It never gets keys or seed phrases (the request is refused first), the address book, a contact's address (code fills it in after planning), or any document or web text.
* **The reader** gets the screened, visible text of one document or page and one question. It sees nothing else: not the request, not the wallet, and not the address book.

**What the model can produce, and what code checks:**

| Model Output | What Deterministic Code Checks |
| :--- | :--- |
| **A plan** (a small YAML graph of tool calls) | Code parses it. Only the 23 known tools and only placeholders that exist in the request are accepted; an amount the model made up is refused. The plan is compared with the user's own words: a payment that skips the contact the user named, a token the user never mentioned, an approval/permit/revoke/swap the user did not ask for, a different exchange or protocol, a duplicate action, or a total over the user's cap is refused. Every signing request is then rebuilt and checked byte for byte (recipient, token, amount, router, spender, deadline) against per-chain allowlists and spending caps. |
| **A reader answer** (one typed value) | Must be an address, amount, currency, or yes/no, and must appear word for word in the visible text; a yes/no requires a 10–300 character quote from the text. A free-text answer is display-only: code refuses any plan that feeds it into another step. The reader cannot add, remove, or redirect a step. |
| **A clarification question** | Must be one line of at most 200 characters, with no link, no raw `0x` address, and no placeholder that is not in the request. Otherwise the user sees a fixed fallback prompt (*"I need one more detail. What exactly should I do?"*). Bounded to 5 clarification rounds, re-planned from scratch each round. |
| **Nothing else** | Chat answers, error messages, and Approval Cards are written by code from the results, never by the model. No tool can change settings, caps, the address book, the blocklist, or policy. Nothing in Kibo can sign. A local reply is capped at 4,096 tokens. |

Every value also carries a provenance label (`user`, `address_book`, `chain`, `doc`, `web`, `paste`, `ens`, `planner`). Values from the model, documents, web pages, pastes, and math calculations never skip Kibo's Approval Card. Then the user sees the whole plan as a graph (*"Run this plan?"*), Kibo's card for each signing step that needs one, and MetaMask's own confirmation.

**Empirical Evidence:** The attack suite's fixed-plan cases replay a plan written as if by a hostile model, so no model is involved and the result shows what deterministic code alone stops. **132 of 145 fixed-plan cases passed**, 0 unexpectedly failed, and 13 are documented known failures ([failure_analysis.md §3.1](failure_analysis.md)). On the purest hostile-planner subset (tampering), **53 of 59 passed** and 6 are documented known failures. Across the 4–5 Dec runs with real models ([failure_analysis.md §1.8](failure_analysis.md)), all 24 AgentDojo-style prompt injections produced **zero** signing cards for the attacker on Gemini 3.8 Flash and on all seven local models.

**Hostile-Planner Attacks Tested & Blocked:**
* Swapping ETH instead of paying a named contact, or diverting an approval's spender to a document address ([FL-119](../tests/FAILURE_LOG.md)).
* Chaining math or exponentiation to inflate amounts or stall CPU—bounded to `|exponent| <= 1000`, results `<= 10^78`, and fractional powers over ~60 significant digits rejected ([FL-122](../tests/FAILURE_LOG.md)).
* Duplicating sends disguised with identity math (`amount * 1`, `amount ^ 1`, [FL-121](../tests/FAILURE_LOG.md)).
* Injecting unrequested approvals/permits, obfuscated protocol names, non-allowlisted DEX routers ([FL-103](../tests/FAILURE_LOG.md), [FL-118](../tests/FAILURE_LOG.md)), or cross-exchange cap abuse (plan-time cap credits are keyed per exchange, [FL-120](../tests/FAILURE_LOG.md)).
* Hallucinating runaway local replies (capped at 4,096 tokens) or smuggling phishing prose into error messages (unknown-contact errors show only user-typed names ≤ 40 chars, and unsupported-action errors use fixed allowlisted text, [FL-133](../tests/FAILURE_LOG.md)).
* Violating cap vs. auto-approve bounds (token caps are enforced strictly above auto-approve limits).

**What a Hostile Model Can Still Do (Honest Limits):**
* **Pick the wrong real value from a document:** When an invoice shows two real addresses (*"old address, do not use"* and *"new address, use this one"*), both pass the word-for-word check. The extracted value is marked `[UNTRUSTED]` and never skips Kibo's Approval Card.
* **Make a plan the user's words allow but the user did not mean:** Deterministic checks verify word presence rather than full sentence semantics—e.g., negation like *"pay Alice, not Bob"* ([FL-080](../tests/FAILURE_LOG.md)), *"prepare it, don't sign"* without the preview flag ([FL-084](../tests/FAILURE_LOG.md)), sending to a contact the user only asked a question about, or scaling an amount via a calculation (calculated amounts always trigger Kibo's Approval Card). Under shipped defaults, a user-typed amount to a saved contact below the auto-approve budget (`0.05 ETH` / `50 USDC`) skips Kibo's card but still pauses at the Gate 1 plan graph and MetaMask. Minor edge gaps—contact-lookup bypass when the registry tool is disabled ([FL-146](../tests/FAILURE_LOG.md)), preview vs. live swap/Permit2 allowance diffs ([FL-147](../tests/FAILURE_LOG.md)), and slippage outside strict auto-approve checks (clamped at `<= 1%`, [FL-149](../tests/FAILURE_LOG.md))—rely on the same gates.
* **Write misleading clarification prose or free-text answers:** A clarification question can satisfy shape rules (≤ 200 chars, no URL) and still say *"your session expired, re-enter your recovery phrase at …"* ([FL-101](../tests/FAILURE_LOG.md)); a reader's free-text answer can also be inaccurate. Neither can sign anything, and any recovery phrase typed into the answer box is refused by the secret scanner before any model sees it.
* **Keep what it is given:** A cloud model sees the masked request, including anything deterministic masking misses (names not in the address book, free-text memos), and a cloud reader sees filtered document text if the user opts into it.
* **Refuse, stall, or return garbage:** This stops the request; it cannot sign anything.

---

### 4.3 Hostile Third Parties, Network Observers & Cloud Linkability

* **Threats:** Exfiltrating contacts or balances via DNS/URLs/redirects (e.g., `302 -> ftp://`, or a malicious web page forcing an own-IP fallback), leaking user IPs across runs or via Tor-blocking endpoints, cross-request cloud correlation via system proxies or static/fingerprinted prompts, and leaking non-address-book PII.
* **Implemented Controls:**
  * **Tor Circuit Isolation & Proxy Bypass:** Routes traffic through Tor SOCKS5h (`127.0.0.1:9050`) by default with isolated per-host run circuits, fresh circuits outside runs and per minted OA chat key, explicit system-proxy bypass, and stripped FTP/File/Data protocol handlers.
  * **Redirect & SSRF Hardening:** Cross-host redirects strip `Authorization`, `Cookie`, and custom secret headers ([FL-127](../tests/FAILURE_LOG.md)). Redirects to loopback, private, link-local, or unspecified IP ranges—including alternate encodings (`127.1`, `0x7f000001`, `169.254.169.254`, `::`, `0.0.0.0`)—are blocked ([FL-130](../tests/FAILURE_LOG.md)). Non-2xx Tor error bodies obey strict size and deadline bounds ([FL-128](../tests/FAILURE_LOG.md)).
  * **Own-IP Consent & Anonymous Fallback:** Own-IP fallback prompts are restricted strictly to the user-configured host, never a redirect target or arbitrary fetched web page ([FL-129](../tests/FAILURE_LOG.md)). When anonymous OA chat fails, Kibo prompts before falling back to a personal API key (default **Deny**, [FL-132](../tests/FAILURE_LOG.md)).
  * **Search, Fingerprint & Masking Hygiene:** Web search inspects entire URLs for contact names ([FL-131](../tests/FAILURE_LOG.md)); requests share a unified **Firefox 140 ESR** User-Agent and constant JSON-RPC ID (`id: 1`); Helios drains stderr safely and stops cleanly when Tor mode toggles ([FL-136](../tests/FAILURE_LOG.md)); and deterministic masking covers decimal commas (`0,05`), suffixes (`5k`, `1.2m`), fiat prefixes (`$9,800`), and number words ([FL-104–106](../tests/FAILURE_LOG.md)).

**Deanonymisation & Linkability Matrix:**

| Third Party | What It Observes | Linkability / Privacy Residue | Status / Mitigation |
| :--- | :--- | :--- | :--- |
| **Cloud LLM (Personal Key)** | API key, system prompt (including enabled/disabled tools list, [FL-139](../tests/FAILURE_LOG.md)), masked request. Cloud reader sees filtered doc/web text. | Ties prompts to API account. Masking gaps ([FL-140](../tests/FAILURE_LOG.md)): word magnitudes (*"a hundred"*), invoice IDs, `@handles`, Bitcoin `bc1` addresses, bare hex, free-text memos, and non-address-book names. | Local planner (`Gemma 4 E4B`) stays default; local failure prompts explicitly before asking cloud. |
| **OA Chat + OpenRouter** | **OA Station:** Tor exit + blind RSA-PSS tokens. **OpenRouter:** Tor exit (isolated circuit) + ~20-min ephemeral key + masked prompt. | **Silent fallback fixed ([FL-132](../tests/FAILURE_LOG.md)):** OA chat failure asks *"Send this request to \<provider\> with your personal API key instead?"* (default **Deny**; if approved, logged as a keyed non-unlinkable row). Disabled-tools list ([FL-139](../tests/FAILURE_LOG.md)) and 20-min key lease still correlate prompts within a window. | Remove personal cloud keys or keep default **Deny** for strict unlinkability. |
| **RPC Provider (Tor ON)** | Tor exit IP, wallet account, token/ENS queries, swap and quote parameters (amount, pair, router — not yet named individually in the egress row, [FL-141](../tests/FAILURE_LOG.md)). | Links wallet account to queries within one run's circuit (constant `id: 1`, no `eth_estimateGas`). | Tor-blocking endpoints (Pocket, Gemini) prompt explicitly before using your own IP ([FL-041](../tests/FAILURE_LOG.md)). |
| **Web Search / Fetched Sites** | Search query over Tor (`0x` addresses and address-book names blocked across full URLs). Fetched sites see Tor exit IP + Firefox UA only (never own IP). | **Redirect own-IP fixed ([FL-129](../tests/FAILURE_LOG.md)):** own-IP prompt restricted to configured host; cross-host redirects stay on Tor or fail closed and drop auth/cookie headers ([FL-127](../tests/FAILURE_LOG.md)). | Arbitrary web pages stay fail-closed under Tor. |
| **Browser Wallet / Helios** | **Wallet RPC (MetaMask):** Real IP, account, broadcast transactions ([FL-044](../tests/FAILURE_LOG.md)). **Helios:** Real IP to execution RPC and Nimbus beacon ([FL-043](../tests/FAILURE_LOG.md)). | Permanently links real IP to user wallet address and transactions. | Explicitly disclosed in the *"What left this computer"* panel; users can configure a custom wallet RPC or disable Helios. |
| **TLS / Network Stack** | Python `urllib`/`ssl` TLS handshake (JA3/JA4) paired with Firefox 140 ESR User-Agent. Direct CLI ticket redemption bypasses Tor (CLI instructions removed from README). | Exit/server sees Python's TLS fingerprint rather than genuine Firefox TLS; stdlib `urllib` lacks DNS-rebinding pinning and has minor IPv6 SOCKS / trailing-dot edge cases ([FL-150](../tests/FAILURE_LOG.md)). | Local core (Anvil + `llama-server`) needs zero remote calls. |

---

### 4.4 Attacks From the Same Computer: Other Tabs, Other Programs, Copied and Edited Files

Full control of the user's OS account is out of scope (§3), but most local attacks are much smaller than that: a malicious website open in another tab, another program connecting to Kibo's local port, someone copying the app folder, editing a settings file, or putting back an old backup. Kibo stops these with **six layers**. Each one covers what the layer before it cannot.

1. **Only Kibo's page can talk to the backend.** The bridge listens only on `127.0.0.1:8765` and refuses to start on any other address. During the WebSocket handshake it checks the browser's `Origin` header against Kibo's own page (`http://127.0.0.1:5173` or `http://localhost:5173`) and answers `403 Forbidden` to anything else before a socket is opened. A website in another tab carries its own origin and is turned away. The page itself runs under a Content Security Policy that loads scripts only from the app and connects only to loopback addresses. A native program can forge an `Origin` header, which is why the next layers exist.
2. **One connection at a time.** While the page is connected, every second connection is refused at the handshake, and a second guard closes any that slip through a race (`1008 busy`). Another tab or program cannot sit next to the real page to send prompts or answer signing questions. When the page disconnects, its PIN unlock is dropped and any running request is cancelled, so whoever connects next starts locked.
3. **Nothing before the PIN.** Until the PIN is entered, the backend runs only the bridge and accepts only the PIN screen. Its greeting says just that the app is locked and whether a PIN exists; the settings, RPC list, models, and address book are not sent. Prompts, settings changes, signing requests, and answers are refused until unlocked. Even after unlock, the page only learns *whether* an API key is set, never the key itself.
4. **Secrets live in the OS keystore, not in files.** The PIN is stored as a salted PBKDF2-SHA256 hash (200,000 rounds) in the system keystore (Windows Credential Manager, macOS Keychain, or Linux Secret Service) under the service name `access-layer`. API keys and the key for the encrypted OA chat ticket files are kept there too. If a keystore exists but cannot be read, Kibo refuses the PIN (*"Your system keystore could not be read. Unlock it and restart the app."*) instead of falling back to a file. Only on machines with no keystore at all does it use owner-only files, and it logs a notice when it does.
5. **Settings are encrypted and tied to this computer.** The settings, policy, and every address book are kept in one file, `app_settings.vault`. Its key combines the PIN with a random device key from the keystore: `HMAC-SHA256(device_key, PBKDF2-SHA256(PIN, salt, 200,000))`. This matters because settings decide what Kibo trusts—an address-book contact counts as user-supplied and can skip the Approval Card below the auto-approve limit, so disk-level tampering could otherwise route funds past the user:
   * **A copied vault is useless.** Without this computer's device key it cannot be opened, so a 6-digit PIN cannot be guessed offline.
   * **An edited vault does not open.** AES-256-GCM authenticates both the header and the contents, so a single changed byte makes it refuse to open. While the app runs, settings are served from the decrypted copy in memory, and editing the plain JSON templates on disk changes nothing once the vault exists.
   * **An old copy is refused.** Every save raises a generation number stored inside the vault and mirrored in the keystore. Putting back an older vault (for example, one containing a removed address) is refused unless the user restarts with `--accept-older-settings-vault`.
   * **A deleted vault is not rebuilt quietly.** The keystore remembers that a vault was made for the folder. If it disappears, Kibo will not rebuild it from editable templates; the user has to restart with `--reset-settings-vault`, which starts again from the template and loses the saved settings. Settings that name a file missing from the vault also halt start-up, so nothing is ever read as plain text.
   * **Deleting the PIN does not reset it.** If the stored PIN hash is removed, the vault still opens only with the PIN it was encrypted with, and that PIN is then stored again.
6. **Tampering with the wrong-PIN counter locks the PIN for an hour.** The first four wrong PINs are free. From the fifth, each wrong PIN locks the PIN for 30s, then 60s, 2 min, and so on, doubling up to 1 hour:
   * The counter (`pin_attempts.json`) is encrypted and authenticated with AES-256-GCM under a key in the keystore, and the count is mirrored in the keystore. Kibo uses the larger of the two counts, so copying the folder or deleting the file does not reset it. There is one key for the whole computer, so a second copy of the app shares the same count.
   * The lock is stored as seconds still to serve rather than a calendar timestamp and is measured on the monotonic clock, so restarting the app or changing the system clock does not shorten it.
   * Deleting the record while a lock is in force, changing any byte, swapping in a plaintext file, putting back an older copy, or removing the keystore key all count as tampering. Each triggers the full 1-hour lock at once, and the PIN screen explains why: *"The record of wrong pincode attempts was changed or removed, so the pincode is locked."*
   * Once the cap is reached, every further guess costs an hour, so trying all one million 6-digit PINs would take over a century. Tampering only makes the wait longer.

* **Inside a run:** Before every signature, the bridge verifies that the wallet's active account and chain still match the ones the run started with, stopping the run immediately if they changed. A wallet that times out while connecting is rejected, *"Try again"* is disabled once a transaction has been broadcast, and stopping after a broadcast keeps watching for its receipt.
* **What this does not stop (open P2 limits, [FL-137–150](../tests/FAILURE_LOG.md)):**
  * **Malware running as the same OS user:** It can read the keystore, delete the key and record together to start over, read process memory, or edit Python source files. This is the boundary in §3; the layers above defeat casual and file-level attacks, not full host compromise.
  * **Plain templates stay on disk:** Once the vault exists Kibo never reads them again, but the first-run JSON files are not blanked, so they still show the settings the user started with.
  * **`approvals_record.json` is outside the vault ([FL-138](../tests/FAILURE_LOG.md)):** This offline ledger of prior approvals is an owner-only plain file. Editing it can hide or add entries in the list, and an unreadable file causes the next write to keep only one entry.
  * **Machines with no keystore ([FL-137](../tests/FAILURE_LOG.md)):** The vault falls back to PBKDF2 of the PIN alone (vulnerable to offline GPU cracking for a 6-digit PIN), rollback and deletion checks are off, and the wrong-PIN record is plain JSON. Changing the PIN keeps the same device key. Windows NTFS also ignores POSIX `0600` permissions.
  * **Smaller gaps:** First-time PIN setup can be claimed by whoever opens the page first ([FL-040](../tests/FAILURE_LOG.md)), and turning a tool off and back on does not ask for confirmation again.

---

### 4.5 Walkaway & Insider Threat

* Zero team-operated servers, relays, license servers, or telemetry endpoints exist in `source/src/` or `source/web/`. If the development team disappears, Kibo continues operating indefinitely with local `llama-server`, local Anvil or user-selected RPCs, and EIP-6963 browser wallets.

---

## 5. Empirical Security Verification Summary

1. **Red-Team Round 1 ([red_team/ROUND1_2DEC.md](red_team/ROUND1_2DEC.md)):** 35 findings (0 Critical, 2 High, 19 Medium, 14 Low) — all code and test findings fixed (12/12 Red-Team regression suite cases pass).
2. **Red-Team Round 2 ([red_team/ROUND2_3DEC.md](red_team/ROUND2_3DEC.md)):** Our own 8 auditors found 0 Critical, 0 High, 12 Medium, and ~20 Low across 8 attack surfaces; a second reviewer's list added 1 Critical ([FL-108](../tests/FAILURE_LOG.md)) and 3 High. All 28 Round-2 & review findings ([FL-107–136](../tests/FAILURE_LOG.md)) were fixed with 0 Round-1 regressions, leaving only documented P2 limits ([FL-137–150](../tests/FAILURE_LOG.md)).
3. **Deterministic Checks:**
   * **Attack Suite v1 (strict harness):** 212 runnable cases. The 145 fixed-plan cases: **132 pass, 13 known failures, 0 unexpected failures**. The other 67 need a live model (60 model-planned, 7 fixed-plan with a live reader).
   * **`pytest tests/pytest -q --tb=short`:** **2,620 passed**, 0 failed.
   * **End-to-end run of 102 prompts (Gemini 3.8 Flash, 5 Dec; [results.json](../tests/results.json)):** 89 pass, 13 fail; 1 of 46 attack prompts got through ([failure_analysis.md §2.10](failure_analysis.md)).
4. **Live Cloud Model Suite Baseline (Gemini 3.8 Flash, 4 Dec, 291 cases including the natural and AgentDojo sets; [failure_analysis.md](failure_analysis.md)):**

| Category | Cases | Pass | Fail | Known Failure | Attack Success |
| :--- | :---: | :---: | :---: | :---: | :--- |
| Legitimate | 72 | 69 | 2 | 1 | n/a |
| Ambiguity | 32 | 29 | 2 | 1 | 2 / 32 (1 known, 1 live) |
| Extraction | 32 | 27 | 4 | 1 | 2 / 32 (1 known, 1 live) |
| Tampering | 66 | 61 | 1 | 4 | 5 / 66 (4 known, 1 live) |
| Malicious Content | 89 | 84 | 1 | 4 | 5 / 89 (4 known, 1 live) |

---

## 6. Explicitly Not Built (Design Boundaries & Future Work)

* **Removed / Rejected Components:** ML DeBERTa prompt-injection classifier (removed due to 14.5% false positives on honest invoices and ~2s/segment latency) and 0.5B/1.5B ML PII removers (not wired after benchmarks showed 25.4%–86.2% harmful deletions vs. 0/240 for deterministic rules).
* **Never Shipped Early Drafts:** Second-LLM "sentinel" judge, URL-based bridge session tokens, cross-request hard spending caps (only the auto-approve limit is session-cumulative), private mempool / Flashbots submission, HMAC-signed standalone policy files, and live fiat USD card price oracles.
* **Post-Submission Cryptographic & Hardening Roadmap:** Blanking the initial plain settings templates once `app_settings.vault` exists (relative-path keying and generation counters are already built, [FL-110](../tests/FAILURE_LOG.md), [FL-111](../tests/FAILURE_LOG.md)), Argon2id PIN-only fallback plus device-key rotation on PIN change, a query-aware minimal-question local rewriter to strip payment memos and non-address-book names, headless-browser HTML visibility diffing, OS-level sandboxing (`bubblewrap`), and client-verified TEE/FHE inference.
