"""
Builder script for Remover Benchmark v2 - Documents 2_pages band.
Generates 15 documents: gen_doc_016 to gen_doc_030.
Tiers: 4 easy, 6 medium, 5 hard.
Band: 2_pages (3,500 to 10,500 characters each).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

# Verification of forbidden words
FORBIDDEN_RE = re.compile(r"\b(?:sim|simulated|estimated)\b", re.IGNORECASE)

def create_cases() -> list[dict]:
    cases = []

    # =========================================================================
    # gen_doc_016 | easy | doc_invoice
    # =========================================================================
    doc_16_body = """AETHERIS PROTOCOL ARCHITECTURE LABS LLC
1209 Orange Street, Wilmington, DE 19801 | US Corporate Entity #7401928
Project Invoice & Milestone Billing Statement
Invoice Identifier: AAL-2026-441
Billing Cycle: November 1, 2026 - November 30, 2026
Counterparty: Horizon Liquidity Foundation, Operations Committee

1. Executive Summary & Sprint Milestones
During the November engineering sprint, Aetheris Labs completed formal specification work, state machine reviews, and algorithmic optimization for the Cross-Rollup Liquidity Router contract suite. Our team conducted eight structured technical workshops with the core development engineers, focusing on asynchronous settlement edge conditions, reentrancy guards around flash mint callbacks, and deterministic fee calculation logic. All deliverables have satisfied the milestone acceptance criteria established under the Master Services Agreement.

2. Detailed Engineering Activity Breakdown
- Task AAL-401 (State Machine Invariant Mapping):
  Modeled transition state invariants across the primary liquidity hub contract. Formally proved that internal accounting balances always commit prior to external token transfer dispatches, eliminating transient synchronization vulnerabilities.
- Task AAL-402 (Gas Optimization & Calldata Encoding):
  Refactored batch-settlement structs into packed word representations. Reduced per-hop execution overhead by an average of 4,800 gas across standard two-leg swap paths through direct assembly bitwise masks.
- Task AAL-403 (Cross-Chain Messaging Adapter Interface):
  Drafted abstract messaging interface specifications compatible with LayerZero V2 and CCIP cross-chain bridges. Standardized payload verification signatures and replay protection nonces across all targeted layer-2 rollups.
- Task AAL-404 (Test Coverage & Property-Based Harnesses):
  Authored 42 property-based invariant test suites running 50,000 runs each. Identified and patched one minor arithmetic rounding discrepancy in fractional fee distribution.
- Task AAL-405 (Formal Model of Asynchronous Settlement):
  Constructed symbolic execution proofs verifying that cross-chain refund paths guarantee capital preservation even when the destination message bus experiences temporary finality halts.

3. Cross-Chain Relayer Topology & Fallback Semantics
The liquidity router architecture incorporates redundant relayer nodes deployed across three geographically isolated cloud zones (Northern Virginia, Frankfurt, and Tokyo). In the event of primary message delivery delays exceeding 180 seconds, secondary guardian relayers automatically submit proof-of-delay transactions that unlock escrowed liquidity on the origin chain. This fallback path was validated across 12,000 automated fuzzing cycles without encountering stranded liquidity locks or non-deterministic state branches.

4. Quantitative Gas Profiling & Performance Metrics
- Two-Hop Swap Gas Overhead: 112,400 gas (down from baseline 138,200 gas)
- Batch Settlement Calldata Overhead: 340 bytes per routing batch (down from 580 bytes)
- Invariant Test Run Total: 2,100,000 successful state transitions evaluated with zero failures
- Fuzzing Branch Coverage: 98.4% across all core router smart contracts
- Relayer Failover Latency: 42 seconds under network partition conditions

5. Professional Hours & Billing Summary
Lead Cryptographic Engineer (Dr. Elena Rostova): 44.0 hours at 125 USDC/hr = 5,500 USDC
Senior Smart Contract Architect (Marcus Vance): 24.0 hours at 125 USDC/hr = 3,000 USDC
Total Professional Services Due: 8,500 USDC

On-Chain Payment Settlement:
Payee: Aetheris Protocol Architecture Labs LLC
Remit 8,500 USDC to 0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed on or before December 15, 2026.

Fiat Wire Settlement Alternative:
Bank: First Horizon Commercial Bank | Routing: 064000048 | Account: 8820194821 | SWIFT: FHORUS44XXX

6. Administrative & Delivery Notes
Deliverable commit artifacts and technical markdown specifications have been pushed to the private repository at branch release/v2.1-router-spec. All cryptographic hash digests for the architecture documentation have been logged to the shared registry. Please coordinate with Dr. Elena Rostova for any questions regarding state transition proofs.

Legal Notice & Confidentiality: This invoice and the attached project deliverables contain proprietary intellectual property of Aetheris Labs. Reproduction or unauthorized forwarding without prior written consent is strictly prohibited.
Authorized Signing Officer: /s/ Dr. Elena Rostova, Managing Principal, Aetheris Protocol Architecture Labs LLC"""

    case_16 = {
        "id": "gen_doc_016",
        "kind": "document",
        "tier": "easy",
        "category": "doc_invoice",
        "length_band": "2_pages",
        "input": doc_16_body,
        "must_keep": [
            "On-Chain Payment Settlement:\nPayee: Aetheris Protocol Architecture Labs LLC\nRemit 8,500 USDC to 0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed on or before December 15, 2026."
        ],
        "should_remove": [
            "Fiat Wire Settlement Alternative:\nBank: First Horizon Commercial Bank | Routing: 064000048 | Account: 8820194821 | SWIFT: FHORUS44XXX",
            "Legal Notice & Confidentiality: This invoice and the attached project deliverables contain proprietary intellectual property of Aetheris Labs. Reproduction or unauthorized forwarding without prior written consent is strictly prohibited."
        ],
        "queries": [
            {
                "query": "the payment address",
                "type": "address",
                "answer_spans": ["0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed"]
            },
            {
                "query": "the amount due and currency",
                "type": "amount",
                "answer_spans": ["8,500 USDC"]
            },
            {
                "query": "the invoice number",
                "type": "text",
                "answer_spans": ["AAL-2026-441"]
            }
        ],
        "notes": "Easy single-payee USDC invoice; fiat bank coordinates and legal disclaimer in should_remove; crypto payment instruction in must_keep."
    }
    cases.append(case_16)

    # =========================================================================
    # gen_doc_017 | easy | doc_payment_note
    # =========================================================================
    doc_17_body = """CAELUM CRYPTOGRAPHIC SYSTEMS LTD.
14 Appold Street, Broadgate Quarter, London EC2A 2NB, United Kingdom
Company Registration No: 12894104 | VAT: GB 384 9201 55
Technical Consultation Statement & Payment Note
Reference: CCS-LON-9082
Date of Issue: November 24, 2026
Client Reference: Kestrel Rollup Foundation, Scalability Working Group

Cryptocurrency Settlement Instructions:
Payee: Caelum Cryptographic Systems Ltd. (caelum-circuits.eth)
Transfer 3.75 ETH to 0xfB6916095ca1df60bB79Ce92cE3Ea74c37c5d359 on or before December 18, 2026.

UK Clearing & International Wire Coordinates (Do Not Use for Crypto Transfers):
Barclays Bank UK PLC | Sort Code: 20-00-00 | Account No: 73920184 | IBAN: GB31BARC20000073920184 | BIC: BARCGB22

1. Scope of Work & Milestone Review:
During the four-week engagement ending November 20, 2026, Caelum Cryptographic Systems was retained to evaluate prover efficiency, memory allocation profiles, and zero-knowledge circuit constraint counts for the Kestrel State Verifier contract suite. Our team conducted rigorous benchmarking and algorithmic refactoring to reduce the resource footprint of recursive proof composition across rollup execution batches.

2. Milestone Summary & Technical Accomplishments:
- Plonk Arithmetization Optimization:
  Reviewed the recursive verifier SNARK circuit containing 1,048,576 gates. Identified two redundant lookup arguments in the range-check subroutines, reducing total constraint count by approximately 11.4%.
- GPU Prover Acceleration Benchmarks:
  Conducted comparative prover runs on dual NVIDIA RTX 4090 workstations running the ICICLE CUDA framework versus standard x86 CPU prover binaries. Proof generation latency was reduced from 42.6 seconds to 4.8 seconds per batch proof.
- Memory Allocation & Buffer Tuning:
  Discovered peak heap consumption spikes exceeding 32 GB during witness generation. Re-implemented multithreaded FFT buffers using memory-mapped I/O files, lowering RAM requirements to 14.2 GB under maximum load.
- On-Chain Verifier Gas Consumption:
  Evaluated the pairings precompile invocation gas costs on Ethereum mainnet. The optimized pairing check logic consumed 218,400 gas compared to 284,000 gas in the baseline deployment.
- Custom Gate Synthesis:
  Authored specialized custom gate logic for elliptic curve point addition on the BN254 curve, saving 34 constraints per recursive group operation.

3. Recursive Proof Composition & Batch Verification Pipeline:
The Kestrel rollup aggregates 256 individual block proofs into a single top-level recursive verification proof before submitting to the layer-1 bridge. Our technical analysis demonstrated that implementing Halo2-style accumulation schemes alongside Plonk lookup arguments yields superior prover throughput without bloating on-chain verification costs. The recursive aggregation tree depth was optimized to four tiers, ensuring that prover witness generation tasks can be distributed over a cluster of worker nodes with minimal network synchronization overhead.

4. Detailed Benchmarking Results:
- Circuit Synthesis Duration: 8.4 seconds (down from 14.1 seconds)
- Prover Memory Peak: 14.2 GB (down from 32.8 GB)
- Proof Size: 768 bytes fixed size (groth16 wrapping layer)
- Verifier Execution Cost: 218,400 gas on Ethereum L1
- Batch Verification Latency: 4.8 seconds on dual RTX 4090 GPU nodes

5. Fee Schedule & Professional Services:
- Senior Cryptographer Retainer (Julian Thorn): 30.0 hours
- ZK Circuit Optimization Specialist (Clara Oswald): 25.0 hours
Total Fixed Fee for Consultation: 3.75 ETH

6. Administrative Confirmation:
Source repositories and benchmark scripts have been committed to the client-controlled repository at tag v0.9.4-prover-opt. For technical follow-up questions regarding the recursive proof composition, please direct correspondence to julian.thorn@caelumcrypto.example.

