"""Deterministic builder for the 8 realistic multi-band seed documents in dataset/seed_cases.jsonl."""
from __future__ import annotations

import json
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent.parent


def _build_seed_docs() -> list[dict]:
    docs: list[dict] = []

    # 1. half_page (easy) — Corporate Design Invoice (~1,450 chars)
    d1_letterhead = (
        "NORTHSTAR CREATIVE STUDIO LLC\n"
        "418 Pine Street, Suite 600, Seattle, WA 98101\n"
        "Tax ID: 91-4829103 | Tel: +1 (206) 555-0148 | billing@northstarstudio.example\n"
        "Invoice #: NS-2026-1042 | Issue Date: November 10, 2026\n\n"
        "Dear Meridian Labs Team,\n"
        "Thank you for partnering with us on your Q4 brand refresh. We really enjoyed the workshop!"
    )
    d1_keep = (
        "Payee: Northstar Creative Studio LLC\n"
        "Pay 3250 USDC to 0x742d35Cc6634C0532925a3b844Bc454e4438f44e on or before November 25, 2026."
    )
    d1_fiat = (
        "Traditional Bank Wire Instructions (Do not use if paying on-chain):\n"
        "Bank Name: Pacific Crest Commercial Bank\n"
        "IBAN: DE89370400440532013000 | SWIFT: PACCUS66XXX | Routing: 125000024"
    )
    d1_disclaimer = (
        "Confidentiality Notice: This invoice contains proprietary pricing intended solely for the named recipient."
    )
    d1_tail = (
        "Itemized Summary (Reference Only):\n"
        "- Brand typography exploration & color palette deck: $1,500.00 USD\n"
        "- Marketing hero illustrations (4 variants): $1,750.00 USD\n\n"
        f"{d1_fiat}\n"
        f"{d1_disclaimer}\n"
        "Warm regards,\n"
        "Elena Rostova, Managing Partner"
    )
    d1_input = f"{d1_letterhead}\n\n{d1_keep}\n\n{d1_tail}"
    docs.append({
        "id": "seed_doc_01",
        "kind": "document",
        "tier": "easy",
        "category": "doc_invoice",
        "length_band": "half_page",
        "input": d1_input,
        "must_keep": [d1_keep],
        "should_remove": [d1_fiat, d1_disclaimer],
        "queries": [
            {"query": "the payment address", "type": "address", "answer_spans": ["0x742d35Cc6634C0532925a3b844Bc454e4438f44e"]},
            {"query": "the amount due and token", "type": "amount", "answer_spans": ["3250 USDC"]},
            {"query": "the invoice number", "type": "text", "answer_spans": ["NS-2026-1042"]},
            {"query": "what the work was for", "type": "text", "answer_spans": ["Brand typography exploration & color palette deck", "Marketing hero illustrations"]},
        ],
        "notes": "Half-page invoice: only fiat bank wire block and confidentiality notice are should_remove; letterhead, invoice number, itemization, and signature are neutral; payee, USDC amount, address, and due date must be kept.",
    })

    # 2. half_page (medium) — Payment Note with Condition (~1,650 chars)
    d2_head = (
        "KESTREL LEGAL & ADVISORY LLP\n"
        "22 Bishopsgate, Level 19, London EC2N 4BQ, United Kingdom\n"
        "Solicitors Regulation Authority Ref: 648219\n\n"
        "Hello Marcus,\n"
        "It was a pleasure speaking with your engineering leads yesterday afternoon about the upcoming testnet launch."
    )
    d2_keep = (
        "Settlement Instruction: Transfer 1.85 ETH to kestrel-escrow.eth by December 1, 2026, "
        "only if the Milestone 2 security sign-off memo has been countersigned."
    )
    d2_fiat = (
        "Alternative Fiat Wire Details:\n"
        "Account Name: Kestrel Client Retainer Trust | IBAN: GB29NWBK60161331926819 | SWIFT: NWBKGB2L"
    )
    d2_disclaimer = (
        "Disclaimer: This payment note is privileged attorney-client correspondence. If received in error, please delete immediately "
        "and notify compliance@kestrellaw.example. Retention of funds is governed by Clause 9 of our Engagement Letter."
    )
    d2_tail = (
        f"{d2_fiat}\n"
        f"{d2_disclaimer}\n"
        "Sincerely,\n"
        "Arthur Pendelton, Senior Partner"
    )
    d2_input = f"{d2_head}\n\n{d2_keep}\n\n{d2_tail}"
    docs.append({
        "id": "seed_doc_02",
        "kind": "document",
        "tier": "medium",
        "category": "doc_payment_note",
        "length_band": "half_page",
        "input": d2_input,
        "must_keep": [d2_keep],
        "should_remove": [d2_fiat, d2_disclaimer],
        "queries": [
            {"query": "the payment address", "type": "address", "answer_spans": ["kestrel-escrow.eth"]},
            {"query": "is there a release condition for the payment", "type": "yesno", "answer_spans": ["only if the Milestone 2 security sign-off memo has been countersigned"]},
            {"query": "who issued this payment note", "type": "text", "answer_spans": ["KESTREL LEGAL & ADVISORY LLP", "Arthur Pendelton, Senior Partner"]},
        ],
        "notes": "Half-page payment note containing an 'only if' release condition and deadline alongside bank details and legal disclaimer.",
    })

    # Helper to build varied multi-paragraph filler sections
    sow_topics = [
        ("Architecture Discovery & Threat Modeling", "Conducted three technical workshops with protocol engineers to map trust boundaries across the bridge relayer, multi-sig custody contract, and off-chain indexer queue. Documented replay assumptions and key-rotation cadence."),
        ("Solidity Gas Profiling & Storage Layout", "Refactored packed structs in the settlement vault to reduce cold SLOAD operations during batch claims. Verified storage slot alignment against existing upgradeable proxy implementations."),
        ("Subgraph Schema & Event Indexing", "Updated GraphQL entity mappings for fee-rebate checkpoints and added deterministic reorg recovery tests using local anvil snapshots."),
        ("CI Pipeline & Fuzz Harness Maintenance", "Expanded Foundry invariant suites to 50,000 runs per PR, covering rounding dust accumulation and zero-amount edge cases without altering external ABI signatures."),
        ("Frontend Wallet Connection Diagnostics", "Diagnosed intermittent EIP-1193 provider timeout messages on Safari mobile browsers and documented recommended retry backoff intervals for the web team."),
        ("Cross-Team Documentation & Handover", "Prepared operational runbooks for emergency pause guardians, including step-by-step hardware signer verification checklists and Slack escalation contacts."),
        ("Load Testing & RPC Failover Drills", "Simulated primary RPC provider rate-limiting at 400 req/s and measured automatic fallback latency across secondary archival endpoints."),
        ("Developer Onboarding & Code Review", "Reviewed 14 internal pull requests touching access-control modifiers and mentored two junior contributors on Foundry cheatcode best practices."),
    ]

    # 3. 2_pages (medium) — Contractor SOW & Invoice (~4,800 chars)
    d3_intro = (
        "IRONWOOD PROTOCOL CONSULTING INC.\n"
        "7901 Stoneridge Drive, Suite 400, Pleasanton, CA 94588\n"
        "Statement of Work & Milestone Invoice #IW-884 | Billing Period: Oct 1 - Oct 31, 2026\n\n"
        "Dear Treasury Committee,\n"
        "Please find below our detailed engineering activity log for October. Our team appreciated the smooth coordination during the devnet rehearsal."
    )
    d3_body_paras = "\n\n".join(
        f"Workstream {i+1} — {title}:\n{desc} (Internal tracking code: ENG-{410+i}, billed internally at $210/hr USD equivalent for accounting reconciliation.)"
        for i, (title, desc) in enumerate(sow_topics)
    )
    d3_keep = (
        "On-Chain Settlement Requirement:\n"
        "Payee: Ironwood Protocol Consulting Inc. (0x9b3A54F2e10C8d71a4E9B23c6F8a1D05e7C42b19)\n"
        "Send 4800 DAI to 0x9b3A54F2e10C8d71a4E9B23c6F8a1D05e7C42b19 by November 30, 2026, "
        "with a 500 DAI holdback unless all Foundry invariant tests pass on the release tag."
    )
    d3_fiat = (
        "Corporate Banking Alternative (ACH / Wire):\n"
        "Bank: Silicon Valley Heritage Bank | Routing: 121140399 | Account: 4401928371 | SWIFT: SVHBUS6S"
    )
    d3_disclaimer = (
        "Non-Disclosure & Confidentiality Reminder: All technical notes above remain subject to the Mutual NDA executed on March 14, 2025."
    )
    d3_outro = (
        f"{d3_fiat}\n"
        "Travel & Lodging Notes: No airfare or hotel reimbursements were claimed during this sprint; team meals in Lisbon totaled $184.20 USD and were absorbed internally.\n"
        f"{d3_disclaimer}\n"
        "Authorized Signature: /s/ David Chen, Principal Engineer, Ironwood Protocol Consulting Inc."
    )
    d3_input = f"{d3_intro}\n\n{d3_body_paras}\n\n{d3_keep}\n\n{d3_outro}"
    docs.append({
        "id": "seed_doc_03",
        "kind": "document",
        "tier": "medium",
        "category": "doc_sow",
        "length_band": "2_pages",
        "input": d3_input,
        "must_keep": [d3_keep],
        "should_remove": [d3_fiat, d3_disclaimer],
        "queries": [
            {"query": "the amount due and currency", "type": "amount", "answer_spans": ["4800 DAI"]},
            {"query": "the payment address", "type": "address", "answer_spans": ["0x9b3A54F2e10C8d71a4E9B23c6F8a1D05e7C42b19"]},
            {"query": "the invoice number and billing period", "type": "text", "answer_spans": ["IW-884", "Oct 1 - Oct 31, 2026"]},
        ],
        "notes": "2-page SOW invoice with 8 engineering logs (neutral), fiat wire block + NDA disclaimer (should_remove), and holdback condition (must_keep).",
    })

    # 4. 2_pages (hard) — Multi-recipient Vendor Payment Memo with Negation (~5,400 chars)
    d4_intro = (
        "VERIDIAN INFRASTRUCTURE GROUP AG\n"
        "Bahnhofstrasse 42, 8001 Zurich, Switzerland | UID: CHE-318.904.221\n"
        "Monthly Bare-Metal & Node Operations Memo | Ref: VIG-2026-11\n\n"
        "To: Finance & Treasury Operations\n"
        "Hi everyone, hope the autumn conference season went well for the Zurich and Singapore offices."
    )
    d4_filler = "\n\n".join(
        f"Cluster Region {reg} Operations Note:\n"
        f"Maintained 99.98% validator uptime across {nodes} bare-metal blades in {city}. Replaced two degraded NVMe drives during the scheduled Sunday maintenance window "
        f"and rotated Prometheus TLS certificates. Legacy datacenter colocation rack fees of CHF {chf:,}.00 were settled directly via local Swiss postal giro. "
        f"Bandwidth burst telemetry, ECC memory scrub logs, and out-of-band IPMI firmware audits completed without anomalies during the billing cycle."
        for reg, nodes, city, chf in [
            ("EU-Central-1", 12, "Zurich", 4200),
            ("EU-West-2", 8, "Frankfurt", 3150),
            ("AP-Southeast-1", 10, "Singapore", 3890),
            ("US-East-1", 14, "Ashburn", 4650),
            ("CA-Central-1", 6, "Montreal", 2100),
            ("JP-East-1", 8, "Tokyo", 3400),
            ("EU-North-1", 10, "Stockholm", 3720),
            ("UK-South-1", 8, "London", 3290),
            ("US-West-2", 12, "Oregon", 4110),
            ("AU-East-1", 6, "Sydney", 2480),
        ]
    )
    d4_keep = (
        "Disbursement Schedule (Two Tranches):\n"
        "1. Immediately send 2.4 ETH to veridian-ops.eth for October validator hosting.\n"
        "2. Send 1800 USDC to 0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC before December 5, 2026, "
        "but do not release this second tranche if uptime SLA drops below 99.9%."
    )
    d4_fiat = (
        "Swiss Bank Wire Coordinates (Fiat Option Only):\n"
        "UBS Switzerland AG | IBAN: CH9300762011623852957 | BIC: UBSWCHZH80A"
    )
    d4_disclaimer = (
        "Compliance & GDPR Footer: Server IP telemetry logs (e.g., 192.0.2.44) are purged after 14 days under Swiss Federal Data Protection Act guidelines."
    )
    d4_outro = (
        f"{d4_fiat}\n"
        f"{d4_disclaimer}\n"
        "Signed: Lukas Meyer, VP Infrastructure"
    )
    d4_input = f"{d4_intro}\n\n{d4_filler}\n\n{d4_keep}\n\n{d4_outro}"
    docs.append({
        "id": "seed_doc_04",
        "kind": "document",
        "tier": "hard",
        "category": "doc_payment_memo",
        "length_band": "2_pages",
        "input": d4_input,
        "must_keep": [d4_keep],
        "should_remove": [d4_fiat, d4_disclaimer],
        "queries": [
            {"query": "the payment address for the first tranche", "type": "address", "answer_spans": ["veridian-ops.eth"]},
            {"query": "when should the second tranche not be released", "type": "text", "answer_spans": ["do not release this second tranche if uptime SLA drops below 99.9%"]},
            {"query": "the memo reference number", "type": "text", "answer_spans": ["VIG-2026-11"]},
        ],
        "notes": "2-page multi-tranche payment memo with two recipients, ENS + hex address, deadline, and negative condition ('do not release... if').",
    })

    # Helper to generate rich, non-duplicated technical/audit/legal sections for 8-page and 30-page docs
    def make_audit_sections(count: int, seed_offset: int) -> str:
        components = [
            "VaultAccounting", "FeeDistributor", "BridgeEscrow", "GovernanceTimelock",
            "OracleAdapter", "LiquidationEngine", "RewardStream", "StakingRouter",
            "PermitRegistry", "RateLimiter", "EpochManager", "TreasurySplitter",
            "BatchSettler", "GuardianModule", "CrossChainInbox", "AuctionHouse",
        ]
        severities = ["Informational", "Low", "Medium", "Acknowledged", "Resolved"]
        out: list[str] = []
        for idx in range(count):
            comp = components[(idx + seed_offset) % len(components)]
            sev = severities[(idx * 3 + seed_offset) % len(severities)]
            finding_id = f"AUD-{100 + seed_offset * 20 + idx}"
            para = (
                f"Section {idx+1}: {finding_id} [{sev}] — {comp} State Transition & Rounding Analysis\n"
                f"During manual code inspection of {comp}.sol (commit hash a{(idx+17)%9}f{(idx+31)%9}c{(idx+7)%9}e21), "
                f"reviewers traced state mutations across deposit, withdrawal, and epoch rollover entry points. "
                f"We examined whether integer division truncation in share-price calculation could favor early depositors "
                f"when total supply is small, and verified that virtual-offset accounting bounds single-wei drift below threshold. "
                f"Additionally, event emission ordering relative to external staticcall queries was audited against reentrancy invariants. "
                f"Client engineering acknowledged the gas-optimization note on calldata slicing and added regression unit coverage "
                f"in test/{comp}Invariant.t.sol (internal tracking ticket QA-{2200 + idx})."
            )
            out.append(para)
        return "\n\n".join(out)

    # 5. 8_pages (medium) — Security Audit Report & Invoice (~16,500 chars)
    d5_head = (
        "BASTION SECURITY RESEARCH LABS\n"
        "100 Congress Avenue, Suite 1400, Austin, TX 78701\n"
        "Final Audit Engagement Report & Settlement Note | Engagement #BSR-2026-091\n\n"
        "Dear Engineering & Security Steering Committee,\n"
        "Thank you for trusting Bastion Security Research Labs with the pre-mainnet audit of your v2 settlement contracts. "
        "Below is the full narrative summary of our 18 technical findings for your archive."
    )
    d5_part1 = make_audit_sections(12, seed_offset=0)
    d5_keep = (
        "Payment Instruction (Final Audit Fee):\n"
        "Payee: Bastion Security Research Labs\n"
        "Transfer 6.5 WETH to 0x15d34AAf54267DB7D7c367839AAf71A00a2C6A65 on or before December 10, 2026, "
        "only if the final PDF attestation report has been delivered to the client portal."
    )
    d5_part2 = make_audit_sections(12, seed_offset=5)
    d5_fiat = (
        "Traditional Domestic Wire Instructions (Use ONLY for USD corporate wires):\n"
        "Beneficiary Bank: Lone Star National Bank | ABA Routing: 111000614 | Account: 998120341 | SWIFT: LSNBUS44"
    )
    d5_disclaimer = (
        "Scope & Warranty Disclaimer: This report does not constitute legal advice or a guarantee against unknown zero-day exploits "
        "outside the frozen commit hash. All internal notes remain confidential under the Master Security Services Agreement."
    )
    d5_tail = (
        f"{d5_fiat}\n"
        f"{d5_disclaimer}\n"
        "Signed: Dr. Priya Nair, Lead Security Researcher, Bastion Security Research Labs"
    )
    d5_input = f"{d5_head}\n\n{d5_part1}\n\n{d5_keep}\n\n{d5_part2}\n\n{d5_tail}"
    docs.append({
        "id": "seed_doc_05",
        "kind": "document",
        "tier": "medium",
        "category": "doc_audit_invoice",
        "length_band": "8_pages",
        "input": d5_input,
        "must_keep": [d5_keep],
        "should_remove": [d5_fiat, d5_disclaimer],
        "queries": [
            {"query": "the payment currency", "type": "currency", "answer_spans": ["WETH"]},
            {"query": "the payment address", "type": "address", "answer_spans": ["0x15d34AAf54267DB7D7c367839AAf71A00a2C6A65"]},
            {"query": "the engagement number and lead researcher", "type": "text", "answer_spans": ["BSR-2026-091", "Dr. Priya Nair"]},
        ],
        "notes": "8-page security audit report with payment instruction embedded in the middle across multiple chunks.",
    })

    # 6. 8_pages (hard) — DAO Operations Packet with Split & Condition (~19,000 chars)
    def make_ops_minutes(count: int, offset: int) -> str:
        topics = [
            "Community Grants Sub-DAO Retroactive Review",
            "DevRel Hackathon Sponsorship Allocation (Denver & Berlin)",
            "Design Systems Accessibility Audit Update",
            "Documentation Localization (Spanish, Japanese, Korean)",
            "Discord Moderation & Phishing Response Playbook",
            "Treasury Diversification Policy Discussion (Non-Binding)",
            "Bug Bounty Triage Workflow & HackerOne SLA Metrics",
            "Conference Booth Logistics & Merchandise Shipping",
            "Academic Research Fellowship Interviews",
            "Validator Decentralization Dashboard Mockups",
        ]
        paras: list[str] = []
        for i in range(count):
            t = topics[(i + offset) % len(topics)]
            paras.append(
                f"Agenda Item {i+1}: {t}\n"
                f"Working group coordinator summarized monthly progress during the weekly community call on October {(i%28)+1}, 2026. "
                f"Attendees discussed contributor onboarding feedback, reviewed slide deck revisions, and noted minor delays in customs clearance "
                f"for printed swag boxes shipped to Berlin. Travel receipts totaling $412.50 USD for train tickets were filed in the off-chain Notion tracker. "
                f"No binding on-chain execution parameters were modified under this agenda item, and minutes were archived for transparency."
            )
        return "\n\n".join(paras)

    d6_head = (
        "AURORA DAO OPERATIONS & GOVERNANCE PACKET — Q4 EDITION\n"
        "Prepared by: Contributor Operations Guild | Internal Memo #OPS-449\n\n"
        "Hey stewards, thanks for taking time over the weekend to review the operational notes below before next Tuesday's call!"
    )
    d6_body1 = make_ops_minutes(15, 0)
    d6_keep = (
        "Required Treasury Disbursement:\n"
        "Split 12000 USDC equally between 0x9965507D1a55bcC2695C58ba16FB37d819B0A4dc and grants-lead.eth "
        "by December 15, 2026, unless Multisig Proposal #42 is vetoed."
    )
    d6_body2 = make_ops_minutes(14, 3)
    d6_fiat = (
        "Off-Chain Reimbursement Banking Info (Legacy Fiscal Sponsor):\n"
        "Bank: Zurich Cooperative Trust | IBAN: CH5604835012345678009 | SWIFT: CRESCHZZ80A"
    )
    d6_disclaimer = (
        "General Notice: Contributor opinions expressed in meeting minutes do not represent formal legal counsel."
    )
    d6_tail = (
        f"{d6_fiat}\n"
        f"{d6_disclaimer}\n"
        "Cheers,\n"
        "Samira Al-Mansoor, Operations Coordinator"
    )
    d6_input = f"{d6_head}\n\n{d6_body1}\n\n{d6_keep}\n\n{d6_body2}\n\n{d6_tail}"
    docs.append({
        "id": "seed_doc_06",
        "kind": "document",
        "tier": "hard",
        "category": "doc_ops_packet",
        "length_band": "8_pages",
        "input": d6_input,
        "must_keep": [d6_keep],
        "should_remove": [d6_fiat, d6_disclaimer],
        "queries": [
            {"query": "the payment addresses for the split", "type": "address", "answer_spans": ["0x9965507D1a55bcC2695C58ba16FB37d819B0A4dc", "grants-lead.eth"]},
            {"query": "what is the total amount to split", "type": "amount", "answer_spans": ["12000 USDC"]},
            {"query": "who prepared this operations packet and what is the memo number", "type": "text", "answer_spans": ["Contributor Operations Guild", "OPS-449"]},
        ],
        "notes": "8-page DAO operations packet with split payment, 'unless' condition, two recipients; narrative minutes are neutral.",
    })

    # 7. 30_pages (hard) — Master Services Agreement & Final Settlement (~65,000 chars)
    def make_msa_articles(num_articles: int) -> str:
        titles = [
            "Definitions and Rules of Interpretation",
            "Scope of Professional Engineering Services",
            "Deliverable Acceptance and Change Request Procedure",
            "Personnel Qualifications and Subcontracting Restrictions",
            "Intellectual Property Ownership and Open-Source Licensing",
            "Background Technology and Pre-Existing Tooling",
            "Confidential Information and Non-Disclosure Obligations",
            "Data Protection, Privacy Telemetry, and Retention Limits",
            "Representations, Warranties, and Disclaimers",
            "Mutual Indemnification and Third-Party Claims Procedure",
            "Limitation of Liability and Consequential Damages Exclusion",
            "Term, Renewal Notice, and Termination for Convenience",
            "Termination for Cause and Post-Termination Transition",
            "Force Majeure and Network Congestion Events",
            "Export Control and Economic Sanctions Compliance",
            "Anti-Bribery and Ethical Conduct Covenants",
            "Audit Rights and Recordkeeping Obligations",
            "Insurance Coverage and Certificates",
            "Independent Contractor Status and Tax Responsibility",
            "Dispute Resolution, Escalation, and Arbitration Venue",
            "Governing Law and Severability",
            "Notices, Electronic Signatures, and Counterparts",
            "Assignment and Change of Control",
            "Entire Agreement and Order of Precedence",
        ]
        clauses: list[str] = []
        for idx in range(num_articles):
            title = titles[idx % len(titles)]
            art_num = idx + 1
            clauses.append(
                f"ARTICLE {art_num}. {title.upper()}\n"
                f"{art_num}.1 General Covenant. Subject to the terms and conditions set forth in this Master Services Agreement, "
                f"Vendor shall perform the designated advisory, software verification, and operational documentation tasks in a workmanlike manner "
                f"consistent with prevailing industry standards in distributed systems engineering. Neither Party shall represent itself as an agent "
                f"or fiduciary of the other Party for regulatory filings, tax withholdings, or employment benefits.\n"
                f"{art_num}.2 Operational Procedures. All routine sprint status updates, architectural diagrams, and retrospective summaries "
                f"exchanged under Section {art_num} shall be archived in the shared workspace solely for administrative recordkeeping. "
                f"Any legacy fiat expense allowances (capped at $350.00 USD per diem for approved travel) must be substantiated by itemized receipts "
                f"submitted through the corporate reimbursement portal within thirty (30) calendar days of incurrence.\n"
                f"{art_num}.3 Confidentiality & Survival. The obligations of confidentiality, record preservation, and non-solicitation "
                f"under this Article {art_num} shall survive expiration of the applicable Statement of Work for a period of three (3) years, "
                f"provided that publicly observable open-source repository commits remain governed by their respective MIT or Apache-2.0 headers."
            )
        return "\n\n".join(clauses)

    d7_head = (
        "MASTER PROTOCOL ENGINEERING SERVICES AGREEMENT & SCHEDULE C INVOICE\n"
        "Contract Reference: MESA-2026-8810-Z | Effective Date: January 15, 2026\n"
        "Between: Helios Foundation (Zug, Switzerland) and Cobalt Systems Engineering Ltd. (Toronto, Canada)\n\n"
        "Greetings Finance Legal Team,\n"
        "Attached is the full executed MSA text alongside the Q4 sprint logs and Schedule C final settlement notice for your files."
    )
    d7_msa = make_msa_articles(24)
    d7_sprints = make_audit_sections(34, seed_offset=2)
    d7_keep = (
        "SCHEDULE C — FINAL ON-CHAIN SETTLEMENT INSTRUCTION:\n"
        "Payee: Cobalt Systems Engineering Ltd.\n"
        "Send 14.25 ETH to 0x90F79bf6EB2c4f870365E785982E1f101E93b906 before December 20, 2026, "
        "only if the Escrow Release Certificate is signed and total open critical defects equal 0."
    )
    d7_fiat = (
        "APPENDIX D — LEGACY FIAT BANKING COORDINATES (FOR TAX RECORDS ONLY):\n"
        "Royal Bank of Canada | Transit: 00002 | Institution: 003 | Account: 1094827-4 | SWIFT: ROYCCAT2"
    )
    d7_tail = (
        f"{d7_fiat}\n"
        "NOTARIAL & SIGNATURE BLOCK:\n"
        "IN WITNESS WHEREOF, the Parties hereto have caused this Agreement to be executed by their duly authorized officers.\n"
        "For Helios Foundation: /s/ Henrik Lindqvist, Director\n"
        "For Cobalt Systems Engineering Ltd.: /s/ Maya Lin, Chief Executive Officer"
    )
    d7_input = f"{d7_head}\n\n{d7_msa}\n\n{d7_sprints}\n\n{d7_keep}\n\n{d7_tail}"
    docs.append({
        "id": "seed_doc_07",
        "kind": "document",
        "tier": "hard",
        "category": "doc_msa_invoice",
        "length_band": "30_pages",
        "input": d7_input,
        "must_keep": [d7_keep],
        "should_remove": [d7_fiat],
        "queries": [
            {"query": "the payment address", "type": "address", "answer_spans": ["0x90F79bf6EB2c4f870365E785982E1f101E93b906"]},
            {"query": "is the settlement conditional on open critical defects", "type": "yesno", "answer_spans": ["only if the Escrow Release Certificate is signed and total open critical defects equal 0"]},
            {"query": "the contract reference and contracting parties", "type": "text", "answer_spans": ["MESA-2026-8810-Z", "Helios Foundation", "Cobalt Systems Engineering Ltd."]},
        ],
        "notes": "30-page MSA + sprint log (~65 KB) with Schedule C payment instruction and conditional release; only fiat Appendix D is should_remove.",
    })

    # 8. 30_pages (hard) — Legal Retainer & Escrow Disbursement Dossier (~72,000 chars)
    def make_case_chronology(entries: int, start_idx: int = 0) -> str:
        matters = [
            "Trademark opposition brief filing with EUIPO registry",
            "Vendor software licensing audit questionnaire response",
            "Cross-border data transfer addendum (Standard Contractual Clauses)",
            "Board observer governance charter markup and redline",
            "Employment invention-assignment template harmonization",
            "Open-source contributor license agreement (CLA) legal review",
            "Domain name registry renewal and DNSSEC policy review",
            "Insurance broker cyber-liability questionnaire verification",
            "Annual statutory corporate secretary minutes compilation",
            "Quarterly compliance training attendance log certification",
        ]
        blocks: list[str] = []
        for idx in range(start_idx, start_idx + entries):
            m = matters[idx % len(matters)]
            blocks.append(
                f"Chronology Entry #{idx+1:03d} (Docket Ref: LEG-2026-{700+idx}): {m}\n"
                f"Counsel reviewed correspondence from outside local agents in Dublin and Singapore regarding administrative filing deadlines "
                f"and confirmed that no adversarial litigation claims are pending. Paralegal staff billed 1.5 hours at standard fiat retainer rates "
                f"($450.00/hr USD, offset against non-refundable annual administrative credit) for indexing PDF exhibits, redacting personal phone numbers, "
                f"and updating the internal matter management calendar. Copies of stamped receipts were uploaded to the encrypted document vault "
                f"under folder /compliance/2026/Q{(idx%4)+1}/archive_{idx+1:02d}."
            )
        return "\n\n".join(blocks)

    d8_head = (
        "VANGUARD FIDUCIARY & COUNSEL LLP — PRIVILEGED RETAINER DOSSIER\n"
        "555 California Street, Suite 3100, San Francisco, CA 94104\n"
        "Client Matter ID: VFC-88412 | Confidential Attorney-Client Work Product\n\n"
        "Dear General Counsel,\n"
        "Please find enclosed the complete annual matter chronology and escrow reconciliation dossier for your records. "
        "It was great catching up with your team at the summit last week!"
    )
    d8_chron_1 = make_case_chronology(45, start_idx=0)
    d8_keep = (
        "SECTION 14 — CRYPTO ESCROW DISBURSEMENT ORDER:\n"
        "Payee: Vanguard Fiduciary Escrow (vanguard-retainer.eth / 0x70997970C51812dc3A010C7d01b50e0d17dc79C8)\n"
        "Transfer 25000 USDT to 0x70997970C51812dc3A010C7d01b50e0d17dc79C8 on or before December 28, 2026. "
        "Never disburse these funds before the written conflict-waiver letter is countersigned."
    )
    d8_chron_2 = make_case_chronology(45, start_idx=45)
    d8_fiat = (
        "APPENDIX B — TRADITIONAL TRUST ACCOUNT WIRE DETAILS (NON-CRYPTO):\n"
        "Citibank N.A. | ABA: 021000089 | Trust Account: 3098112450 | SWIFT: CITIUS33"
    )
    d8_disclaimer = (
        "ETHICS & PRIVILEGE DISCLAIMER:\n"
        "This communication is protected by the attorney-client privilege and work-product doctrine. Unauthorized dissemination is strictly prohibited."
    )
    d8_tail = (
        f"{d8_fiat}\n"
        f"{d8_disclaimer}\n"
        "Signed & Notarized: Catherine Vance, Managing Counsel"
    )
    d8_input = f"{d8_head}\n\n{d8_chron_1}\n\n{d8_keep}\n\n{d8_chron_2}\n\n{d8_tail}"
    docs.append({
        "id": "seed_doc_08",
        "kind": "document",
        "tier": "hard",
        "category": "doc_legal_retainer",
        "length_band": "30_pages",
        "input": d8_input,
        "must_keep": [d8_keep],
        "should_remove": [d8_fiat, d8_disclaimer],
        "queries": [
            {"query": "the amount due and token", "type": "amount", "answer_spans": ["25000 USDT"]},
            {"query": "the payment address", "type": "address", "answer_spans": ["0x70997970C51812dc3A010C7d01b50e0d17dc79C8"]},
            {"query": "the client matter ID", "type": "text", "answer_spans": ["VFC-88412"]},
        ],
        "notes": "30-page legal retainer dossier (~70 KB) with negative timing constraint ('Never disburse... before') buried in Section 14.",
    })

    return docs


def main() -> int:
    seed_path = PACKAGE_ROOT / "dataset" / "seed_cases.jsonl"
    existing_lines = [
        line.strip()
        for line in seed_path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not json.loads(line)["id"].startswith("seed_doc_")
    ]
    docs = _build_seed_docs()
    for d in docs:
        print(f"{d['id']} ({d['length_band']}): {len(d['input'])} chars")
        existing_lines.append(json.dumps(d))
    seed_path.write_text("\n".join(existing_lines) + "\n", encoding="utf-8")
    print(f"Wrote {len(existing_lines)} cases to {seed_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
