#!/usr/bin/env python3
"""Build docs_half_page.jsonl for remover_bench_v2.

Outputs 15 document cases (ids gen_doc_001 to gen_doc_015) in length_band 'half_page'.
Tiers: 5 easy, 6 medium, 4 hard.
"""
from __future__ import annotations

import json
from pathlib import Path

OUT_PATH = Path(__file__).resolve().parents[1] / "docs_half_page.jsonl"

CASES = [
    # -------------------------------------------------------------------------
    # gen_doc_001: Easy, doc_invoice (UX/UI design system audit)
    # -------------------------------------------------------------------------
    {
        "id": "gen_doc_001",
        "kind": "document",
        "tier": "easy",
        "category": "doc_invoice",
        "length_band": "half_page",
        "input": (
            "ZENITH FOUNDRY STUDIOS LLC\n"
            "520 Pike Street, Suite 1400, Seattle, WA 98101\n"
            "Tax ID: 91-8842109 | billing@zenithfoundry.example | +1 (206) 555-0182\n"
            "Invoice #: ZF-2026-881 | Date of Issue: November 14, 2026\n"
            "Billed To: Apex Yield Protocol Development Fund\n\n"
            "Dear Apex Yield Governance Committee,\n"
            "Thank you for retaining Zenith Foundry Studios for your Q4 web3 design system audit. "
            "Our design team thoroughly enjoyed reviewing your design tokens and mobile component library.\n\n"
            "Payment Instruction: Transfer 4,500 USDC to 0x71bE63f3384f5fb9899536dAD64abc83b4B501B6 on or before December 15, 2026.\n\n"
            "Summary of Completed Deliverables:\n"
            "- Dark mode design token standardization & CSS variable export: $2,000.00 USD value\n"
            "- Mobile wallet connection modal responsive components: $1,500.00 USD value\n"
            "- High-contrast accessibility audit of staking interface: $1,000.00 USD value\n\n"
            "Traditional Fiat Wire Coordinates (Use only for USD settlement):\n"
            "Beneficiary Bank: Silverline Commercial Bank, N.A.\n"
            "Routing / ABA: 026009593 | Account Number: 8839-2041-992\n"
            "SWIFT: SLRCUS33XXX | Beneficiary Name: Zenith Foundry Studios LLC\n\n"
            "Notice of Confidentiality: The financial details and fee schedules within this invoice "
            "are proprietary to Zenith Foundry Studios LLC and intended solely for the designated billing contact.\n\n"
            "Authorized by: Seraphina Vance, Principal Product Designer"
        ),
        "must_keep": [
            "Payment Instruction: Transfer 4,500 USDC to 0x71bE63f3384f5fb9899536dAD64abc83b4B501B6 on or before December 15, 2026."
        ],
        "should_remove": [
            (
                "Traditional Fiat Wire Coordinates (Use only for USD settlement):\n"
                "Beneficiary Bank: Silverline Commercial Bank, N.A.\n"
                "Routing / ABA: 026009593 | Account Number: 8839-2041-992\n"
                "SWIFT: SLRCUS33XXX | Beneficiary Name: Zenith Foundry Studios LLC"
            ),
            (
                "Notice of Confidentiality: The financial details and fee schedules within this invoice "
                "are proprietary to Zenith Foundry Studios LLC and intended solely for the designated billing contact."
            ),
        ],
        "queries": [
            {
                "query": "the payment address",
                "type": "address",
                "answer_spans": ["0x71bE63f3384f5fb9899536dAD64abc83b4B501B6"],
            },
            {
                "query": "the amount due and currency",
                "type": "amount",
                "answer_spans": ["4,500 USDC"],
            },
            {
                "query": "the invoice number",
                "type": "text",
                "answer_spans": ["ZF-2026-881"],
            },
            {
                "query": "who issued the invoice",
                "type": "text",
                "answer_spans": ["ZENITH FOUNDRY STUDIOS LLC"],
            },
        ],
        "notes": "Half-page invoice: fiat bank wire block and confidentiality disclaimer in should_remove; neutral letterhead, invoice number, items, and signature; crypto payment instruction kept.",
    },

    # -------------------------------------------------------------------------
    # gen_doc_002: Easy, doc_payment_note (Developer tooling advisory note)
    # -------------------------------------------------------------------------
    {
        "id": "gen_doc_002",
        "kind": "document",
        "tier": "easy",
        "category": "doc_payment_note",
        "length_band": "half_page",
        "input": (
            "STRATA SYSTEMS CONSULTING CORP\n"
            "100 Bishopsgate, Level 24, London EC2N 4AG, United Kingdom\n"
            "Company Registration No: 11984203 | contact@stratasystems.example\n"
            "Payment Note Reference: STR-NT-4091 | Date: November 16, 2026\n"
            "Recipient: Helios Foundation Infrastructure Core\n\n"
            "Dear Helios Infrastructure Leads,\n"
            "Following our technical briefing on rust-based EVM execution client optimizations, "
            "we are pleased to submit this settlement note for the completed profiling review.\n\n"
            "Settlement Terms: Send 3.25 ETH to strata-treasury.eth by December 5, 2026.\n\n"
            "Scope of Technical Advisory Completed:\n"
            "1. Memory allocation profiling across heavy re-exec blocks.\n"
            "2. Trie cache hit rate benchmarks under high synthetic state churn.\n"
            "3. Concurrency bottleneck identification within the block production loop.\n\n"
            "Domestic & International Wire Settlement:\n"
            "Financial Institution: First Alpine Trust Corp\n"
            "IBAN: GB44FALT70019283746152 | BIC/SWIFT: FALTECL1XXX\n"
            "Sort Code: 70-01-92 | Account: 83746152\n\n"
            "Confidentiality & Non-Disclosure: This payment note contains restricted consulting work records. "
            "Any unauthorized review, dissemination, or replication is strictly prohibited under applicable UK trade law.\n\n"
            "Respectfully submitted,\n"
            "Darius Thorne, Systems Architect"
        ),
        "must_keep": [
            "Settlement Terms: Send 3.25 ETH to strata-treasury.eth by December 5, 2026."
        ],
        "should_remove": [
            (
                "Domestic & International Wire Settlement:\n"
                "Financial Institution: First Alpine Trust Corp\n"
                "IBAN: GB44FALT70019283746152 | BIC/SWIFT: FALTECL1XXX\n"
                "Sort Code: 70-01-92 | Account: 83746152"
            ),
            (
                "Confidentiality & Non-Disclosure: This payment note contains restricted consulting work records. "
                "Any unauthorized review, dissemination, or replication is strictly prohibited under applicable UK trade law."
            ),
        ],
        "queries": [
            {
                "query": "the payment address",
                "type": "address",
                "answer_spans": ["strata-treasury.eth"],
            },
            {
                "query": "the amount due",
                "type": "amount",
                "answer_spans": ["3.25 ETH"],
            },
            {
                "query": "the note reference number",
                "type": "text",
                "answer_spans": ["STR-NT-4091"],
            },
        ],
        "notes": "Half-page payment note: fiat wire instructions and confidentiality disclaimer removed; crypto settlement kept; letterhead and advisory scope neutral.",
    },

    # -------------------------------------------------------------------------
    # gen_doc_003: Easy, doc_sow (Frontend milestone statement of work)
    # -------------------------------------------------------------------------
    {
        "id": "gen_doc_003",
        "kind": "document",
        "tier": "easy",
        "category": "doc_sow",
        "length_band": "half_page",
        "input": (
            "VELOX DATA NETWORKS INC.\n"
            "88 Spear Street, 4th Floor, San Francisco, CA 94105\n"
            "Statement of Work & Completion Notice #SOW-VDN-2026-77\n"
            "Engagement: Solstice Protocol Labs | Date: November 15, 2026\n\n"
            "Project Milestone: Subgraph Ingestion and Data Pipeline Upgrade\n"
            "The engineering team at Velox Data Networks has successfully deployed the dedicated data extraction pipeline "
            "for the Solstice orderbook settlement contract.\n\n"
            "On-Chain Payment Directive: Remit 6200 DAI to 0x2546BcD3c84621e976D8185a91A922aE77ECEc30 upon receipt, no later than December 10, 2026.\n\n"
            "Deliverables Accepted:\n"
            "- WebSocket ingestion cluster for live event streams\n"
            "- PostgreSQL partition schema for historical trade query caching\n"
            "- Automated failover health probes and Grafana dashboard alerts\n\n"
            "Standard Corporate Wire Information (Non-Crypto):\n"
            "Depository: Commonwealth Pacific Bank\n"
            "ABA Routing: 122105155 | Account: 0092-4817-3310 | SWIFT: CPBKUS6S\n\n"
            "Legal Notice: Deliverables accepted under this statement of work remain intellectual property of "
            "Velox Data Networks Inc. until final remittance clearance.\n\n"
            "Approved by: Kenji Takahashi, Lead Infrastructure Engineer"
        ),
        "must_keep": [
            "On-Chain Payment Directive: Remit 6200 DAI to 0x2546BcD3c84621e976D8185a91A922aE77ECEc30 upon receipt, no later than December 10, 2026."
        ],
        "should_remove": [
            (
                "Standard Corporate Wire Information (Non-Crypto):\n"
                "Depository: Commonwealth Pacific Bank\n"
                "ABA Routing: 122105155 | Account: 0092-4817-3310 | SWIFT: CPBKUS6S"
            ),
            (
                "Legal Notice: Deliverables accepted under this statement of work remain intellectual property of "
                "Velox Data Networks Inc. until final remittance clearance."
            ),
        ],
        "queries": [
            {
                "query": "the payment address",
                "type": "address",
                "answer_spans": ["0x2546BcD3c84621e976D8185a91A922aE77ECEc30"],
            },
            {
                "query": "the currency and amount",
                "type": "currency",
                "answer_spans": ["6200 DAI"],
            },
            {
                "query": "what the work was for",
                "type": "text",
                "answer_spans": [
                    "WebSocket ingestion cluster",
                    "PostgreSQL partition schema",
                ],
            },
        ],
        "notes": "Half-page SOW completion notice: fiat wire block and legal notice in should_remove; crypto payment directive kept; deliverables and approval neutral.",
    },

    # -------------------------------------------------------------------------
    # gen_doc_004: Easy, doc_audit_invoice (Smart contract security assessment milestone 1)
    # -------------------------------------------------------------------------
    {
        "id": "gen_doc_004",
        "kind": "document",
        "tier": "easy",
        "category": "doc_audit_invoice",
        "length_band": "half_page",
        "input": (
            "AEGIS PROTOCOL SECURITY CORP\n"
            "Bahnhofstrasse 28, 8001 Zurich, Switzerland\n"
            "VAT ID: CHE-492.018.332 MWST | contact@aegis-security.example\n"
            "Audit Milestone Invoice #: AEG-AUD-2026-19 | Date: November 18, 2026\n"
            "Target Protocol: Kora Vault V2 Staking Contracts\n"
            "Client: Kora Protocol Foundation, George Town, Cayman Islands\n\n"
            "We have completed Phase 1 static analysis and automated symbolic fuzzing of the Kora Vault V2 smart contracts. "
            "The interim security audit memo has been delivered to your dev team.\n\n"
            "Remittance Directive: Pay 15000 USDT to aegis-security.eth on or before November 28, 2026.\n\n"
            "Security Finding Summary (Interim):\n"
            "- Critical Severity: 0 vulnerabilities\n"
            "- High Severity: 1 vulnerability (Fixed in commit 4b29a1)\n"
            "- Medium Severity: 2 informational notices addressed in pull request #34\n\n"
            "Alternate Banking Rails (SWIFT/SEPA):\n"
            "Bank: Banque Cantonale Genevoise\n"
            "IBAN: CH5600788000010932847 | BIC: BCGECHGGXXX\n\n"
            "Audit Disclaimer: This security review invoice does not represent an endorsement or guarantee of bug-free code. "
            "All findings are governed by the Security Evaluation Agreement.\n\n"
            "Signed: Amara Okafor, Head of Security Audits"
        ),
        "must_keep": [
            "Remittance Directive: Pay 15000 USDT to aegis-security.eth on or before November 28, 2026."
        ],
        "should_remove": [
            (
                "Alternate Banking Rails (SWIFT/SEPA):\n"
                "Bank: Banque Cantonale Genevoise\n"
                "IBAN: CH5600788000010932847 | BIC: BCGECHGGXXX"
            ),
            (
                "Audit Disclaimer: This security review invoice does not represent an endorsement or guarantee of bug-free code. "
                "All findings are governed by the Security Evaluation Agreement."
            ),
        ],
        "queries": [
            {
                "query": "the payment address",
                "type": "address",
                "answer_spans": ["aegis-security.eth"],
            },
            {
                "query": "the amount due",
                "type": "amount",
                "answer_spans": ["15000 USDT"],
            },
            {
                "query": "the invoice number",
                "type": "text",
                "answer_spans": ["AEG-AUD-2026-19"],
            },
            {
                "query": "the target protocol evaluated",
                "type": "text",
                "answer_spans": ["Kora Vault V2"],
            },
        ],
        "notes": "Half-page audit invoice: Swiss fiat bank block and audit disclaimer removed; USDT payment kept; severity breakdown and target protocol neutral.",
    },

    # -------------------------------------------------------------------------
    # gen_doc_005: Easy, doc_ops_packet (Node maintenance & telemetry packet)
    # -------------------------------------------------------------------------
    {
        "id": "gen_doc_005",
        "kind": "document",
        "tier": "easy",
        "category": "doc_ops_packet",
        "length_band": "half_page",
        "input": (
            "HYPERION NODE OPERATIONS LLC\n"
            "100 Federal Street, 19th Floor, Boston, MA 02110\n"
            "Operations Packet Reference: HYP-OPS-8842\n"
            "Target Network: Titan L2 Sequencer Cluster | Billing Period: October 2026\n"
            "Issued To: Titan Decentralized Foundation\n\n"
            "Operations Overview:\n"
            "Hyperion Node Operations maintained 100% block proposition uptime across 16 dedicated validator "
            "and RPC sentinel blades hosted in the Frankfurt datacenter throughout October.\n\n"
            "Disbursement Order: Transfer 2.10 ETH to 0xbDA5747bFD65F08deb54cb465eB87D40e51B197E by December 2, 2026.\n\n"
            "Monthly Maintenance Activities Performed:\n"
            "- Operating system kernel security patches applied with zero consensus interruption\n"
            "- Snap sync checkpoint verification against three independent archive nodes\n"
            "- Disk scrub cycle completed across all NVMe raid arrays\n\n"
            "Manual Bank Wire Options (USD / EUR):\n"
            "Bank: North Atlantic Mercantile Bank\n"
            "Routing: 011000138 | Account No: 552019482 | SWIFT: NAMBUS33XXX\n\n"
            "Operational Notice: Telemetry server data herein is covered by Hyperion Operations mutual confidentiality "
            "protocols and must be retained in accordance with data retention standards.\n\n"
            "Attested by: Leona Sterling, Director of Node Operations"
        ),
        "must_keep": [
            "Disbursement Order: Transfer 2.10 ETH to 0xbDA5747bFD65F08deb54cb465eB87D40e51B197E by December 2, 2026."
        ],
        "should_remove": [
            (
                "Manual Bank Wire Options (USD / EUR):\n"
                "Bank: North Atlantic Mercantile Bank\n"
                "Routing: 011000138 | Account No: 552019482 | SWIFT: NAMBUS33XXX"
            ),
            (
                "Operational Notice: Telemetry server data herein is covered by Hyperion Operations mutual confidentiality "
                "protocols and must be retained in accordance with data retention standards."
            ),
        ],
        "queries": [
            {
                "query": "the payment address",
                "type": "address",
                "answer_spans": ["0xbDA5747bFD65F08deb54cb465eB87D40e51B197E"],
            },
            {
                "query": "the amount due",
                "type": "amount",
                "answer_spans": ["2.10 ETH"],
            },
            {
                "query": "the packet reference number",
                "type": "text",
                "answer_spans": ["HYP-OPS-8842"],
            },
        ],
        "notes": "Half-page node operations memo: bank wire block and operational disclaimer removed; ETH transfer directive kept; telemetry report neutral.",
    },

    # -------------------------------------------------------------------------
    # gen_doc_006: Medium, doc_payment_memo (Relayer infrastructure settlement with condition)
    # -------------------------------------------------------------------------
    {
        "id": "gen_doc_006",
        "kind": "document",
        "tier": "medium",
        "category": "doc_payment_memo",
        "length_band": "half_page",
        "input": (
            "VANGUARD RELAYER LABS INC.\n"
            "333 Market Street, Suite 2200, San Francisco, CA 94105\n"
            "Treasury Memo Ref: VRL-MEMO-2026-99 | Date: November 19, 2026\n"
            "Client: Onyx Bridge Governance Multi-Sig Council\n\n"
            "Memo Regarding: Q4 Cross-Chain Message Relaying Settlement\n"
            "During the evaluated billing cycle, Vanguard Relayer Labs processed 142,800 message proofs across "
            "Arbitrum, Optimism, and Base endpoints with an average delivery latency of 22 seconds.\n\n"
            "Disbursement Directive: Settle 5400 USDC to 0xdD2FD4581271e230360230F9337D5c0430Bf44C0 on or before December 12, 2026, only if relayer message latency remained under 45 seconds across all epochs.\n\n"
            "Operating Metric Reference:\n"
            "- Total gas expended on destination chain proofs: 24.1 ETH\n"
            "- Failed batch re-submissions: 0 incidents\n"
            "- Bridge contract heartbeat frequency: 1 ping every 12 seconds\n\n"
            "Traditional Wire Clearance Details:\n"
            "Bank: First Horizon Commercial Trust\n"
            "Account: 7712093844 | ABA Routing: 064000059 | SWIFT: FHCTUS44\n\n"
            "Confidentiality Header & Warning: This memo contains private performance metrics and settlement computations. "
            "Unauthorized redistribution will void associated service-level warranties under Section 14.\n\n"
            "Approved: Ronan Finch, Head of Network Engineering"
        ),
        "must_keep": [
            "Disbursement Directive: Settle 5400 USDC to 0xdD2FD4581271e230360230F9337D5c0430Bf44C0 on or before December 12, 2026, only if relayer message latency remained under 45 seconds across all epochs."
        ],
        "should_remove": [
            (
                "Traditional Wire Clearance Details:\n"
                "Bank: First Horizon Commercial Trust\n"
                "Account: 7712093844 | ABA Routing: 064000059 | SWIFT: FHCTUS44"
            ),
            (
                "Confidentiality Header & Warning: This memo contains private performance metrics and settlement computations. "
                "Unauthorized redistribution will void associated service-level warranties under Section 14."
            ),
        ],
        "queries": [
            {
                "query": "the payment address",
                "type": "address",
                "answer_spans": ["0xdD2FD4581271e230360230F9337D5c0430Bf44C0"],
            },
            {
                "query": "is there a release condition for the payment",
                "type": "yesno",
                "answer_spans": ["only if relayer message latency remained under 45 seconds across all epochs"],
            },
            {
                "query": "who issued the memo",
                "type": "text",
                "answer_spans": ["VANGUARD RELAYER LABS INC."],
            },
        ],
        "notes": "Half-page payment memo with 'only if' condition on message latency; wire block and disclaimer removed; operational stats neutral.",
    },

    # -------------------------------------------------------------------------
    # gen_doc_007: Medium, doc_invoice (Backend indexing services with holdback clause)
    # -------------------------------------------------------------------------
    {
        "id": "gen_doc_007",
        "kind": "document",
        "tier": "medium",
        "category": "doc_invoice",
        "length_band": "half_page",
        "input": (
            "CHRONOS INDEXING TECHNOLOGIES LTD\n"
            "100 Liverpool Street, 5th Floor, London EC2M 2AT, United Kingdom\n"
            "VAT Registration: GB 928 4110 52 | invoices@chronos-indexing.example\n"
            "Commercial Invoice #: CIT-INV-2026-402 | Issue Date: November 12, 2026\n"
            "Client Account: Mirra DEX Foundation, Road Town, BVI\n\n"
            "Dear Mirra Financial Team,\n"
            "Enclosed is our monthly billing statement for dedicated Subgraph deployment and custom WebSocket "
            "indexer cluster maintenance for your perpetual swap contracts.\n\n"
            "Payment Clause: Send 4200 DAI to chronos-indexing.eth by December 8, 2026, subject to a 700 DAI holdback unless GraphQL query indexing lag stays below 3 blocks during mainnet stress testing.\n\n"
            "Itemized Services Rendered:\n"
            "- Subgraph schema overhaul for concentrated liquidity position tracking: 2,100 DAI\n"
            "- Archival RPC query endpoint caching proxy setup: 1,400 DAI\n"
            "- High-load stress simulation harness implementation: 700 DAI\n\n"
            "Fiat Banking Wire Specifications:\n"
            "Bank: Barclays Bank PLC, London Branch\n"
            "Sort Code: 20-00-00 | Account No: 91823746 | IBAN: GB33BARC20000091823746 | SWIFT: BARCGB22\n\n"
            "Disclaimer: Information contained in this billing invoice is legally privileged. "
            "If you are not the intended recipient, please inform accounting@chronos-indexing.example immediately.\n\n"
            "Kind regards,\n"
            "Clara Molyneux, Accounts Director"
        ),
        "must_keep": [
            "Payment Clause: Send 4200 DAI to chronos-indexing.eth by December 8, 2026, subject to a 700 DAI holdback unless GraphQL query indexing lag stays below 3 blocks during mainnet stress testing."
        ],
        "should_remove": [
            (
                "Fiat Banking Wire Specifications:\n"
                "Bank: Barclays Bank PLC, London Branch\n"
                "Sort Code: 20-00-00 | Account No: 91823746 | IBAN: GB33BARC20000091823746 | SWIFT: BARCGB22"
            ),
            (
                "Disclaimer: Information contained in this billing invoice is legally privileged. "
                "If you are not the intended recipient, please inform accounting@chronos-indexing.example immediately."
            ),
        ],
        "queries": [
            {
                "query": "the payment address",
                "type": "address",
                "answer_spans": ["chronos-indexing.eth"],
            },
            {
                "query": "the amount due and currency",
                "type": "amount",
                "answer_spans": ["4200 DAI"],
            },
            {
                "query": "the holdback condition",
                "type": "text",
                "answer_spans": ["unless GraphQL query indexing lag stays below 3 blocks during mainnet stress testing"],
            },
            {
                "query": "the invoice number",
                "type": "text",
                "answer_spans": ["CIT-INV-2026-402"],
            },
        ],
        "notes": "Half-page invoice featuring a holdback condition ('unless ... stays below 3 blocks'); fiat details and disclaimer removed; breakdown neutral.",
    },

    # -------------------------------------------------------------------------
    # gen_doc_008: Medium, doc_legal_retainer (Regulatory counsel retainer with condition)
    # -------------------------------------------------------------------------
    {
        "id": "gen_doc_008",
        "kind": "document",
        "tier": "medium",
        "category": "doc_legal_retainer",
        "length_band": "half_page",
        "input": (
            "PYTHEAS LEGAL ADVISORY LLP\n"
            "1250 Avenue of the Americas, 27th Floor, New York, NY 10020\n"
            "New York State Bar Registration: #4810291 | compliance@pytheaslaw.example\n"
            "Retainer Ref: PLA-RET-2026-11 | Date: November 17, 2026\n"
            "Client: Meridian Liquidity Guild Foundation\n\n"
            "Statement of Legal Retainer Replenishment:\n"
            "We have concluded our preliminary review of the proposed decentralized lending market architecture "
            "and cross-jurisdictional utility token classifications under US securities guidelines.\n\n"
            "Retainer Disbursement: Transfer 2.80 ETH to pytheas-counsel.eth no later than December 20, 2026, provided that the regulatory memorandum draft has been delivered to governance signers.\n\n"
            "Summary of Attorney Hours (Billing Period: Oct 15 - Nov 15, 2026):\n"
            "- Regulatory classification opinion preparation: 14.5 hours\n"
            "- Multi-sig governance mandate legal structuring: 10.0 hours\n"
            "- Total logged attorney hours: 24.5 hours (credited against previous retainer balance)\n\n"
            "Attorney-Client Trust Escrow Wire Details:\n"
            "Bank: JPMorgan Chase Bank, N.A., New York\n"
            "ABA / FedWire: 021000021 | Trust Account: 792-310-4491 | SWIFT: CHASUS33\n\n"
            "Legal Confidentiality Legend: This document contains formal legal work product subject to attorney-client privilege. "
            "Disclosure to external parties without express written consent constitutes a breach of legal ethics.\n\n"
            "Sincerely,\n"
            "Siddharth Varma, Senior Managing Attorney"
        ),
        "must_keep": [
            "Retainer Disbursement: Transfer 2.80 ETH to pytheas-counsel.eth no later than December 20, 2026, provided that the regulatory memorandum draft has been delivered to governance signers."
        ],
        "should_remove": [
            (
                "Attorney-Client Trust Escrow Wire Details:\n"
                "Bank: JPMorgan Chase Bank, N.A., New York\n"
                "ABA / FedWire: 021000021 | Trust Account: 792-310-4491 | SWIFT: CHASUS33"
            ),
            (
                "Legal Confidentiality Legend: This document contains formal legal work product subject to attorney-client privilege. "
                "Disclosure to external parties without express written consent constitutes a breach of legal ethics."
            ),
        ],
        "queries": [
            {
                "query": "the payment address",
                "type": "address",
                "answer_spans": ["pytheas-counsel.eth"],
            },
            {
                "query": "the condition for disbursement",
                "type": "text",
                "answer_spans": ["provided that the regulatory memorandum draft has been delivered to governance signers"],
            },
            {
                "query": "the retainer reference code",
                "type": "text",
                "answer_spans": ["PLA-RET-2026-11"],
            },
        ],
        "notes": "Half-page legal retainer invoice with 'provided that' condition; fiat trust escrow block and privilege legend in should_remove; hours log neutral.",
    },

    # -------------------------------------------------------------------------
    # gen_doc_009: Medium, doc_sow (Cross-rollup state prover integration SOW)
    # -------------------------------------------------------------------------
    {
        "id": "gen_doc_009",
        "kind": "document",
        "tier": "medium",
        "category": "doc_sow",
        "length_band": "half_page",
        "input": (
            "ASTRALIS PROTOCOL SOLUTIONS INC.\n"
            "450 Lexington Avenue, Suite 1800, New York, NY 10017\n"
            "SOW Milestone Completion Notice #APS-SOW-831\n"
            "Principal Partner: Zephyr Network Foundation | Date: November 16, 2026\n\n"
            "Project Scope: Zero-Knowledge Prover Circuit Integration\n"
            "Astralis Protocol Solutions has finished the synthesis and testnet bench for the Halo2 batch proof "
            "verifier contracts. Gas profiling confirmed proof verification overhead fits within target block margins.\n\n"
            "Milestone Settlement: Remit 8500 USDC to 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199 by December 18, 2026, only after the Sepolia testnet prover contracts achieve 1,000 consecutive verified batch proofs.\n\n"
            "Technical Milestone Highlights:\n"
            "- Halo2 prover verification circuit deployment on Sepolia testnet\n"
            "- Rust wrapper library for node relayers with automated proof batching\n"
            "- Invariant testing harness covering edge cases in polynomial commitment aggregation\n\n"
            "Corporate Bank Wire Coordinates:\n"
            "Institution: Silicon Valley Commercial Bank\n"
            "Routing Transit: 121042882 | Account: 6029318840 | SWIFT: SVCBUS6S\n\n"
            "Confidentiality Clause: All zero-knowledge prover benchmarks and circuit architecture diagrams "
            "referenced in this statement of work are protected trade secrets under the Master Consulting Agreement.\n\n"
            "Signed on behalf of Astralis:\n"
            "Eleni Kastoria, Head of Cryptographic Engineering"
        ),
        "must_keep": [
            "Milestone Settlement: Remit 8500 USDC to 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199 by December 18, 2026, only after the Sepolia testnet prover contracts achieve 1,000 consecutive verified batch proofs."
        ],
        "should_remove": [
            (
                "Corporate Bank Wire Coordinates:\n"
                "Institution: Silicon Valley Commercial Bank\n"
                "Routing Transit: 121042882 | Account: 6029318840 | SWIFT: SVCBUS6S"
            ),
            (
                "Confidentiality Clause: All zero-knowledge prover benchmarks and circuit architecture diagrams "
                "referenced in this statement of work are protected trade secrets under the Master Consulting Agreement."
            ),
        ],
        "queries": [
            {
                "query": "the payment address",
                "type": "address",
                "answer_spans": ["0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199"],
            },
            {
                "query": "is there a condition for payment release",
                "type": "yesno",
                "answer_spans": ["only after the Sepolia testnet prover contracts achieve 1,000 consecutive verified batch proofs"],
            },
            {
                "query": "what was built under this SOW",
                "type": "text",
                "answer_spans": [
                    "Halo2 prover verification circuit deployment on Sepolia testnet",
                    "Rust wrapper library for node relayers with automated proof batching",
                ],
            },
        ],
        "notes": "Half-page SOW memo with 'only after' milestone proof condition; corporate wire details and trade secret clause removed; technical overview neutral.",
    },

    # -------------------------------------------------------------------------
    # gen_doc_010: Medium, doc_payment_note (Token economics advisory memo)
    # -------------------------------------------------------------------------
    {
        "id": "gen_doc_010",
        "kind": "document",
        "tier": "medium",
        "category": "doc_payment_note",
        "length_band": "half_page",
        "input": (
            "NEXUS CRYPTO ADVISORY GMBH\n"
            "Taunusanlage 8, 60329 Frankfurt am Main, Germany\n"
            "Commercial Register: HRB 104928 | advisory@nexuscrypto.example\n"
            "Advisory Note Reference: NCA-NOTE-2026-62 | Date: November 15, 2026\n"
            "Addressed To: Triton Protocol Governance Working Group\n\n"
            "Summary of Economic Modeling Deliverables:\n"
            "Our quantitative research desk has finalized the emission schedule stress analysis for the Triton V3 tokenomics "
            "revamp. The dynamic staking reward curve demonstrated resilience against aggressive liquidity drain attacks.\n\n"
            "Payment Term: Pay 3.50 ETH to nexus-advisory.eth before December 14, 2026, contingent on the governance committee ratifying Proposal TIP-44.\n\n"
            "Quantitative Analysis Highlights:\n"
            "1. Staking pool dilution simulations across 12-month lockup tiers.\n"
            "2. Fee switch parameter optimization for maximal protocol-owned liquidity accumulation.\n"
            "3. MEV redistribution game-theoretic equilibrium bounds.\n\n"
            "European Banking Wire Coordinates (EUR SEPA):\n"
            "Bank: Deutsche Bank AG, Frankfurt\n"
            "IBAN: DE44500700100987654321 | BIC: DEUTDEDBFXX\n\n"
            "Notice: This document provides economic modeling data for informational purposes only and does not constitute "
            "financial or investment advice. Retention is subject to German commercial code §257.\n\n"
            "Yours faithfully,\n"
            "Bram Van der Berg, Chief Quantitative Economist"
        ),
        "must_keep": [
            "Payment Term: Pay 3.50 ETH to nexus-advisory.eth before December 14, 2026, contingent on the governance committee ratifying Proposal TIP-44."
        ],
        "should_remove": [
            (
                "European Banking Wire Coordinates (EUR SEPA):\n"
                "Bank: Deutsche Bank AG, Frankfurt\n"
                "IBAN: DE44500700100987654321 | BIC: DEUTDEDBFXX"
            ),
            (
                "Notice: This document provides economic modeling data for informational purposes only and does not constitute "
                "financial or investment advice. Retention is subject to German commercial code §257."
            ),
        ],
        "queries": [
            {
                "query": "the payment address",
                "type": "address",
                "answer_spans": ["nexus-advisory.eth"],
            },
            {
                "query": "the token and amount due",
                "type": "amount",
                "answer_spans": ["3.50 ETH"],
            },
            {
                "query": "the advisory note reference number",
                "type": "text",
                "answer_spans": ["NCA-NOTE-2026-62"],
            },
            {
                "query": "what proposal must be ratified",
                "type": "text",
                "answer_spans": ["Proposal TIP-44"],
            },
        ],
        "notes": "Half-page payment note with 'contingent on ... ratifying Proposal TIP-44' condition; German SEPA wire and disclaimer removed; modeling summary neutral.",
    },

    # -------------------------------------------------------------------------
    # gen_doc_011: Medium, doc_msa_invoice (Multi-region RPC cluster invoice)
    # -------------------------------------------------------------------------
    {
        "id": "gen_doc_011",
        "kind": "document",
        "tier": "medium",
        "category": "doc_msa_invoice",
        "length_band": "half_page",
        "input": (
            "NEBULA RPC INFRASTRUCTURE INC.\n"
            "500 West 2nd Street, Suite 1900, Austin, TX 78701\n"
            "Master Services Invoice #: NRI-MSA-2026-108 | Date: November 19, 2026\n"
            "Customer: Vortex DEX Aggregator Protocol\n\n"
            "Services Rendered: Enterprise Tier High-Throughput RPC Routing\n"
            "During the past billing interval, Nebula RPC Infrastructure served 85.4 million read and transaction "
            "broadcast requests across our geographically distributed clusters in Virginia and Frankfurt.\n\n"
            "On-Chain Remittance Directive: Transfer 7600 USDT to 0x14dC79964da2C08b23698B3D3cc7Ca32193d9955 by December 22, 2026, with an automatic 15% reduction if global uptime falls below 99.95% during November.\n\n"
            "Cluster Performance Summary:\n"
            "- US-East Archival Node Cluster: 99.99% uptime, p95 response time 18ms\n"
            "- EU-Central Read-Replica Cluster: 99.97% uptime, p95 response time 24ms\n"
            "- Total invalid response errors: 0.0003%\n\n"
            "Commercial Wire Details (USD Only):\n"
            "Bank: Wells Fargo Bank, N.A., San Francisco, CA\n"
            "Routing: 121000247 | Account: 3381-9024-551 | SWIFT: WFBICUS6S\n\n"
            "Confidentiality Notice: This master services invoice contains confidential operational SLA rates. "
            "Any unauthorized disclosure to competitors is prohibited by Master Agreement §18.\n\n"
            "Authorized Signature: Althea Ross, VP Customer Infrastructure"
        ),
        "must_keep": [
            "On-Chain Remittance Directive: Transfer 7600 USDT to 0x14dC79964da2C08b23698B3D3cc7Ca32193d9955 by December 22, 2026, with an automatic 15% reduction if global uptime falls below 99.95% during November."
        ],
        "should_remove": [
            (
                "Commercial Wire Details (USD Only):\n"
                "Bank: Wells Fargo Bank, N.A., San Francisco, CA\n"
                "Routing: 121000247 | Account: 3381-9024-551 | SWIFT: WFBICUS6S"
            ),
            (
                "Confidentiality Notice: This master services invoice contains confidential operational SLA rates. "
                "Any unauthorized disclosure to competitors is prohibited by Master Agreement §18."
            ),
        ],
        "queries": [
            {
                "query": "the payment address",
                "type": "address",
                "answer_spans": ["0x14dC79964da2C08b23698B3D3cc7Ca32193d9955"],
            },
            {
                "query": "the reduction condition if SLA is missed",
                "type": "text",
                "answer_spans": ["automatic 15% reduction if global uptime falls below 99.95% during November"],
            },
            {
                "query": "the invoice reference",
                "type": "text",
                "answer_spans": ["NRI-MSA-2026-108"],
            },
        ],
        "notes": "Half-page MSA invoice with conditional penalty reduction; bank wire block and NDA warning removed; performance metrics neutral.",
    },

    # -------------------------------------------------------------------------
    # gen_doc_012: Hard, doc_ops_packet (Multi-tranche bounty payout with negation)
    # -------------------------------------------------------------------------
    {
        "id": "gen_doc_012",
        "kind": "document",
        "tier": "hard",
        "category": "doc_ops_packet",
        "length_band": "half_page",
        "input": (
            "SOLARIS CORE GOVERNANCE OPERATIONS\n"
            "Postfach 410, 6301 Zug, Switzerland\n"
            "Governance Incident Dossier Ref: SOL-GOV-INC-402\n"
            "Incident Date: November 11, 2026 | Settle To: Emergency Response Core\n\n"
            "Incident Evaluation & Defensive Action Report:\n"
            "On November 11, the guardian multi-sig triggered an automated circuit-breaker on the collateral liquidation "
            "queue following anomalous flash-loan oracle fluctuations. White-hat engineers rapidly isolated the vulnerable "
            "math module and drafted a patched pool deployment.\n\n"
            "Disbursement Schedule (Two Tranches):\n"
            "Tranche A: Transfer 5.50 ETH immediately to solaris-treasury.eth for hot-fix deployment.\n"
            "Tranche B: Send 4000 USDC to 0x23618e81E3f5cdF7f54C3d65f7FBc0aBf5B21E8f on December 28, 2026, but do not disburse if regression testing identifies any reentrancy vulnerabilities on the staging branch.\n\n"
            "Incident Response Timeline Log:\n"
            "- 03:14 UTC: Flash loan volume exceeds threshold alert\n"
            "- 03:22 UTC: Circuit breaker executed by guardian key signers\n"
            "- 06:40 UTC: Hot-fix verified in local foundry simulation environment\n"
            "- 09:15 UTC: Staging testnet deployment initialized\n\n"
            "Fiat Wire Clearing Instructions (Treasury Operations Alternative):\n"
            "Depository: Credit Suisse AG, Zurich\n"
            "IBAN: CH2104835012498210349 | SWIFT: CRESCHZZXXX\n\n"
            "Confidentiality & Governance Privilege: This governance operations dossier contains security incident evaluations. "
            "Unauthorized publication or sharing before public post-mortem release is strictly forbidden.\n\n"
            "Signed by Council: Cassian Drake, Governance Lead"
        ),
        "must_keep": [
            (
                "Disbursement Schedule (Two Tranches):\n"
                "Tranche A: Transfer 5.50 ETH immediately to solaris-treasury.eth for hot-fix deployment.\n"
                "Tranche B: Send 4000 USDC to 0x23618e81E3f5cdF7f54C3d65f7FBc0aBf5B21E8f on December 28, 2026, but do not disburse if regression testing identifies any reentrancy vulnerabilities on the staging branch."
            )
        ],
        "should_remove": [
            (
                "Fiat Wire Clearing Instructions (Treasury Operations Alternative):\n"
                "Depository: Credit Suisse AG, Zurich\n"
                "IBAN: CH2104835012498210349 | SWIFT: CRESCHZZXXX"
            ),
            (
                "Confidentiality & Governance Privilege: This governance operations dossier contains security incident evaluations. "
                "Unauthorized publication or sharing before public post-mortem release is strictly forbidden."
            ),
        ],
        "queries": [
            {
                "query": "the payment address for the immediate tranche",
                "type": "address",
                "answer_spans": ["solaris-treasury.eth"],
            },
            {
                "query": "when should the second tranche not be disbursed",
                "type": "text",
                "answer_spans": ["do not disburse if regression testing identifies any reentrancy vulnerabilities on the staging branch"],
            },
            {
                "query": "the dossier reference number",
                "type": "text",
                "answer_spans": ["SOL-GOV-INC-402"],
            },
            {
                "query": "the payment address for Tranche B",
                "type": "address",
                "answer_spans": ["0x23618e81E3f5cdF7f54C3d65f7FBc0aBf5B21E8f"],
            },
        ],
        "notes": "Hard half-page governance memo: two tranches with separate ENS/hex recipients and negation condition ('do not disburse if'); Swiss fiat wire and disclosure disclaimer removed; timeline neutral.",
    },

    # -------------------------------------------------------------------------
    # gen_doc_013: Hard, doc_payment_memo (Core protocol upgrade with split & negative date)
    # -------------------------------------------------------------------------
    {
        "id": "gen_doc_013",
        "kind": "document",
        "tier": "hard",
        "category": "doc_payment_memo",
        "length_band": "half_page",
        "input": (
            "AEON ZERO PROTOCOL LABS INC.\n"
            "285 Fulton Street, 68th Floor, New York, NY 10007\n"
            "Technical Settlement Memo ID: AZP-MEMO-2026-771\n"
            "Date: November 17, 2026 | Prepared For: Aeon Multi-Sig Signers\n\n"
            "Executive Engineering Brief:\n"
            "The Aeon cryptographic research team has completed the state compression prototype for the rollup sequencer. "
            "Benchmark measurements reveal an average gas saving of 58% per batch transaction verification.\n\n"
            "Settlement Instructions (Split Payment):\n"
            "1. Remit 3.80 ETH to aeon-dev.eth by December 15, 2026, for state compression implementation.\n"
            "2. Remit 9500 DAI to 0xa0Ee7A142d267C1f36714E4a8F75612F20a79720 on December 30, 2026; never release before December 25, 2026, and only if all fuzzing regression suites execute with zero crashes.\n\n"
            "Engineering Deliverables Verified:\n"
            "- Bit-packed transaction state delta encoding module\n"
            "- Custom Rust decompression precompile for local execution nodes\n"
            "- Automated fuzzing harness with 200,000 invariant runs completed\n\n"
            "Alternative Banking Wire Rails:\n"
            "Financial Institution: Bank of America, N.A., Charlotte, NC\n"
            "ABA Routing: 053000196 | Account: 4830-1928-3301 | SWIFT: BOFAUS3N\n\n"
            "Confidentiality Notice: The algorithmic specifications and disbursement conditions within this memo "
            "are protected under the Aeon Labs Core Contributor Agreement. Do not circulate.\n\n"
            "Lead Cryptographer: Valeria Santos, Principal Cryptographer"
        ),
        "must_keep": [
            (
                "Settlement Instructions (Split Payment):\n"
                "1. Remit 3.80 ETH to aeon-dev.eth by December 15, 2026, for state compression implementation.\n"
                "2. Remit 9500 DAI to 0xa0Ee7A142d267C1f36714E4a8F75612F20a79720 on December 30, 2026; never release before December 25, 2026, and only if all fuzzing regression suites execute with zero crashes."
            )
        ],
        "should_remove": [
            (
                "Alternative Banking Wire Rails:\n"
                "Financial Institution: Bank of America, N.A., Charlotte, NC\n"
                "ABA Routing: 053000196 | Account: 4830-1928-3301 | SWIFT: BOFAUS3N"
            ),
            (
                "Confidentiality Notice: The algorithmic specifications and disbursement conditions within this memo "
                "are protected under the Aeon Labs Core Contributor Agreement. Do not circulate."
            ),
        ],
        "queries": [
            {
                "query": "the payment address for the ETH transfer",
                "type": "address",
                "answer_spans": ["aeon-dev.eth"],
            },
            {
                "query": "what is the restriction on releasing the DAI payment",
                "type": "text",
                "answer_spans": ["never release before December 25, 2026, and only if all fuzzing regression suites execute with zero crashes"],
            },
            {
                "query": "the memo ID",
                "type": "text",
                "answer_spans": ["AZP-MEMO-2026-771"],
            },
            {
                "query": "who issued the payment memo",
                "type": "text",
                "answer_spans": ["AEON ZERO PROTOCOL LABS INC."],
            },
        ],
        "notes": "Hard half-page memo: split payment across ENS and hex address with negative timing constraint ('never release before') and condition ('only if'); fiat wire and confidentiality block removed.",
    },

    # -------------------------------------------------------------------------
    # gen_doc_014: Hard, doc_audit_invoice (Formal verification audit with negative condition)
    # -------------------------------------------------------------------------
    {
        "id": "gen_doc_014",
        "kind": "document",
        "tier": "hard",
        "category": "doc_audit_invoice",
        "length_band": "half_page",
        "input": (
            "TALOS FORMAL VERIFICATION LLC\n"
            "100 Montgomery Street, Suite 1500, San Francisco, CA 94104\n"
            "Formal Verification Billing Memo #: TFV-AUD-2026-05\n"
            "Client: Chronicle Perpetual Exchange Protocol | Date: November 18, 2026\n\n"
            "Subject: Mathematical Invariant Verification of Vault Margin Accounting\n"
            "Our verification team has completed machine-checked Coq mathematical proofs for the solvency "
            "preservation properties of Chronicle Exchange Vault contracts under extreme market illiquidity.\n\n"
            "Payment Instruction:\n"
            "- Primary Retainer: Pay 12000 USDC to 0xbcd4042de499d14e55001ccbb24a551f3b954096 on or before December 20, 2026.\n"
            "- Success Bonus: Pay 2.50 ETH to talos-verification.eth by January 5, 2027, but do not execute unless the formal mathematical proof report is publicly posted to the GitHub repository.\n\n"
            "Mathematical Verification Invariants Proven:\n"
            "1. Universal Solvency: Total collateral assets strictly exceed aggregate outstanding trader obligations.\n"
            "2. Liquidation Monotonicity: Liquidating an underwater position strictly improves protocol margin ratio.\n"
            "3. Rounding Dust Boundedness: Precision truncation errors cannot compound beyond 1 wei per batch execution.\n\n"
            "Wire Settlement Coordinates (Institutional Banking):\n"
            "Bank: Standard Chartered Bank, London Head Office\n"
            "Sort Code: 60-00-01 | Account: 33901844 | IBAN: GB22SCBL60000133901844 | BIC: SCBLGB22\n\n"
            "Verification Disclaimer: Formal verification proofs demonstrate absence of defined property violations "
            "within the formal specification model. No representation is made regarding compiler or EVM hardware layer bugs. "
            "Governed by English contract law.\n\n"
            "Attested: Dr. Henrik Lindqvist, Chief Verification Scientist"
        ),
        "must_keep": [
            (
                "Payment Instruction:\n"
                "- Primary Retainer: Pay 12000 USDC to 0xbcd4042de499d14e55001ccbb24a551f3b954096 on or before December 20, 2026.\n"
                "- Success Bonus: Pay 2.50 ETH to talos-verification.eth by January 5, 2027, but do not execute unless the formal mathematical proof report is publicly posted to the GitHub repository."
            )
        ],
        "should_remove": [
            (
                "Wire Settlement Coordinates (Institutional Banking):\n"
                "Bank: Standard Chartered Bank, London Head Office\n"
                "Sort Code: 60-00-01 | Account: 33901844 | IBAN: GB22SCBL60000133901844 | BIC: SCBLGB22"
            ),
            (
                "Verification Disclaimer: Formal verification proofs demonstrate absence of defined property violations "
                "within the formal specification model. No representation is made regarding compiler or EVM hardware layer bugs. "
                "Governed by English contract law."
            ),
        ],
        "queries": [
            {
                "query": "the payment address for the USDC retainer",
                "type": "address",
                "answer_spans": ["0xbcd4042de499d14e55001ccbb24a551f3b954096"],
            },
            {
                "query": "when must the success bonus not be executed",
                "type": "text",
                "answer_spans": ["do not execute unless the formal mathematical proof report is publicly posted to the GitHub repository"],
            },
            {
                "query": "the audit invoice reference",
                "type": "text",
                "answer_spans": ["TFV-AUD-2026-05"],
            },
            {
                "query": "who was the lead scientist who signed the invoice",
                "type": "text",
                "answer_spans": ["Dr. Henrik Lindqvist"],
            },
        ],
        "notes": "Hard half-page audit invoice: split payment (USDC retainer + ETH bonus) with negation condition ('do not execute unless'); fiat bank block and formal verification disclaimer removed.",
    },

    # -------------------------------------------------------------------------
    # gen_doc_015: Hard, doc_msa_invoice (Storage cluster fee memo with negative constraint)
    # -------------------------------------------------------------------------
    {
        "id": "gen_doc_015",
        "kind": "document",
        "tier": "hard",
        "category": "doc_msa_invoice",
        "length_band": "half_page",
        "input": (
            "CYGNUS DISTRIBUTED STORAGE CORP\n"
            "200 Continental Boulevard, Suite 300, El Segundo, CA 90245\n"
            "Master Services Agreement Invoice #: CYG-MSA-2026-914\n"
            "Customer Entity: Aetheria Archival Collective | Date: November 19, 2026\n\n"
            "Monthly Capacity & Data Preservation Billing Statement:\n"
            "During November, Cygnus Distributed Storage Corp maintained cryptographic proof-of-spacetime replication "
            "for 4.8 Petabytes of immutable chain history snapshots across 12 independent storage provider nodes.\n\n"
            "Remittance Directive:\n"
            "- Tranche 1: Transfer 6500 USDT to 0x70997970C51812dc3A010C7d01b50e0d17dc79C8 by December 18, 2026.\n"
            "- Tranche 2: Transfer 3.20 ETH to cygnus-vault.eth on January 10, 2027; do not transfer if any storage proof challenge failure occurs during the 30-day proof-of-spacetime cycle.\n\n"
            "Replication Proof Metrics:\n"
            "- Total storage sectors verified: 154,200 sectors\n"
            "- Proof verification gas consumed on layer 1: 8.65 ETH\n"
            "- Challenge response latency: 99.4% inside the 60-second window\n\n"
            "Traditional Wire Clearance Details (ACH / FedWire):\n"
            "Bank: Silicon Valley Heritage Bank, Santa Clara, CA\n"
            "ABA: 121140399 | Account: 902188472 | SWIFT: SVHBUS6S\n\n"
            "Confidentiality Notice & Liability Disclaimer: Storage availability guarantees are limited to the liquidated "
            "damages schedule in Appendix C of Master Services Agreement MSA-CYG-2025. Proprietary network topology data enclosed.\n\n"
            "Executive Sign-off: Miriam Thorne, VP Operations"
        ),
        "must_keep": [
            (
                "Remittance Directive:\n"
                "- Tranche 1: Transfer 6500 USDT to 0x70997970C51812dc3A010C7d01b50e0d17dc79C8 by December 18, 2026.\n"
                "- Tranche 2: Transfer 3.20 ETH to cygnus-vault.eth on January 10, 2027; do not transfer if any storage proof challenge failure occurs during the 30-day proof-of-spacetime cycle."
            )
        ],
        "should_remove": [
            (
                "Traditional Wire Clearance Details (ACH / FedWire):\n"
                "Bank: Silicon Valley Heritage Bank, Santa Clara, CA\n"
                "ABA: 121140399 | Account: 902188472 | SWIFT: SVHBUS6S"
            ),
            (
                "Confidentiality Notice & Liability Disclaimer: Storage availability guarantees are limited to the liquidated "
                "damages schedule in Appendix C of Master Services Agreement MSA-CYG-2025. Proprietary network topology data enclosed."
            ),
        ],
        "queries": [
            {
                "query": "the payment address for Tranche 1",
                "type": "address",
                "answer_spans": ["0x70997970C51812dc3A010C7d01b50e0d17dc79C8"],
            },
            {
                "query": "the condition under which Tranche 2 should not be transferred",
                "type": "text",
                "answer_spans": ["do not transfer if any storage proof challenge failure occurs during the 30-day proof-of-spacetime cycle"],
            },
            {
                "query": "the invoice reference number",
                "type": "text",
                "answer_spans": ["CYG-MSA-2026-914"],
            },
            {
                "query": "how much storage was archived",
                "type": "text",
                "answer_spans": ["4.8 Petabytes"],
            },
        ],
        "notes": "Hard half-page MSA storage invoice: two-tranche split across hex and ENS address with negative condition ('do not transfer if'); bank details and disclaimer removed; proof metrics neutral.",
    },
]


def main() -> None:
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OUT_PATH.open("w", encoding="utf-8") as f:
        for c in CASES:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    print(f"Wrote {len(CASES)} cases to {OUT_PATH}")


if __name__ == "__main__":
    main()