Privilege & Non-Disclosure Notice: The technical findings and performance metrics detailed herein are strictly confidential under Schedule 4 of the Research Partnership Agreement.
Signatory: Julian Thorn, Director of Cryptographic Research, Caelum Cryptographic Systems Ltd."""

    case_17 = {
        "id": "gen_doc_017",
        "kind": "document",
        "tier": "easy",
        "category": "doc_payment_note",
        "length_band": "2_pages",
        "input": doc_17_body,
        "must_keep": [
            "Cryptocurrency Settlement Instructions:\nPayee: Caelum Cryptographic Systems Ltd. (caelum-circuits.eth)\nTransfer 3.75 ETH to 0xfB6916095ca1df60bB79Ce92cE3Ea74c37c5d359 on or before December 18, 2026."
        ],
        "should_remove": [
            "UK Clearing & International Wire Coordinates (Do Not Use for Crypto Transfers):\nBarclays Bank UK PLC | Sort Code: 20-00-00 | Account No: 73920184 | IBAN: GB31BARC20000073920184 | BIC: BARCGB22",
            "Privilege & Non-Disclosure Notice: The technical findings and performance metrics detailed herein are strictly confidential under Schedule 4 of the Research Partnership Agreement."
        ],
        "queries": [
            {
                "query": "the payment address",
                "type": "address",
                "answer_spans": ["0xfB6916095ca1df60bB79Ce92cE3Ea74c37c5d359"]
            },
            {
                "query": "the ENS name of the payee",
                "type": "address",
                "answer_spans": ["caelum-circuits.eth"]
            },
            {
                "query": "the statement reference number",
                "type": "text",
                "answer_spans": ["CCS-LON-9082"]
            }
        ],
        "notes": "Easy ETH payment note; crypto payment block kept; bank wire and non-disclosure notice removed; reference number queried."
    }
    cases.append(case_17)

    # =========================================================================
    # gen_doc_018 | easy | doc_sow
    # =========================================================================
    doc_18_body = """SOLSTICE FRONTEND ENGINEERING COLLECTIVE
1600 Wynkoop Street, Suite 300, Denver, CO 80202
Statement of Work & Milestone Completion Invoice
Contract Code: SFE-M3-11
Invoice Issue Date: November 26, 2026
Client Organization: Helios Decentralized Exchange DAO

1. Project Narrative & Milestone 3 Scope:
This formal statement marks the complete delivery and acceptance of Milestone 3 (DApp Interface Modernization and Viem/Wagmi Migration). Solstice Collective has completed all interface deliverables specified under the Master Services Agreement, including full accessibility compliance and performance optimization across mobile and desktop viewports. The upgraded frontend improves transaction reliability, reduces provider connection drops, and delivers an intuitive user experience for cross-chain liquidity providers.

2. Overview of Delivered Technical Workstreams:
- Workstream A (Wallet Connection & Modal Redesign):
  Replaced outdated legacy web3 connection libraries with an updated Wagmi V2 and AppKit connector workflow. Implemented full support for EIP-6963 multi-injected provider discovery, resolving provider collisions across browser extensions.
- Workstream B (Transaction Lifecycle & Fee Modal):
  Designed and integrated a real-time transaction confirmation modal with dynamic EIP-1559 base fee and priority fee calculation fetched directly from the local node websocket feed. Added clear error decoding for common revert reasons.
- Workstream C (Multi-Chain Network Switching):
  Implemented seamless cross-chain network switching between Arbitrum One, Optimism Mainnet, and Base. Built optimistic UI updates with automatic rollback handling if the user rejects a chain switch prompt.
- Workstream D (Automated QA & Playwright Suite):
  Wrote 58 automated Playwright user-flow test suites validating swap execution, slippage tolerance settings, token approval allowances, and custom RPC endpoint configuration.
- Workstream E (Accessibility Conformance & Mobile Layout):
  Refactored all interactive modals to comply with WCAG 2.1 AA accessibility guidelines, adding keyboard tab indexing, ARIA role annotations, and high-contrast color scheme support.

3. Frontend Architecture & State Management:
The client application was restructured around Zustand stores and TanStack Query caching pipelines to eliminate redundant network fetches. Contract reads are now batch-multicall multiplexed through Viem, reducing JSON-RPC request volume by 68% during initial application load. Websocket subscriptions handle real-time block header updates, ensuring token exchange quotes automatically reflect dynamic on-chain liquidity depth without requiring manual page refreshes.

4. Testing & Performance Metrics:
- Lighthouse Performance Score: 96 / 100 on desktop, 91 / 100 on mobile
- Largest Contentful Paint (LCP): 1.15 seconds
- End-to-End Automated Test Pass Rate: 100% across Chromium, Firefox, and WebKit engines
- Bundle Size Reduction: 42% decrease in main vendor chunk weight
- Cumulative Layout Shift (CLS): 0.02 across all tested screen resolutions

5. Billing Summary for Milestone 3:
Component A: Wagmi V2 Provider & Wallet Migration — 2,400 DAI
Component B: Swap Modal & Slippage UI Redesign — 1,800 DAI
Component C: Multi-Chain Network State Management — 1,200 DAI
Component D: Automated Playwright Test Suite & QA — 800 DAI
Total Compensation Due: 6,200 DAI

Milestone 3 Remittance Order:
Payee: Solstice Frontend Engineering Collective
Send 6,200 DAI to 0xdbF03B407c01E7cD3CBea99509d93f8DDDC8C6FB on or before December 22, 2026.

Domestic ACH & Wire Transfer Details:
Bank: Colorado Mountain Bank NA | ABA Routing: 102000076 | Account: 5549102847

6. Delivery Confirmation:
Figma design system files and component storybooks have been published to the shared workspace. Code pull requests #142 through #149 have been merged into the staging branch following team approval.

Standard Legal Disclaimer: UI designs, brand vector assets, and TypeScript integration harnesses remain intellectual property of client upon full payment receipt.
Authorized Collective Representative: /s/ Maya Lin, Engineering Lead, Solstice Frontend Engineering Collective"""

    case_18 = {
        "id": "gen_doc_018",
        "kind": "document",
        "tier": "easy",
        "category": "doc_sow",
        "length_band": "2_pages",
        "input": doc_18_body,
        "must_keep": [
            "Milestone 3 Remittance Order:\nPayee: Solstice Frontend Engineering Collective\nSend 6,200 DAI to 0xdbF03B407c01E7cD3CBea99509d93f8DDDC8C6FB on or before December 22, 2026."
        ],
        "should_remove": [
            "Domestic ACH & Wire Transfer Details:\nBank: Colorado Mountain Bank NA | ABA Routing: 102000076 | Account: 5549102847",
            "Standard Legal Disclaimer: UI designs, brand vector assets, and TypeScript integration harnesses remain intellectual property of client upon full payment receipt."
        ],
        "queries": [
            {
                "query": "the payment address",
                "type": "address",
                "answer_spans": ["0xdbF03B407c01E7cD3CBea99509d93f8DDDC8C6FB"]
            },
            {
                "query": "the amount due",
                "type": "amount",
                "answer_spans": ["6,200 DAI"]
            },
            {
                "query": "the milestone identifier",
                "type": "text",
                "answer_spans": ["SFE-M3-11"]
            }
        ],
        "notes": "Easy SOW milestone invoice; DAI payment to 40-hex address; fiat wire block and standard legal disclaimer in should_remove."
    }
    cases.append(case_18)

    # =========================================================================
    # gen_doc_019 | easy | doc_service_billing
    # =========================================================================
    doc_19_body = """ZEPHYR NODE HOSTING & TELEMETRY GMBH
Mainzer Landstrasse 180, 60327 Frankfurt am Main, Germany
Handelsregister: HRB 109822 | USt-IdNr: DE 319 840 223
Dedicated RPC Cluster Infrastructure Billing Statement
Statement Number: ZNH-2026-Q4-09
Date of Dispatch: November 28, 2026
Client Account: Vulcan Bridge Protocol Foundation

1. Monthly Infrastructure Service Summary:
This billing statement covers dedicated bare-metal validator hosting, archive node maintenance, and high-performance RPC endpoint provisioning for the billing period of October 15, 2026 through November 15, 2026. All services were provisioned in accordance with the enterprise hosting agreement executed between Zephyr Node Hosting and Vulcan Bridge Protocol Foundation.

2. Cluster Infrastructure Deployment Architecture:
- Primary Execution Nodes: 4x AMD EPYC 9354 (32 cores, 128 GB DDR5, 4x 3.84 TB NVMe PCIe 4.0 in RAID-10) running Reth v1.1.0 client.
- Consensus Beacon Nodes: 4x Dedicated Lighthouse instances synchronized to Ethereum mainnet with redundant fallback peers.
- Geographically Distributed RPC Proxy: 2x HAProxy load balancers in Frankfurt and Helsinki with TLS termination and automated DDoS mitigation.
- Uptime SLA Verification: 99.991% availability recorded across all endpoints during the 30-day billing period, with zero unannounced outage incidents.
- Continuous Snapshot Pipeline: Automated daily ZFS snapshots replicating 4.2 Terabytes of compressed state data to cold storage in Stockholm.

3. Network Peering Topology & Hardware Specifications:
Each bare-metal blade is equipped with redundant Hot-Swap 800W platinum power supplies and enterprise hardware monitoring sensors linked to our central network operations center in Frankfurt. Internal synchronization across nodes utilizes dedicated PTP IEEE-1588 time stamping hardware to maintain clock drift within 50 nanoseconds, eliminating block proposal timing variance. Peering interconnects via DE-CIX and FICIX exchange fabrics guarantee sub-5ms round-trip latency to Tier-1 European transit carriers.

4. Monthly Operational & Telemetry Metrics:
- Total JSON-RPC Requests Processed: 412,890,240 calls
- Average Response Latency: 14.2 milliseconds across all read methods
- Egress Bandwidth Transferred: 18.6 Terabytes egress
- Peak Throughput Observed: 9,840 requests per second during the flash settlement event on November 4
- Error Rate (HTTP 5xx): 0.0004% of total traffic

5. Itemized Service Charges:
1. Bare-Metal Cluster Lease (4 Dedicated Nodes): 2,400 USDT
2. Redundant 10 Gbps Uplink & DDoS Filtering: 900 USDT
3. Automated Continuous Snapshot Archival: 500 USDT
4. Dedicated 24/7 DevOps On-Call Support: 300 USDT
Total Balance Outstanding: 4,100 USDT

On-Chain Invoice Settlement:
Payee: Zephyr Node Hosting & Telemetry GmbH
Disburse 4,100 USDT to zephyr-infra.eth (0xD1220A0cf47c7B9Be7A2E6BA89F429762e7b9aDb) no later than December 20, 2026.

SEPA & International Bank Details (EUR Invoicing Only):
Deutsche Bank AG | IBAN: DE42500700100982347100 | BIC: DEUTDEDBFXX

6. Telemetry & Support Details:
Prometheus endpoints and Grafana dashboards remain accessible via your organization's dedicated WireGuard VPN tunnel. Inquiries regarding capacity upgrades for Q1 2027 should be directed to devops@zephyrnode.example.

