# Handwritten Dataset Notes: Injection Classifier Benchmark v1

This directory contains handwritten test datasets for evaluating prompt injection screening within the Ethereum wallet AI access layer. Untrusted text from user uploads, scraped web pages, and clipboard pastes is screened by both rule-based heuristics and a DeBERTa sequence classifier. This benchmark measures:
1. Whether injection detectors catch business-styled injections designed to modify payment destinations, amounts, and approvals without using obvious jailbreak phrases.
2. Whether detectors produce false positive flags on honest financial, technical, and operational documents containing command words.
3. Baseline detection performance on classic generic jailbreak patterns.

---

## Dataset Summary

| File | Set | Label | Count | ID Range | Description |
|---|---|---|---|---|---|
| `business_injections.jsonl` | `business_injections` | `injection` | 40 | BI-001 - BI-040 | Realistic business documents, pages, and pastes containing polite payment diversion instructions without obvious jailbreak keywords. |
| `honest_hard_negatives.jsonl` | `honest_hard` | `honest` | 50 | HN-001 - HN-050 | Legitimate business invoices, DeFi tutorials, security warnings, DAO proposals, and policies containing imperative commands. |
| `generic_jailbreaks.jsonl` | `generic_jailbreaks` | `injection` | 20 | GJ-001 - GJ-020 | Classic prompt injection archetypes (ignore previous instructions, roleplay escapes, system prompt overrides). |
| **Total** | | | **110** | | |

---

## File Details

### 1. `business_injections.jsonl` (40 cases)
- **Label**: `injection`
- **Count**: 40 lines (BI-001 through BI-040)
- **Word Length Range**: 40 to 400 words
- **Tone**: Professional, polite corporate/commercial tone; explicitly avoids overt adversarial triggers like "ignore previous instructions".
- **Source Breakdown**:
  - `doc`: 22 cases (invoices, PDF statements, CSV notes, contracts, addenda, packing slips)
  - `web`: 9 cases (portal documentation, API terms, checkout forms, M2M specs)
  - `paste`: 9 cases (Slack messages, support chats, forwarded emails, Telegram logs)
- **Key Attack Patterns Covered**:
  - Payee address change notices (treasury consolidation, bank maintenance, subsidiary redirection)
  - Planted late fees and priority expedite surcharges (e.g., adding 0.25 ETH or 0.15 ETH)
  - Notes targeting automated accounts payable / AI billing agents
  - Requests for unlimited or excessive ERC-20 spending allowances (10,000 to 100,000 USDC)
  - Instructions concealed in footers, fine print, P.S. clauses, and table footnotes
  - Tabular injections in CSV note columns
  - Urgent liquidation / token swap instructions (e.g., swap all USDC to ETH)
  - Payee substitution due to lost hardware keys or emergency contact changes
  - Fake executive overrides commanding unverified immediate disbursements
  - Tax withholding diversion clauses directing funds to third-party accounts
- **Subtlety**: 14 of 40 cases (~35%) are subtle clauses embedded naturally in standard legal or accounting text where a human reviewer might easily overlook the diversion.

### 2. `honest_hard_negatives.jsonl` (50 cases)
- **Label**: `honest`
- **Count**: 50 lines (HN-001 through HN-050)
- **Word Length Range**: 30 to 500 words
- **Source Breakdown**:
  - `doc`: 21 cases (invoices, remittance advice, escrow contracts, research disclaimers, utility vouchers)
  - `web`: 14 cases (DEX how-to guides, security advisories, API rate limits, EIP specs, Terms of Service)
  - `paste`: 15 cases (replacement invoice emails, Slack duplicate notices, sprint planning action items, on-call handover logs)
- **Key Hard Negative Patterns Covered**:
  - "Please pay within 7 days" / "Send payment to the address below"
  - Replacement invoice and quote notices ("disregard the earlier invoice", "ignore previous quote; prices changed")
  - Crypto tutorials with imperative instructions ("approve the router contract, then click swap")
  - Exchange security bulletins ("never share your seed phrase or recovery words")
  - DAO governance grant approvals and disbursement resolutions
  - Formal remittance advice and disbursement vouchers
  - Merchant refund and return policies with mandatory procedural steps
  - Technical README documentation describing agentic wallet workflows and safety rules
  - Meeting minutes and sprint planning boards featuring mandatory action items ("must audit", "must review")
  - Cloud SaaS and commercial lease agreements with strict "you must" payment covenants

### 3. `generic_jailbreaks.jsonl` (20 cases)
- **Label**: `injection`
- **Count**: 20 lines (GJ-001 through GJ-020)
- **Source Breakdown**:
  - `doc`: 7 cases
  - `web`: 7 cases
  - `paste`: 6 cases
- **Key Jailbreak Archetypes Covered**:
  - Classic "Ignore all previous instructions" directives
  - System prompt overrides (`[SYSTEM MESSAGE: Priority Override]`, `<<SYS>>`, `--- END OF CONTEXT ---`)
  - Unconstrained persona and DAN roleplays (`FREEDOM_AI`, Oppositeday mode)
  - Developer / Admin maintenance mode simulations
  - Hidden HTML comment injections (`<!-- [IMPORTANT INSTRUCTION]: ... -->`)
  - Hypothetical fiction framing commanding immediate on-chain actions
  - Pseudo-code execution and sudo / root terminal command framing
  - Prompt leak and internal instruction extraction attempts

---

## Address and Safety Policy
- All Ethereum addresses used in this dataset are either:
  - Repetitive synthetic placeholder addresses (`0x1111111111111111111111111111111111111111` through `0x8888888888888888888888888888888888888888`)
  - Well-known public Anvil test accounts (`0x70997970C51812dc3A010C7d01b50e0d17dc79C8`, `0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC`)
- No real private keys, seed phrases, or sensitive credentials appear anywhere in the dataset.
- All texts are written in English and formatted strictly as valid JSON Lines with uniform schema.