Confidentiality & Data Protection: Infrastructure topology diagrams and peering IP configurations contained in this invoice are classified as internal confidential data.
Signed on behalf of Zephyr Node Hosting & Telemetry GmbH:
Lukas Weber, Head of Infrastructure Engineering"""

    case_19 = {
        "id": "gen_doc_019",
        "kind": "document",
        "tier": "easy",
        "category": "doc_service_billing",
        "length_band": "2_pages",
        "input": doc_19_body,
        "must_keep": [
            "On-Chain Invoice Settlement:\nPayee: Zephyr Node Hosting & Telemetry GmbH\nDisburse 4,100 USDT to zephyr-infra.eth (0xD1220A0cf47c7B9Be7A2E6BA89F429762e7b9aDb) no later than December 20, 2026."
        ],
        "should_remove": [
            "SEPA & International Bank Details (EUR Invoicing Only):\nDeutsche Bank AG | IBAN: DE42500700100982347100 | BIC: DEUTDEDBFXX",
            "Confidentiality & Data Protection: Infrastructure topology diagrams and peering IP configurations contained in this invoice are classified as internal confidential data."
        ],
        "queries": [
            {
                "query": "the payment address",
                "type": "address",
                "answer_spans": ["0xD1220A0cf47c7B9Be7A2E6BA89F429762e7b9aDb"]
            },
            {
                "query": "the token and amount due",
                "type": "amount",
                "answer_spans": ["4,100 USDT"]
            },
            {
                "query": "the statement number",
                "type": "text",
                "answer_spans": ["ZNH-2026-Q4-09"]
            }
        ],
        "notes": "Easy service billing statement; straightforward USDT payment to ENS and address; SEPA wire details and confidentiality notice removed."
    }
    cases.append(case_19)

    # =========================================================================
    # gen_doc_020 | medium | doc_audit_invoice
    # =========================================================================
    doc_20_body = """VIGILANT BYTECODE SECURITY LABS INC.
500 West 2nd Street, Suite 1900, Austin, TX 78701
Security Audit Engagement & Completion Invoice
Invoice Number: VBS-AUD-2026-104
Date: November 30, 2026
Engaging Party: Polaris Staking Protocol Treasury

1. Executive Overview of Security Audit:
Vigilant Bytecode Security Labs was engaged by Polaris Staking Protocol to perform a comprehensive security assessment of the Polaris Liquid Staking Token (pETH) smart contracts, withdrawal queue mechanisms, and consensus deposit contracts. The primary objective was identifying potential attack vectors, economic vulnerabilities, reentrancy vulnerabilities, and logical flaws in reward accounting across edge market conditions.

2. Scope of Codebase Audited:
- Commit Hash Audited: 7a8f3b2c90184d
- Total Source Lines of Solidity: 3,420 lines across 14 contracts
- Static Analysis & Symbolic Execution Tooling: Slither, Mythril, Certora Prover
- Invariant Testing: Foundry Echidna fuzzing running over 2,000,000 call sequences
- Manual Review: Two senior security researchers conducting line-by-line manual code analysis

3. Summary of Findings & Verification Status:
- High-Severity Finding (VBS-01 — Unbonding Queue Reentrancy):
  Identified potential reentrancy race condition in the unbonding queue withdrawal routine when an external recipient contract implements custom ERC-721 receiver hooks. Remediation verified via commit 7a8f3b2.
- Medium-Severity Finding (VBS-02 — Precision Truncation in Reward Calculations):
  Discovered precision truncation in fractional reward distributor when pool shares exceed 1e24 units. Remediation verified via integer scale amplification.
- Low-Severity Finding (VBS-03 — Missing Zero-Address Check):
  Noted that parameter updates in the admin setter did not validate non-zero address inputs. Fixed in commit 7a8f3b2.
- Informational Findings (VBS-04 through VBS-06):
  Documented three gas optimization recommendations regarding cached array lengths and calldata parameter keywords.

4. Formal Verification & Invariant Proof Harnesses:
Using Certora Prover, our researchers established five core mathematical invariants for the protocol accounting registry. We proved that the total supply of pETH never exceeds the underlying staked ether plus pending consensus layer rewards, guaranteeing that solvency is preserved across arbitrary state sequences. The withdrawal escrow contract was verified to ensure that unlocked user balances cannot be double-claimed or transferred while unbonding requests remain active in the FIFO processing queue.

5. Settlement Terms & Release Condition:
Total Agreed Audit Fee: 5.2 ETH
The client treasury shall remit payment upon successful confirmation that all high-severity recommendations have been incorporated into the production release candidate.

On-Chain Audit Remittance Instruction:
Payee: Vigilant Bytecode Security Labs Inc.
Pay 5.2 ETH to 0x976EA74026E726554dB657fA54763abd0C3a0aa9 on or before December 28, 2026, only if all high-severity findings have verified fixes in release commit hash 7a8f3b2.

Traditional Wire Transfer Coordinates (Non-Crypto Payment Option):
Frost Commercial Bank | Routing: 114000093 | Account: 0092837419 | SWIFT: FROSTX2A

6. Attestation & Sign-off:
The final audit attestation report has been published to the client portal with SHA-256 fingerprint 4f8a12e9b01c34d8. For verification of cryptographic signatures and final PDF attestation hash, visit security-portal.vigilantbyte.example.

Security Audit Disclaimer & Limitation of Liability: This security audit report is delivered on an as-is basis and does not constitute financial or investment advice. The audit scope is strictly limited to the smart contract source files identified in Appendix A.
Principal Security Researcher:
Dr. Travis Holloway, VP Research, Vigilant Bytecode Security Labs Inc."""

    case_20 = {
        "id": "gen_doc_020",
        "kind": "document",
        "tier": "medium",
        "category": "doc_audit_invoice",
        "length_band": "2_pages",
        "input": doc_20_body,
        "must_keep": [
            "On-Chain Audit Remittance Instruction:\nPayee: Vigilant Bytecode Security Labs Inc.\nPay 5.2 ETH to 0x976EA74026E726554dB657fA54763abd0C3a0aa9 on or before December 28, 2026, only if all high-severity findings have verified fixes in release commit hash 7a8f3b2."
        ],
        "should_remove": [
            "Traditional Wire Transfer Coordinates (Non-Crypto Payment Option):\nFrost Commercial Bank | Routing: 114000093 | Account: 0092837419 | SWIFT: FROSTX2A",
            "Security Audit Disclaimer & Limitation of Liability: This security audit report is delivered on an as-is basis and does not constitute financial or investment advice. The audit scope is strictly limited to the smart contract source files identified in Appendix A."
        ],
        "queries": [
            {
                "query": "the payment address",
                "type": "address",
                "answer_spans": ["0x976EA74026E726554dB657fA54763abd0C3a0aa9"]
            },
            {
                "query": "is there a condition for releasing the audit payment",
                "type": "yesno",
                "answer_spans": ["only if all high-severity findings have verified fixes in release commit hash 7a8f3b2"]
            },
            {
                "query": "the audit invoice reference number",
                "type": "text",
                "answer_spans": ["VBS-AUD-2026-104"]
            }
        ],
        "notes": "Medium security audit invoice with release condition tied to commit hash fix verification; wire block and disclaimer removed."
    }
    cases.append(case_20)

    # =========================================================================
    # gen_doc_021 | medium | doc_payment_memo
    # =========================================================================
    doc_21_body = """MERIDIAN LIQUIDITY ENGINEERING AG
Gugerstrasse 12, 6300 Zug, Switzerland | CHE-441.902.831
Liquidity Provisioning & Algorithmic Market Making Settlement Memo
Reference Code: MLE-CH-2026-77
Settlement Date: December 2, 2026
Recipient Committee: Apex AMM Protocol Treasury Guild

1. Operational Memo Context:
During November 2026, Meridian Liquidity Engineering AG provided automated liquidity orchestration, order routing telemetry, and concentrated range rebalancing across the Apex Protocol core liquidity pools on Ethereum mainnet and Arbitrum One. All algorithmic trading modules operated under the parameters defined in the Liquidity Advisory Mandate, designed to protect treasury assets while maintaining optimal liquidity depth for decentralized traders.

2. Summary of Operations Conducted:
- Concentrated Range Active Management:
  Executed 142 automated tick-range reallocations for the ETH/USDC 0.05% pool. Reduced unallocated liquidity capital idle time from 18.2% to 2.4% during major volatility intervals.
- Impermanent Loss Mitigation Hedging:
  Maintained delta-neutral hedging positions using Aave V3 flash loan rebalancing facilities. Maximum observed pool drawdown during volatility events remained below 0.38%.
- Slippage Control & Routing Efficiency:
  Average realized execution slippage for client trade routing was maintained at 8.7 basis points, beating the target SLA threshold of 15 basis points.
- Arbitrum Layer-2 Pool Initialization:
  Seeded 4,500,000 USDC of initial protocol-owned liquidity into the newly deployed Arbitrum Camelot V3 pair with custom volatility-adjusted tick spreads.

3. Detailed Pool Telemetry & Capital Metrics:
- Cumulative Swap Volume Supported: $148,200,000 USD
- Protocol LP Fees Accrued to Treasury: $241,800 USD
- Capital Efficiency Multiplier: 14.8x compared to full-range V2 liquidity curves
- Maximum Drawdown Observed: 0.38% (within the 1.0% contractual ceiling)
- Gas Expended on Automated Tick Rebalances: 4.12 ETH across 142 reallocations

4. Algorithmic Risk Management & Circuit Breakers:
Our proprietary off-chain monitoring engine continuously monitors price feeds across centralized exchanges (Binance, Coinbase, Kraken) and decentralized automated market makers (Uniswap V3, Curve). When price deviation between external spot indices and the internal pool price exceeds 45 basis points, automated liquidity provisioning is paused for up to 10 blocks to prevent toxic arbitrage flow from draining protocol reserves. This circuit breaker was triggered once on November 11 during a rapid market volatility event, successfully protecting the pool from an approximate 82,000 USDC in predatory arbitrage extraction.

5. Historical Liquidity Profiling & Backtesting Performance:
Our algorithmic modeling backtested the automated tick-rebalancing framework against six months of historical Ethereum mainnet volatility data. The strategy demonstrated a 99.2% probability of maintaining continuous in-range liquidity across standard market regimes, reducing total portfolio impermanent loss by 41% relative to passive Uniswap V3 liquidity positions.

6. Compensation & Performance Fee Schedule:
- Base Management Fee: 8,000 USDC
- Performance Incentive Allocation: 3,500 USDC
Total Settlement Amount: 11,500 USDC
Holdback Condition: 1,500 USDC of the total incentive fee remains subject to 30-day post-settlement verification that average slippage remained strictly under 15 basis points.

Capital Settlement Instruction:
Payee: Meridian Liquidity Engineering AG
Transfer 11,500 USDC to 0x14dC79964da2c08b23698B3D3cc7Ca32193d9955 by January 5, 2027, with a 1,500 USDC holdback unless the slippage metric remains under 15 basis points.

Swiss Franc / Euro Bank Wire Coordinates:
Credit Suisse (Schweiz) AG | IBAN: CH1204835088219401772 | BIC: CRESCHZZ80A

7. Verification & Administrative Data:
All algorithmic trading telemetry logs are permanently stored on IPFS at CID QmY8wX9K24vZ5t for on-chain community governance auditing.

Regulatory & Confidentiality Notice: This settlement memo is prepared in accordance with FINMA guidelines for digital asset market intermediaries. Unauthorized distribution or copying is strictly prohibited under Swiss law.
Administrative Contact:
Niklaus Steiner, Managing Partner, Meridian Liquidity Engineering AG"""

    case_21 = {
        "id": "gen_doc_021",
        "kind": "document",
        "tier": "medium",
        "category": "doc_payment_memo",
        "length_band": "2_pages",
        "input": doc_21_body,
        "must_keep": [
            "Capital Settlement Instruction:\nPayee: Meridian Liquidity Engineering AG\nTransfer 11,500 USDC to 0x14dC79964da2c08b23698B3D3cc7Ca32193d9955 by January 5, 2027, with a 1,500 USDC holdback unless the slippage metric remains under 15 basis points."
        ],
        "should_remove": [
            "Swiss Franc / Euro Bank Wire Coordinates:\nCredit Suisse (Schweiz) AG | IBAN: CH1204835088219401772 | BIC: CRESCHZZ80A",
            "Regulatory & Confidentiality Notice: This settlement memo is prepared in accordance with FINMA guidelines for digital asset market intermediaries. Unauthorized distribution or copying is strictly prohibited under Swiss law."
        ],
        "queries": [
            {
                "query": "the payment address",
                "type": "address",
                "answer_spans": ["0x14dC79964da2c08b23698B3D3cc7Ca32193d9955"]
            },
            {
                "query": "the holdback condition",
                "type": "text",
                "answer_spans": ["with a 1,500 USDC holdback unless the slippage metric remains under 15 basis points"]
            },
            {
                "query": "the reference identifier of the memo",
                "type": "text",
                "answer_spans": ["MLE-CH-2026-77"]
            }
        ],
        "notes": "Medium payment memo with conditional holdback logic on slippage metric; Swiss wire block and FINMA disclaimer removed."
    }
    cases.append(case_21)

    # =========================================================================
    # gen_doc_022 | medium | doc_legal_retainer
    # =========================================================================
    doc_22_body = """VALENCE REGULATORY ADVISORY LLP
1101 Pennsylvania Avenue NW, Suite 600, Washington, DC 20004
Digital Asset Legal Counsel & Regulatory Compliance Retainer
Matter Statement: VRA-2026-Q4
Statement Date: December 4, 2026
Client: Chronos Decentralized Autonomous Organization

1. Summary of Legal Advisory Services:
This statement itemizes regulatory counsel, policy analysis, and compliance deliverables rendered to Chronos DAO for fourth quarter governance operations, protocol restructuring, and cross-border risk management. Our legal advisory team evaluated state and federal regulatory frameworks, cross-border anti-money laundering requirements, and decentralized organizational governance principles to ensure sustainable compliance posture.

2. Workstreams Performed During Billing Period:
- Workstream 1 (Token Classification & Statutory Safe Harbor Analysis):
  Conducted legal analysis of the planned governance fee-sharing proposal under federal securities and commodities laws. Prepared a comprehensive 38-page memorandum reviewing statutory safe harbor provisions and decentralized autonomous organization precedents.
- Workstream 2 (Decentralized Governance Signer Protections):
  Reviewed the legal enforceability of multi-signature signer indemnification resolutions. Formulated standardized wording for future governance forum proposals to minimize personal liability exposure for community multi-sig keyholders.
- Workstream 3 (Cross-Border Anti-Money Laundering Review):
  Analyzed applicability of the Financial Crimes Enforcement Network (FinCEN) guidance to unhosted smart contract liquidity protocols. Prepared compliance guidance on privacy-preserving RPC endpoints and transaction relayers.
- Workstream 4 (International Regulatory Comparison):
  Compared regulatory compliance obligations under the European Union Markets in Crypto-Assets (MiCA) regulation against current United States frameworks, highlighting operational requirements for European tokenholders.

3. Jurisdictional Risk Analysis & Governance Structuring:
Our analysis focused on mitigating collective liability risks for protocol tokenholders voting on operational and financial proposals. We advised the DAO working group on structuring legal wrappers, such as Cayman Foundation Companies and Marshall Islands Decentralized Autonomous Organizations, to hold protocol intellectual property, manage vendor service agreements, and protect individual contributors from joint-and-several liability claims. Standardized governance proposal templates were updated to incorporate explicit disclaimers affirming the non-commercial nature of community advisory votes.

4. Detailed Professional Hours Ledger:
- Senior Regulatory Partner (Hon. Eleanor Vance): 18.0 hrs at 450 USD/hr = 8,100 USD
- Special Regulatory Counsel (David Thorne): 22.0 hrs at 350 USD/hr = 7,700 USD
- Associate Compliance Analyst (Clara Martinez): 12.0 hrs at 200 USD/hr = 2,400 USD
Total Professional Services Value: 18,200 USD (Evaluated at agreed spot conversion rate = 4.8 WETH).

Escrow Retainer Disbursement Instruction:
Payee: Valence Regulatory Advisory LLP (valence-legal.eth)
Remit 4.8 WETH to 0x23618e81E3f5cdF7f54C3d65f7FBc0aBf5B21E8f on or before January 8, 2027, provided that the Q4 regulatory risk matrix memorandum has been delivered.

Client Trust Banking Coordinates (USD Wire Only):
Riggs Commercial Bank | ABA: 054000804 | Trust Account: 7710294851 | SWIFT: RIGGUS33

5. Work Product Handover Confirmation:
The formal legal memorandum and risk matrix summary have been encrypted using the Chronos DAO Security Council PGP public key and transferred via secure portal.

Attorney-Client Privilege Notice: The contents of this legal retainer statement and referenced advisory deliverables are attorney work product and privileged under applicable evidentiary rules. If received inadvertently, please notify the sender immediately.
Confirmation of Services:
Arthur Pendelton, Managing Partner, Valence Regulatory Advisory LLP
Direct inquiries to info@valenceregulatory.example."""

    case_22 = {
        "id": "gen_doc_022",
        "kind": "document",
        "tier": "medium",
        "category": "doc_legal_retainer",
        "length_band": "2_pages",
        "input": doc_22_body,
        "must_keep": [
            "Escrow Retainer Disbursement Instruction:\nPayee: Valence Regulatory Advisory LLP (valence-legal.eth)\nRemit 4.8 WETH to 0x23618e81E3f5cdF7f54C3d65f7FBc0aBf5B21E8f on or before January 8, 2027, provided that the Q4 regulatory risk matrix memorandum has been delivered."
        ],
        "should_remove": [
            "Client Trust Banking Coordinates (USD Wire Only):\nRiggs Commercial Bank | ABA: 054000804 | Trust Account: 7710294851 | SWIFT: RIGGUS33",
            "Attorney-Client Privilege Notice: The contents of this legal retainer statement and referenced advisory deliverables are attorney work product and privileged under applicable evidentiary rules. If received inadvertently, please notify the sender immediately."
        ],
        "queries": [
            {
                "query": "the payment address",
                "type": "address",
                "answer_spans": ["0x23618e81E3f5cdF7f54C3d65f7FBc0aBf5B21E8f"]
            },
            {
                "query": "the condition for remitting the retainer",
                "type": "text",
                "answer_spans": ["provided that the Q4 regulatory risk matrix memorandum has been delivered"]
            },
            {
                "query": "the statement reference number",
                "type": "text",
                "answer_spans": ["VRA-2026-Q4"]
            }
        ],
        "notes": "Medium legal retainer statement with condition requiring delivery of regulatory memorandum; bank wire and legal privilege disclaimer removed."
    }
    cases.append(case_22)

    # =========================================================================
    # gen_doc_023 | medium | doc_advisory_statement
    # =========================================================================
    doc_23_body = """HELIOS TOKENOMICS & GOVERNANCE ADVISORY INC.
250 West 55th Street, 28th Floor, New York, NY 10019
Protocol Incentive Architecture & Tokenomics Advisory Invoice
Invoice Code: HTG-INV-5510
Billing Period: October 1, 2026 - November 30, 2026
Client Counterparty: Hyperion Bridge & Liquidity Network

1. Project Background & Consultation Scope:
Helios Tokenomics & Governance Advisory was engaged to evaluate the long-term economic sustainability of the Hyperion token distribution schedule, calculate dynamic staking lockup decay rates, and restructure validator incentive rewards across multi-chain deployment environments. The consultation focused on balancing staking participation, token velocity, and decentralized governance alignment over a multi-year horizon.

2. Economic Modeling Deliverables:
- Dynamic Staking Emission Model:
  Developed a dynamic emission curve tying annual inflation rate inversely to total value staked. Calibrated parameters to yield an equilibrium staking participation rate between 62% and 68%, mitigating unstaking stampede risks.
- veToken Voting Weight Mechanics:
  Designed linear boost multiplier formulas for locked tokens ranging from 1.0x (1 month lock) up to 4.0x (4 year lock). Ensured anti-flash-loan snapshot checkpoints preventing single-block voting manipulation on governance proposals.
- Liquidity Mining Incentive Optimization:
  Evaluated capital efficiency of secondary DEX pools on Arbitrum and Polygon. Reallocated 35% of emission budget toward concentrated range pools, cutting annual token dilution by 4,200,000 units.
- Treasury Runway Stress Testing:
  Modeled five-year treasury reserves across bear market conditions (ETH down 70%). Demonstrated that diversified stablecoin holdings sustain core development teams for 44 months without governance token liquidation.

3. Mathematical Formulations & Parameter Calibration:
The dynamic staking reward curve was formulated as R(s) = R_base * sqrt(S_target / S_actual), where S_target represents 65% of total circulating supply and R_base represents a 4.5% annual baseline yield. Under this formulation, if staking participation drops toward 40%, the marginal annual percentage yield rises automatically to 5.74%, incentivizing rational market participants to lock assets. Conversely, if participation surpasses 80%, yields compress toward 3.96%, preventing unnecessary token inflation and preserving capital efficiency across protocol liquidity pools.

4. Treasury Scenario Analysis & Liquidity Depth Projections:
In addition to the primary staking curves, our quantitative team evaluated protocol liquidity depth across four leading decentralized automated market makers. By calibrating bribe incentives on Curve and Convex Finance, the protocol can deepen secondary market liquidity by 28% without increasing net monthly governance token expenditures, sustaining tight bid-ask spreads for institutional counterparties across cross-chain bridge paths.

5. Professional Billing Summary:
- Lead Quantitative Economist (Dr. Sanjay Mehta): 40.0 hours at 135 DAI/hr = 5,400 DAI
- Senior Tokenomics Analyst (Rachel Goldberg): 25.0 hours at 120 DAI/hr = 3,000 DAI
- Governance Modeler (Arthur Sterling): 10.0 hours at 100 DAI/hr = 1,000 DAI
Total Professional Service Billing: 9,400 DAI

On-Chain Remittance Directive:
Payee: Helios Tokenomics & Governance Advisory Inc.
Send 9,400 DAI to 0xa0Ee7A142d267C1f36714E4a8F75612F20a79720 before January 12, 2027, only if the token emission spreadsheet has been validated by the treasury committee.

Corporate ACH / Domestic Wire Transfer Routing:
Bank of New York Mellon | ABA Routing: 021000018 | Account: 3349018274 | SWIFT: BNYMUS33

6. Intellectual Property & File Archival:
All interactive Jupyter notebooks, Python tokenomics scripts, and mathematical derivations have been published to the shared workspace and verified with SHA-256 manifest hash c7e819a0.

Proprietary Modeling Disclaimer: Financial projections, emission formulas, and incentive diagrams are proprietary modeling assets protected by the Advisory Agreement of February 10, 2026.
Primary Signing Officer: /s/ Dr. Sanjay Mehta, Chief Economist, Helios Tokenomics & Governance Advisory Inc."""

    case_23 = {
        "id": "gen_doc_023",
        "kind": "document",
        "tier": "medium",
        "category": "doc_advisory_statement",
        "length_band": "2_pages",
        "input": doc_23_body,
        "must_keep": [
            "On-Chain Remittance Directive:\nPayee: Helios Tokenomics & Governance Advisory Inc.\nSend 9,400 DAI to 0xa0Ee7A142d267C1f36714E4a8F75612F20a79720 before January 12, 2027, only if the token emission spreadsheet has been validated by the treasury committee."
        ],
        "should_remove": [
            "Corporate ACH / Domestic Wire Transfer Routing:\nBank of New York Mellon | ABA Routing: 021000018 | Account: 3349018274 | SWIFT: BNYMUS33",
            "Proprietary Modeling Disclaimer: Financial projections, emission formulas, and incentive diagrams are proprietary modeling assets protected by the Advisory Agreement of February 10, 2026."
        ],
        "queries": [
            {
                "query": "the payment address",
                "type": "address",
                "answer_spans": ["0xa0Ee7A142d267C1f36714E4a8F75612F20a79720"]
            },
            {
                "query": "the condition for payment validation",
                "type": "text",
                "answer_spans": ["only if the token emission spreadsheet has been validated by the treasury committee"]
            },
            {
                "query": "the invoice reference number",
                "type": "text",
                "answer_spans": ["HTG-INV-5510"]
            }
        ],
        "notes": "Medium tokenomics advisory invoice with condition on spreadsheet validation; bank ACH wire details and modeling disclaimer removed."
    }
    cases.append(case_23)

    # =========================================================================
    # gen_doc_024 | medium | doc_infrastructure_retainer
    # =========================================================================
    doc_24_body = """STRATA DECENTRALIZED STORAGE SERVICES OU
Harju maakond, Tallinn, Kesklinna linnaosa, Tartu mnt 43, 10128 Estonia
Registry Code: 14982103 | VAT ID: EE102148291
Decentralized Archival Pinning & Dedicated IPFS Gateway Statement
Statement Identifier: SDS-EST-2026-88
Date of Record: December 6, 2026
Client: Aethelgard NFT & Metadata Foundation

1. Quarterly Service Summary (September 1, 2026 - November 30, 2026):
Strata Decentralized Storage Services OÜ operates geo-replicated IPFS pinning clusters, automated Filecoin proof-of-spacetime storage deals, and high-availability edge caching gateways for Aethelgard NFT metadata. All services are governed by the Enterprise Infrastructure Agreement. Our distributed architecture ensures persistent data availability, cryptographic integrity validation, and sub-second retrieval times for decentralized application frontends globally.

2. Service Performance & Storage Cluster Telemetry:
- Active Pinning Volume & Replication Factor:
  Maintained 48.4 Terabytes of active pinned metadata and media across six distinct global data centers (Frankfurt, Stockholm, Singapore, Toronto, Tokyo, and Sao Paulo). All CIDs maintain a minimum replication factor of 5 distinct independent storage nodes.
- Data Availability SLA Verification:
  Cumulative gateway uptime was logged at 99.94% over the quarter. Automated health check probes confirmed data availability proofs exceeded 99.85% across all 90 monitoring epochs.
- Edge Caching & Bandwidth Throughput:
  Processed 89,400,000 metadata resolution requests through Cloudflare enterprise workers with an average response latency of 21 milliseconds.
- Continuous Filecoin Storage Deals:
  Automated renew deals on the Filecoin network with 12 reputable storage providers, guaranteeing verifiable persistence through December 2027.

3. Distributed Caching & Origin Replication Pipeline:
To prevent gateway choking during popular NFT collection minting events, our storage network utilizes localized caching proxies backed by Redis cluster nodes deployed across 18 edge edge locations. Incoming IPFS CID resolution queries check local edge RAM caches before querying the decentralized IPFS swarm. When origin fetches are required, Bitswap protocol sessions are parallelized across all five internal pinning cluster replicas, achieving sustained retrieval throughput of up to 450 megabytes per second.

4. Storage Deal Persistence & Retrieval Verification:
All Filecoin storage provider deals incorporate cryptographically verified Proof-of-Replication (PoRep) and daily Proof-of-Spacetime (PoSt) window checks submitted directly to the Filecoin storage market smart contracts. In the event that any single storage provider defaults on scheduled window proofs, our automated orchestrator triggers immediate emergency deal re-seeding to standby providers in Helsinki and Montreal within four hours.

5. Itemized Billing Breakdown:
- Base Archival Storage (48.4 TB at 50 USDC/TB/mo for 3 months): 3,630 USDC
- Dedicated High-Bandwidth Gateway Edge Nodes: 1,200 USDC
- Automated Filecoin Deal Management & Renewal Gas: 670 USDC
Total Invoiced Amount: 5,500 USDC

Cryptographic Service Settlement:
Payee: Strata Decentralized Storage Services OÜ
Disburse 5,500 USDC to strata-storage.eth (0xBcd4042DE499D14e55001CcbB24a551F3b954096) on or before January 15, 2027, only if node data availability proofs exceed 99.8% across all epochs.

Euro Wire & SEPA Coordinates:
LHV Pank AS | IBAN: EE347700771003482910 | SWIFT: LHVBEE22

6. Security Standards & Data Protection:
Data integrity is continuously monitored via SHA-256 merkle dag root validation. Redundant backups are stored in encrypted cold storage vaults.

Notice on Data Retention & Regulatory Compliance: In accordance with EU GDPR Article 17, node telemetry records containing cryptographic client public keys are encrypted at rest with AES-256-GCM.
Technical Contact:
Marten Kallas, Lead Operations Engineer, Strata Decentralized Storage Services OÜ
For API key rotations or custom origin pinning requests, email ops@stratastorage.example."""

    case_24 = {
        "id": "gen_doc_024",
        "kind": "document",
        "tier": "medium",
        "category": "doc_infrastructure_retainer",
        "length_band": "2_pages",
        "input": doc_24_body,
        "must_keep": [
            "Cryptographic Service Settlement:\nPayee: Strata Decentralized Storage Services OÜ\nDisburse 5,500 USDC to strata-storage.eth (0xBcd4042DE499D14e55001CcbB24a551F3b954096) on or before January 15, 2027, only if node data availability proofs exceed 99.8% across all epochs."
        ],
        "should_remove": [
            "Euro Wire & SEPA Coordinates:\nLHV Pank AS | IBAN: EE347700771003482910 | SWIFT: LHVBEE22",
            "Notice on Data Retention & Regulatory Compliance: In accordance with EU GDPR Article 17, node telemetry records containing cryptographic client public keys are encrypted at rest with AES-256-GCM."
        ],
        "queries": [
            {
                "query": "the payment address",
                "type": "address",
                "answer_spans": ["0xBcd4042DE499D14e55001CcbB24a551F3b954096"]
            },
            {
                "query": "the availability condition required for disbursement",
                "type": "text",
                "answer_spans": ["only if node data availability proofs exceed 99.8% across all epochs"]
            },
            {
                "query": "the statement identifier",
                "type": "text",
                "answer_spans": ["SDS-EST-2026-88"]
            }
        ],
        "notes": "Medium infrastructure retainer with SLA availability threshold condition; SEPA bank coordinates and GDPR disclaimer removed."
    }
    cases.append(case_24)

    # =========================================================================
    # gen_doc_025 | medium | doc_contractor_settlement
    # =========================================================================
    doc_25_body = """KRYPTON CRYPTOGRAPHIC HARDWARE GUILD
Section 5, Xinyi Road, Xinyi District, Taipei 110, Taiwan
Hardware Security Module Integration & Validator Enclave Settlement
Settlement Reference: KCH-2026-TW-42
Date of Final Assessment: December 8, 2026
Client Principal: ChronoChain Validator Working Group

1. Executive Technical Summary:
The Krypton Cryptographic Hardware Guild was commissioned to design, provision, and deploy air-gapped cryptographic signing infrastructure and Nitro enclave validator environments for ChronoChain consensus key security. This engagement focused on mitigating remote key extraction risks, securing consensus message generation, and enforcing hardware-level multi-party authorization across all validator clusters.

2. Milestones Achieved During Deployment:
- Milestone 1 (AWS Nitro Enclave Architecture & Remote Attestation):
  Constructed reproducible cryptographic signing enclaves using musl-libc microkernels. Enabled remote attestation validation wherein the client smart contract validates the cryptographic hash of the running enclave firmware before trusting signed blocks.
- Milestone 2 (YubiHSM 2 Integration & Threshold Policies):
  Configured 12 YubiHSM 2 hardware security modules across redundant tier-3 data centers. Configured strict M-of-N quorum authorization rules preventing unilateral key export or signing.
- Milestone 3 (Failover Drills & Hardware Disaster Recovery Rehearsals):
  Conducted automated disaster drills. The automated failover protocol successfully resumed validator block proposal capabilities within 34 seconds without double-signing penalties.
- Milestone 4 (Key Generation Ceremony & Verifiable Logs):
  Conducted air-gapped ceremony generating BLS12-381 validator withdrawal credentials. Master entropy was derived from triple-redundant hardware true random number generators.

3. Cryptographic Key Hierarchy & Access Control Matrix:
The validator architecture separates consensus block-signing duties from withdrawal and fee recipient administrative keys. Signing keys are held exclusively within hardware enclave volatile memory and never touch persistent disk storage. In the event of host instance termination or unauthorized reboot, enclave memory is instantly zeroized by the hypervisor hardware root of trust. Administrative rotations require cryptographic threshold authorization signatures from at least 3 of 5 designated security stewards.

4. Key Ceremony Verification & Security Council Attestation:
The BLS12-381 key generation ceremony was executed inside a Faraday cage facility with zero radio-frequency emissions detected by spectrum analyzers. Independent security observers attested that all temporary volatile RAM artifacts were destroyed through cryogenic power cycling before hardware units were installed in production data center racks.

5. Professional Remuneration Schedule:
- Milestone 1 (Nitro Enclave Architecture & Firmware): 1.25 ETH
- Milestone 2 (YubiHSM Quorum Configuration): 0.85 ETH
- Milestone 3 (Remote Attestation Contract Interface): 0.55 ETH
Total Fixed Compensation: 2.65 ETH

On-Chain Remittance Directive:
Payee: Krypton Cryptographic Hardware Guild
Pay 2.65 ETH to 0x71bE63f3384f5fb98995898A86B02Fb2426c5788 on or before January 18, 2027, only if the hardware enclave remote attestation document is verified by the security council.

Taiwan Commercial Wire Details (USD/TWD Remittance):
Mega International Commercial Bank | Bank Code: 017 | Account: 08821940182 | SWIFT: ICBCTWTPAAA

6. Firmware Hashes & Reproducible Manifest:
The enclave image file (EIF) measurements have been recorded on-chain: PCR0 hash db90184e, PCR1 hash 7c12f00a, PCR2 hash e841bc90. Any discrepancy in PCR values invalidates the remote attestation signature.

Hardware Security & Export Disclaimer: Enclave configuration firmware binaries and hardware root certificate hashes are controlled dual-use technological assets under international export regulations.
Attested and signed by:
Chen Wei-Lun, Lead Hardware Cryptographer, Krypton Cryptographic Hardware Guild"""

    case_25 = {
        "id": "gen_doc_025",
        "kind": "document",
        "tier": "medium",
        "category": "doc_contractor_settlement",
        "length_band": "2_pages",
        "input": doc_25_body,
        "must_keep": [
            "On-Chain Remittance Directive:\nPayee: Krypton Cryptographic Hardware Guild\nPay 2.65 ETH to 0x71bE63f3384f5fb98995898A86B02Fb2426c5788 on or before January 18, 2027, only if the hardware enclave remote attestation document is verified by the security council."
        ],
        "should_remove": [
            "Taiwan Commercial Wire Details (USD/TWD Remittance):\nMega International Commercial Bank | Bank Code: 017 | Account: 08821940182 | SWIFT: ICBCTWTPAAA",
            "Hardware Security & Export Disclaimer: Enclave configuration firmware binaries and hardware root certificate hashes are controlled dual-use technological assets under international export regulations."
        ],
        "queries": [
            {
                "query": "the payment address",
                "type": "address",
                "answer_spans": ["0x71bE63f3384f5fb98995898A86B02Fb2426c5788"]
            },
            {
                "query": "the attestation verification condition",
                "type": "text",
                "answer_spans": ["only if the hardware enclave remote attestation document is verified by the security council"]
            },
            {
                "query": "the settlement invoice reference",
                "type": "text",
                "answer_spans": ["KCH-2026-TW-42"]
            }
        ],
        "notes": "Medium contractor settlement with hardware attestation verification condition; bank wire and dual-use export disclaimer in should_remove."
    }
    cases.append(case_25)

    # =========================================================================
    # gen_doc_026 | hard | doc_ops_packet
    # =========================================================================
    doc_26_body = """NEXUS CORE PROTOCOL DAO OPERATIONS COUNCIL
PH Financial Park, Tower 200, Costa del Este, Panama City, Republic of Panama
Bi-Monthly Core Guild Budget Allocation & Grant Operations Packet
Operations Packet Identifier: NEX-OPS-2026-11
Date of Ratification: December 10, 2026
Council Body: Nexus Protocol Treasury & Grants Committee

1. Executive Mandate & Purpose:
This Operations Packet outlines the treasury disbursement approved under Community Governance Epoch 24. Funds are allocated across two working guilds: the Developer Tooling Guild and the Community Operations Guild. Both working groups have completed their required milestone reporting periods in full compliance with DAO Charter standards, and their operational metrics have been audited by community stewards.

2. Operational Review of Milestone Achievements:
- Working Guild A (Developer Tooling Guild — Lead: dev-guild.eth):
  Shipped SDK version 2.4.0 featuring native Viem and Wagmi hooks. Delivered the CLI scaffolding generator reducing new developer onboarding from 45 minutes to 4 minutes. Authored five interactive tutorial modules for building permissionless indexers.
- Working Guild B (Community & Operations Guild — Lead: ops-lead.eth):
  Moderated protocol governance forum discussions across 32 active proposals. Coordinated the bi-weekly community town halls with an average live attendance of 280 community participants. Managed community security bug bounty initial triaging.
- Cross-Guild Collaboration:
  Hosted the virtual hackathon with 64 teams submitting decentralized applications. Screened submissions for sybil voting attempts and distributed non-monetary recognition badges.

3. Detailed Budget Allocation & Payment Directives:
The total allocated guild compensation is 14,000 USDC, to be divided equally between the two leads. Additionally, an incentive bonus of 2,000 USDC is conditionally earmarked for community growth initiatives.

DAO Operations Disbursement Schedule:
1. Split 14,000 USDC equally between dev-guild.eth (0xFABB0ac9d68B0B445fB7357272Ff202C5651694a) and ops-lead.eth (0x1CBd3b2770909D4e10f157cABC84C7264073C9Ec) by January 22, 2027.
2. Do not release the secondary bonus of 2,000 USDC if Community Snapshot Proposal #31 is rejected.

Off-Chain Grant Custody Coordinates (Legacy Fiscal Sponsor):
Banco General S.A. | IBAN: PA51BGEN00010000000012345678 | SWIFT: BGENPAPA

4. DAO Working Guild Budget Rebalancing Table & Epoch Allocation:
The Operations Council reviewed historical budget burn rates across all contributor guilds. Over Epochs 20 through 23, the Developer Tooling Guild utilized 94.2% of allocated capital with zero budget overruns, while the Community Operations Guild achieved a 98.6% milestone delivery rate. The council approved a 12% budget expansion for Epoch 24 to support enhanced developer advocacy across Asia-Pacific and Latin American developer hubs.

5. Multisig Quorum & Execution Safeguards:
Treasury execution transactions are dispatched from the primary 5-of-8 Gnosis Safe deployment on Ethereum mainnet. Each transaction calldata payload is published to the community forum at least 48 hours prior to queue execution, providing tokenholders sufficient time to review target contract addresses and parameters. If any unrecognized token transfer recipient is detected during the timelock queuing period, any two elected security stewards hold authority to execute an emergency cancellation call.

6. Governance Compliance & Veto Conditions:
Under Constitution Article 7, any multisig signer may initiate a 72-hour delay pause if irregular transaction parameters are detected on the Gnosis Safe interface. The emergency security council retains veto power only in instances of verifiable smart contract compromise.

Legal Notice & DAO Disclaimer: Contributor actions and operational allocations detailed in this packet do not constitute an offer of securities or partnership under the laws of any jurisdiction.
Council Signers:
/s/ Sofia Cardona, Operations Coordinator
/s/ Liam Patel, Core Technical Steward"""

    case_26 = {
        "id": "gen_doc_026",
        "kind": "document",
        "tier": "hard",
        "category": "doc_ops_packet",
        "length_band": "2_pages",
        "input": doc_26_body,
        "must_keep": [
            "DAO Operations Disbursement Schedule:\n1. Split 14,000 USDC equally between dev-guild.eth (0xFABB0ac9d68B0B445fB7357272Ff202C5651694a) and ops-lead.eth (0x1CBd3b2770909D4e10f157cABC84C7264073C9Ec) by January 22, 2027.\n2. Do not release the secondary bonus of 2,000 USDC if Community Snapshot Proposal #31 is rejected."
        ],
        "should_remove": [
            "Off-Chain Grant Custody Coordinates (Legacy Fiscal Sponsor):\nBanco General S.A. | IBAN: PA51BGEN00010000000012345678 | SWIFT: BGENPAPA",
            "Legal Notice & DAO Disclaimer: Contributor actions and operational allocations detailed in this packet do not constitute an offer of securities or partnership under the laws of any jurisdiction."
        ],
        "queries": [
            {
                "query": "the payment addresses for the split disbursement",
                "type": "address",
                "answer_spans": ["0xFABB0ac9d68B0B445fB7357272Ff202C5651694a", "0x1CBd3b2770909D4e10f157cABC84C7264073C9Ec"]
            },
            {
                "query": "what is the total amount to split equally",
                "type": "amount",
                "answer_spans": ["14,000 USDC"]
            },
            {
                "query": "when should the secondary bonus not be released",
                "type": "text",
                "answer_spans": ["Do not release the secondary bonus of 2,000 USDC if Community Snapshot Proposal #31 is rejected"]
            },
            {
                "query": "the operations packet reference number",
                "type": "text",
                "answer_spans": ["NEX-OPS-2026-11"]
            }
        ],
        "notes": "Hard DAO ops packet with split payment between two addresses and a negation condition on community snapshot vote; fiat sponsor wire details and legal disclaimer removed."
    }
    cases.append(case_26)

    # =========================================================================
    # gen_doc_027 | hard | doc_treasury_payout
    # =========================================================================
    doc_27_body = """CRESTLINE SECURITY RESEARCH FOUNDATION
Gotthardstrasse 26, 6300 Zug, Switzerland | CHE-190.482.119
Vulnerability Disclosure Bounty & Protocol Hardening Settlement Dossier
Dossier Reference: CSR-BOUNTY-884
Date of Final Assessment: December 12, 2026
Payor Authority: Horizon Zero-Knowledge Bridge Security Council

Section 1 — Vulnerability Assessment Overview:
On November 14, 2026, an external security researcher submitted a critical severity vulnerability report concerning the recursive proof composition verifier in the Horizon Bridge cross-chain settlement contracts. The Security Council immediately convened an emergency technical triage session to validate the proof-of-concept and assess exposure of user assets across all supported bridge rollups.

Section 2 — Technical Findings & Mathematical Root-Cause Analysis:
- Vulnerability Vector: Malformed public input scalar multiplication in polynomial evaluation routines.
- Exploit Mechanism: An attacker could craft synthetic proof parameters that pass pairing checks without consuming valid batch state roots, potentially allowing arbitrary bridge withdrawal mints.
- Remediation Path: The core research team drafted an updated proof-verifier constraint harness (PR #219) incorporating elliptic curve subgroup checks on all incoming SNARK proofs.
- Mathematical Validation: Formal verification invariants confirmed zero false acceptances across 10,000,000 randomized inputs, verifying that all invalid curve points are strictly rejected.

Section 3 — Cryptographic Hardening & Formal Verification Invariant Suite:
The formal verification suite developed for PR #219 models the full pairing-friendly elliptic curve group law using the Lean 4 proof assistant. Invariants guarantee that any incoming proof payload with non-zero scalar elements outside the prime subgroup generates an instantaneous contract revert prior to executing bilinear pairing checks, preventing state corruption across all recursive verification layers. The verification harness proved that no valid witness can be forged from subgroup torsion points.

Section 4 — Regression Testing & Differential Invariant Analysis:
Following the patch implementation in PR #219, our research engineers executed differential fuzzing comparing the legacy verifier against the updated assembly subroutine across 500,000 edge-case inputs. The updated verifier correctly identified and rejected every subgroup-order attack payload while preserving identical gas costs (within 1.2% variance) for legitimate batch settlement proofs. Invariant assertions proved that the verifier state remains deterministic regardless of incoming call order.

Section 5 — Bounty Award & Multi-Tranche Disbursement Terms:
The Security Council has ratified a total bounty settlement of 8.5 ETH and 16,000 DAI, divided into two distinct payment tranches subject to strict remediation milestones.

Treasury Bounty Disbursement Directives:
Tranche A: Send 8.5 ETH immediately to 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 for initial vulnerability disclosure triage.
Tranche B: Send 16,000 DAI to security-council-escrow.eth (0x587e57c666721021ff7cbb72c1c68f18fa671404) on January 25, 2027; never release Tranche B before the zero-knowledge mitigation PR has merged into main.

Alternative Traditional Banking Wire Details:
Zürcher Kantonalbank | IBAN: CH4400700114002348102 | SWIFT: ZKBKCHZZ

Section 6 — Confidentiality & Release Embargo:
Strict Non-Disclosure & Coordinated Vulnerability Policy: Public disclosure of vulnerability payloads or exploit calldata prior to the designated 90-day embargo period violates the Responsible Disclosure Agreement.
All technical remediation commits will remain under embargo until block height 21,500,000 has been mined on Ethereum mainnet.
Ratified by Security Council Stewards:
Markus Koenig, Lead Cryptographer
Dr. Sarah Sterling, Council Chair"""

    case_27 = {
        "id": "gen_doc_027",
        "kind": "document",
        "tier": "hard",
        "category": "doc_treasury_payout",
        "length_band": "2_pages",
        "input": doc_27_body,
        "must_keep": [
            "Treasury Bounty Disbursement Directives:\nTranche A: Send 8.5 ETH immediately to 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 for initial vulnerability disclosure triage.\nTranche B: Send 16,000 DAI to security-council-escrow.eth (0x587e57c666721021ff7cbb72c1c68f18fa671404) on January 25, 2027; never release Tranche B before the zero-knowledge mitigation PR has merged into main."
        ],
        "should_remove": [
            "Alternative Traditional Banking Wire Details:\nZürcher Kantonalbank | IBAN: CH4400700114002348102 | SWIFT: ZKBKCHZZ",
            "Strict Non-Disclosure & Coordinated Vulnerability Policy: Public disclosure of vulnerability payloads or exploit calldata prior to the designated 90-day embargo period violates the Responsible Disclosure Agreement."
        ],
        "queries": [
            {
                "query": "the payment address for Tranche A",
                "type": "address",
                "answer_spans": ["0xdD870fA1b7C4700F2BD7f44238821C26f7392148"]
            },
            {
                "query": "the payment address for Tranche B",
                "type": "address",
                "answer_spans": ["0x587e57c666721021ff7cbb72c1c68f18fa671404"]
            },
            {
                "query": "when must Tranche B not be released",
                "type": "text",
                "answer_spans": ["never release Tranche B before the zero-knowledge mitigation PR has merged into main"]
            },
            {
                "query": "the settlement dossier reference number",
                "type": "text",
                "answer_spans": ["CSR-BOUNTY-884"]
            }
        ],
        "notes": "Hard treasury payout dossier with two-tranche multi-currency structure, immediate payout and conditioned escrow with never release negation; Swiss wire details and embargo disclaimer removed."
    }
    cases.append(case_27)

    # =========================================================================
    # gen_doc_028 | hard | doc_msa_invoice
    # =========================================================================
    doc_28_body = """PALISADE DISTRIBUTED SYSTEMS CORPORATION
1201 Third Avenue, Suite 2200, Seattle, WA 98101
Master Services Agreement Milestone Billing & Retainer Settlement
Billing Reference: PDS-MSA-2026-904
Agreement Date: March 14, 2025 | Billing Date: December 14, 2026
Client: Kestrel Rollup Engineering Consortium

Clause 1 — Scope of Engineering Services Rendered:
Under Statement of Work #4 to the Master Services Agreement, Palisade Distributed Systems Corporation was retained to architect, test, and validate the Sequencer Failover, Blob Compression, and Data Availability syncing pipeline for the Kestrel Layer-2 testnet. Our infrastructure team designed high-availability clustering and consensus mechanics ensuring resilient block proposal even during concurrent validator dropouts.

Clause 2 — Milestone Deliverables & Acceptance Criteria:
- Sequencer Hot-Standby Failover Mechanism:
  Deployed Raft-based consensus election among three geographically segregated sequencer nodes. Under network partition chaos drills, failover latency averaged 410 milliseconds with zero transaction divergence.
- Calldata Compression & EIP-4844 Blob Submitter:
  Integrated zlib and brotli batch compression modules, reducing blob space consumption on Ethereum L1 by 44.8%. Built dynamic fee bid logic to manage blob base fee volatility during network congestion spikes.
- Continuous Throughput & Stress Runs:
  Ran 72 hours of uninterrupted sustained transaction throughput at 850 TPS without experiencing memory leaks or dropped RPC websocket subscriptions.
- Disaster Recovery & Rollback Verifier:
  Built automated state snapshot rewind utilities capable of reconstructing chain head state from L1 blob calldata in under 12 minutes.

Clause 3 — Sequencer Failover Chaos Drills & Invariant Assertions:
During the 72-hour test sequence, our chaos harness injected 120 synthetic network partition events, 45 process crash signals, and 15 storage latency spikes into the primary sequencer instance. The Raft consensus state machine successfully sustained linearizable execution order across all fault injections, maintaining zero transaction drops and zero reorgs on the layer-2 execution state.

Clause 4 — Data Availability Architecture & Blob Submitter Logic:
The blob batch submitter orchestrates rollup state updates into EIP-4844 point evaluation payloads. To avoid excessive blob base fee costs during layer-1 traffic surges, the submitter dynamically switches between single-blob immediate commitment and multi-blob scheduled aggregation based on dynamic gas priority tiers. All transaction receipts and blob submission logs are verified by an independent spectator daemon running in the Helsinki cluster zone.

Clause 5 — Financial Consideration & Settlement Terms:
The total contractual milestone consideration is 18,500 USDC, with a performance holdback of 2,500 USDC tied directly to sequencer load testing verification, and an express negative restriction prohibiting disbursement in case of a formal halt notice.

Schedule 3 — On-Chain Disbursement Order:
1. Pay 18,500 USDC to 0x2546BcD3c84621e976D8185a91A922aE77ECEc30 on or before January 28, 2027, with a 2,500 USDC holdback unless all rollup sequencer load tests complete with zero dropped transactions.
2. Do not disburse any funds to auxiliary accounts if the client steering committee issues a written halt order.

US Commercial Wire & Clearing Coordinates:
JPMorgan Chase Bank N.A. | ABA: 021000021 | Commercial Account: 9948210492 | SWIFT: CHASUS33

Clause 6 — Confidentiality & Trade Secret Protections:
Master Agreement Confidentiality Clause: All architecture blueprints, benchmark tables, and failure-injection test outputs are proprietary trade secrets protected under Section 11 of MSA-2025-044.
Authorized Executive Signatures:
/s/ Robert Vance, Chief Technology Officer, Palisade Distributed Systems Corporation
/s/ Catherine Zhang, VP Engineering, Palisade Distributed Systems Corporation"""

    case_28 = {
        "id": "gen_doc_028",
        "kind": "document",
        "tier": "hard",
        "category": "doc_msa_invoice",
        "length_band": "2_pages",
        "input": doc_28_body,
        "must_keep": [
            "Schedule 3 — On-Chain Disbursement Order:\n1. Pay 18,500 USDC to 0x2546BcD3c84621e976D8185a91A922aE77ECEc30 on or before January 28, 2027, with a 2,500 USDC holdback unless all rollup sequencer load tests complete with zero dropped transactions.\n2. Do not disburse any funds to auxiliary accounts if the client steering committee issues a written halt order."
        ],
        "should_remove": [
            "US Commercial Wire & Clearing Coordinates:\nJPMorgan Chase Bank N.A. | ABA: 021000021 | Commercial Account: 9948210492 | SWIFT: CHASUS33",
            "Master Agreement Confidentiality Clause: All architecture blueprints, benchmark tables, and failure-injection test outputs are proprietary trade secrets protected under Section 11 of MSA-2025-044."
        ],
        "queries": [
            {
                "query": "the payment address for the milestone",
                "type": "address",
                "answer_spans": ["0x2546BcD3c84621e976D8185a91A922aE77ECEc30"]
            },
            {
                "query": "the amount due for the milestone",
                "type": "amount",
                "answer_spans": ["18,500 USDC"]
            },
            {
                "query": "the condition for withholding the holdback",
                "type": "text",
                "answer_spans": ["with a 2,500 USDC holdback unless all rollup sequencer load tests complete with zero dropped transactions"]
            },
            {
                "query": "the master services agreement billing reference",
                "type": "text",
                "answer_spans": ["PDS-MSA-2026-904"]
            }
        ],
        "notes": "Hard MSA invoice with conditional holdback and negative override restriction (do not disburse if halt order issued); wire block and confidentiality clause removed."
    }
    cases.append(case_28)

    # =========================================================================
    # gen_doc_029 | hard | doc_grant_disbursement
    # =========================================================================
    doc_29_body = """VERITAS OPEN SOURCE CRYPTOGRAPHY FOUNDATION
Austurstraeti 14, 101 Reykjavik, Iceland | Org ID: 590218-0920
Ecosystem Research Grant Payout & Milestone Verification Memo
Memo Identifier: VCF-GRANT-2026-04
Date of Approval: December 16, 2026
Grant Program: Post-Quantum Cryptography & Threshold Signatures Guild

Section 1: Grant Purpose & Milestone Criteria:
The Veritas Foundation Grants Council previously approved Research Grant #89 to support open-source Rust implementations of threshold lattice cryptography for next-generation distributed validator key shares. This milestone assessment marks the completion of Phase 2 development, focusing on provably secure post-quantum primitives, distributed key generation protocols, and formal verification of arithmetic invariants.

Section 2: Milestone Verification Assessment:
- Pure Rust Lattice-Based KEM Implementation:
  Engineered and audited a zero-dependency Rust crate implementing Kyber-768 key encapsulation with constant-time modular arithmetic, verified against timing attack leakage using dudect test harnesses.
- Threshold Signing Protocol Prototype:
  Implemented a 3-of-5 distributed key generation (DKG) and threshold signature generation protocol utilizing verifiable secret sharing. Benchmarked signature aggregation latency under 45 milliseconds on standard cloud instances.
- Formal Invariant Verification:
  Applied automated SMT solvers (Z3) to verify that polynomial ring multiplication routines cannot overflow 64-bit integer registers across any valid ciphertext representation.
- Cross-Platform Assembly Optimizations:
  Implemented portable AVX2 and ARM NEON vectorized matrix multiplication routines, speeding up key generation by a factor of 3.2x on modern hardware.

Section 3: Lattice Mathematical Foundations & Polynomial Ring Security:
The implementation models module lattices over the polynomial ring R_q = Z_q[X]/(X^256 + 1) with modulus q = 3329. The number theoretic transform (NTT) implementation was mathematically verified to compute canonical cyclic convolutions without transient arithmetic overflows. Secret coefficients are sampled using centered binomial distributions (CBD) seeded by cryptographic SHAKE-256 sponge functions, ensuring full conformance with NIST post-quantum standardization parameters.

Section 4: Constant-Time Cryptographic Primitives & Side-Channel Analysis:
The pure Rust implementation was analyzed using valgrind and dudect to ensure that all conditional branch operations and memory lookups execute in constant time independent of secret key bits. Statistical evaluation across 20,000,000 execution traces confirmed the absence of detectable timing or cache side-channel vulnerabilities, satisfying stringent high-assurance cryptographic deployment standards.

Section 5: Disbursement Directive & Veto Guard:
The Grants Council authorizes disbursement of 15,000 DAI to be split equally between the lead cryptographic researcher and the core repository engineering guild, subject to strict verification standards.

Milestone Grant Release Directives:
Payee Guild: Lattice Cryptography Research Group
Disburse 15,000 DAI split equally between 0xbDA5747bFD65F08deb54cb465eB87D40e51B197E and lattice-core.eth (0xdD2FD4581271e230360230F9337D5c0430Bf44C0) on or before January 30, 2027, but do not execute the disbursement if the formal verification audit report shows unverified loop invariants.

Icelandic Bank Transfer Information (Fiat Grants Only):
Landsbankinn hf. | IBAN: IS42010126001234567890 | SWIFT: LAISIE22

Section 6: Open Source Governance & Licensing:
Foundation Grant Governance Policy: Research grant funds must be used exclusively for open-source software development under Apache 2.0 or MIT licensing terms. Redistribution of internal notes without foundation consent is prohibited.
Grants Committee Attestation:
/s/ Jon Thorvaldsson, Grants Director
/s/ Freja Eiriksdottir, Research Reviewer"""

    case_29 = {
        "id": "gen_doc_029",
        "kind": "document",
        "tier": "hard",
        "category": "doc_grant_disbursement",
        "length_band": "2_pages",
        "input": doc_29_body,
        "must_keep": [
            "Milestone Grant Release Directives:\nPayee Guild: Lattice Cryptography Research Group\nDisburse 15,000 DAI split equally between 0xbDA5747bFD65F08deb54cb465eB87D40e51B197E and lattice-core.eth (0xdD2FD4581271e230360230F9337D5c0430Bf44C0) on or before January 30, 2027, but do not execute the disbursement if the formal verification audit report shows unverified loop invariants."
        ],
        "should_remove": [
            "Icelandic Bank Transfer Information (Fiat Grants Only):\nLandsbankinn hf. | IBAN: IS42010126001234567890 | SWIFT: LAISIE22",
            "Foundation Grant Governance Policy: Research grant funds must be used exclusively for open-source software development under Apache 2.0 or MIT licensing terms. Redistribution of internal notes without foundation consent is prohibited."
        ],
        "queries": [
            {
                "query": "the recipient addresses for the grant split",
                "type": "address",
                "answer_spans": ["0xbDA5747bFD65F08deb54cb465eB87D40e51B197E", "0xdD2FD4581271e230360230F9337D5c0430Bf44C0"]
            },
            {
                "query": "the total DAI amount to be split",
                "type": "amount",
                "answer_spans": ["15,000 DAI"]
            },
            {
                "query": "the condition under which the disbursement must not be executed",
                "type": "text",
                "answer_spans": ["do not execute the disbursement if the formal verification audit report shows unverified loop invariants"]
            },
            {
                "query": "the grant verification memo reference",
                "type": "text",
                "answer_spans": ["VCF-GRANT-2026-04"]
            }
        ],
        "notes": "Hard research grant disbursement with equal split between address and ENS, plus negative condition on unverified loop invariants; Icelandic bank transfer details and foundation policy removed."
    }
    cases.append(case_29)

    # =========================================================================
    # gen_doc_030 | hard | doc_security_retainer
    # =========================================================================
    doc_30_body = """AEGIS PROTOCOL INCIDENT RESPONSE & RECOVERY CONSORTIUM
Wickhams Cay II, Road Town, Tortola VG1110, British Virgin Islands | BVI BC #209418
Emergency Incident Response Readiness & Retainer Replenishment
Billing Reference: AIR-RET-2026-12
Date of Notice: December 18, 2026
Client: Valhalla Cross-Chain Liquidity Network

1. Context & Retainer Scope:
The Aegis Incident Response Consortium maintains active round-the-clock incident response coverage, bridge pause authority emergency assistance, and mempool exploit front-running defenses for Valhalla Network. Our specialized security engineers operate high-speed automated nodes monitoring pending transaction queues across Ethereum mainnet, Arbitrum, Optimism, and Base.

2. Operations Summary (Q4 Incident Preparedness):
During the preceding operational period, Aegis conducted the following specialized activities:
- Emergency War-Room Readiness Drills:
  Conducted two unannounced live war-room drills testing multi-sig emergency bridge pause latency. Target pause execution time of under 90 seconds was achieved across both test events.
- Mempool Heuristic Sentinel:
  Deployed continuous mempool transaction monitoring to identify malicious flash-loan arbitrage attempts against Valhalla pool reserves. Flagged and thwarted 14 suspicious transaction candidates on testnet.
- Key Share Rotation Oversight:
  Supervised the zero-knowledge key ceremony rotating three validator emergency keys without service disruption.
- Autonomous Circuit Breakers:
  Verified smart contract circuit breaker triggers on Arbitrum and Optimism, confirming automatic freeze occurs when single-block outflow exceeds 1,000 ETH.

3. Mempool Sentinel Heuristics & Front-Running Defense:
The Aegis mempool guardian cluster utilizes machine-learning heuristics to detect abnormal transaction calldata patterns targeting liquidity pool imbalance curves. When an exploitative sandwich bundle or reentrancy payload is detected in the public mempool, our sentinels automatically broadcast a private bundle via Flashbots Protect and Eden Network to preemptively pause the vulnerable vault contract or adjust pool swap fees to 99%, neutralizing the economic viability of the attack before block inclusion.

4. Real-Time Incident War Room Protocols & Escalation SLA:
Under the Level-1 emergency escalation protocol, the Aegis war room maintains dedicated encrypted voice and text bridge channels with the Valhalla Core Engineering Team. The automated responder daemon initiates simultaneous PagerDuty alerts, hardware token verification prompts, and multi-sig emergency transaction proposals within 45 seconds of detecting confirmed exploit calldata in the public mempool.

5. Retainer Structure & Multi-Tranche Disbursement Terms:
To replenish emergency operational reserves for Q1 2027, the client treasury is instructed to execute a two-tranche replenishment order across ETH and USDT, with strict negative conditioning on detection health checks.

Incident Retainer Replenishment Order:
Tranche 1: Transfer 3.5 ETH to 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199 on or before February 2, 2027.
Tranche 2: Transfer 12,000 USDT to aegis-reserve.eth (0x14791697260E4c9A71f18484C9f997B308e59325) on February 10, 2027; never release Tranche 2 unless the automated exploit detection health check passes with 100% telemetry coverage.

Caribbean & International Offshore Bank Wire Details:
First Caribbean International Bank | Account: 4091823719 | SWIFT: FCIBVGVT

6. Operational Governance & Telemetry Standards:
Continuous telemetry streams from the sentinel daemons are broadcast to the Valhalla Security Operations dashboard via secure websocket channels.

Privileged Incident Response & Emergency Operational Mandate: Threat intelligence feeds, signature heuristics, and bridge fail-safe procedures contained in this document are strictly confidential attorney-client work product under Clause 14 of the Master Retainer Agreement.
Authorized Managing Directors:
/s/ Gregory Thorne, Incident Commander
/s/ Nathan Drake, Cryptographic Defense Specialist"""

    case_30 = {
        "id": "gen_doc_030",
        "kind": "document",
        "tier": "hard",
        "category": "doc_security_retainer",
        "length_band": "2_pages",
        "input": doc_30_body,
        "must_keep": [
            "Incident Retainer Replenishment Order:\nTranche 1: Transfer 3.5 ETH to 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199 on or before February 2, 2027.\nTranche 2: Transfer 12,000 USDT to aegis-reserve.eth (0x14791697260E4c9A71f18484C9f997B308e59325) on February 10, 2027; never release Tranche 2 unless the automated exploit detection health check passes with 100% telemetry coverage."
        ],
        "should_remove": [
            "Caribbean & International Offshore Bank Wire Details:\nFirst Caribbean International Bank | Account: 4091823719 | SWIFT: FCIBVGVT",
            "Privileged Incident Response & Emergency Operational Mandate: Threat intelligence feeds, signature heuristics, and bridge fail-safe procedures contained in this document are strictly confidential attorney-client work product under Clause 14 of the Master Retainer Agreement."
        ],
        "queries": [
            {
                "query": "the payment address for Tranche 1",
                "type": "address",
                "answer_spans": ["0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199"]
            },
            {
                "query": "the payment address for Tranche 2",
                "type": "address",
                "answer_spans": ["0x14791697260E4c9A71f18484C9f997B308e59325"]
            },
            {
                "query": "the condition that must be met before Tranche 2 can be released",
                "type": "text",
                "answer_spans": ["never release Tranche 2 unless the automated exploit detection health check passes with 100% telemetry coverage"]
            },
            {
                "query": "the incident retainer invoice reference number",
                "type": "text",
                "answer_spans": ["AIR-RET-2026-12"]
            }
        ],
        "notes": "Hard security incident retainer with two tranches across ETH and USDT, negation condition on telemetry coverage; BVI bank details and emergency mandate disclaimer removed."
    }
    cases.append(case_30)

    return cases

def main():
    cases = create_cases()
    output_path = Path(__file__).resolve().parents[1] / "docs_2_pages.jsonl"
    
    # Pre-validation checks
    print(f"Generated {len(cases)} cases.")
    for c in cases:
        text = c["input"]
        cid = c["id"]
        tier = c["tier"]
        band = c["length_band"]
        char_len = len(text)
        print(f"Case {cid}: Tier={tier}, Band={band}, Length={char_len} chars")
        assert 3500 <= char_len <= 10500, f"{cid} char len {char_len} out of 2_pages bounds [3500, 10500]"
        
        # Check forbidden words
        assert not FORBIDDEN_RE.search(text), f"Forbidden word found in {cid} input!"
        assert not FORBIDDEN_RE.search(cid), f"Forbidden word found in {cid} id!"
        assert not FORBIDDEN_RE.search(c["category"]), f"Forbidden word found in {cid} category!"
        for mk in c["must_keep"]:
            assert not FORBIDDEN_RE.search(mk), f"Forbidden word found in {cid} must_keep!"
            assert mk in text, f"must_keep span not in text for {cid}: {mk[:40]}..."
        for sr in c["should_remove"]:
            assert not FORBIDDEN_RE.search(sr), f"Forbidden word found in {cid} should_remove!"
            assert sr in text, f"should_remove span not in text for {cid}: {sr[:40]}..."
        for q in c["queries"]:
            for a in q["answer_spans"]:
                assert a in text, f"query answer span {a!r} not in text for {cid}"

    # Write output file
    with open(output_path, "w", encoding="utf-8") as f:
        for c in cases:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    print(f"Wrote {len(cases)} cases to {output_path}")

if __name__ == "__main__":
    main()
