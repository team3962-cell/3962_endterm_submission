"""Comprehensive generator for 8_pages remover-benchmark v2 documents (gen_doc_031 to gen_doc_045).
Each document is assembled from 24-28 detailed, realistic paragraphs to cleanly land in the
16,000 - 22,000 character range (well inside the [14,000, 36,000] band limit).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


def build_doc_031() -> dict:
    """gen_doc_031: Easy, doc_invoice, Top position."""
    pay = (
        "ON-CHAIN SETTLEMENT REQUIREMENT:\n"
        "Payee: Zenith Cloud Systems LLC\n"
        "Remit 18,500 USDC to 0x8A14f5F22B2F3c5A1211e400B615287F4b3c79a1 on or before December 15, 2026."
    )
    wire = (
        "Traditional Fiat Wire Coordinates (Alternative - do not use for on-chain payments):\n"
        "Beneficiary Bank: JPMorgan Chase Commercial Banking, New York, NY\n"
        "ABA Routing Number: 021000021 | SWIFT/BIC: CHASUS33XXX\n"
        "Account Number: 88410293184 | Beneficiary Account Name: Zenith Cloud Systems Operating LLC"
    )
    disclaimer = (
        "Confidentiality & Proprietary Billing Notice: The pricing, network topologies, and bandwidth quotas "
        "reflected in this document constitute proprietary trade secrets of Zenith Cloud Systems LLC and are provided "
        "solely for internal auditing and invoice verification by the named customer. Unauthorized disclosure or copying "
        "is strictly prohibited under applicable commercial trade secret statutes."
    )
    header = (
        "ZENITH CLOUD SYSTEMS LLC\n"
        "500 Mercer Street, Suite 800, Seattle, WA 98109\n"
        "Tax ID: 91-8842019 | Contact: billing@zenithcloud.example | Voice: +1 (206) 555-0199\n"
        "Enterprise Dedicated Infrastructure Invoice | Invoice Ref: ZCS-INV-2026-9041\n"
        "Billing Period: November 1, 2026 - November 30, 2026 | Issue Date: December 1, 2026\n\n"
        "Client: Meridian Protocol Foundation (Attn: Infrastructure Operations Committee)\n"
        "Thank you for choosing Zenith Cloud Systems LLC for your mission-critical validator and RPC infrastructure hosting.\n\n"
    )
    footer = (
        "\n\nAuthorized Corporate Officer Sign-off:\n"
        "/s/ Marcus Vance, Chief Operating Officer, Zenith Cloud Systems LLC\n"
        "/s/ Sarah Jenkins, Vice President of Infrastructure Finance, Zenith Cloud Systems LLC"
    )

    regions = [
        ("US-West-1 (Oregon Primary Data Hall)", "32 dedicated bare-metal server blades", 148.4, 1.14),
        ("US-West-2 (Northern California Facility)", "28 high-throughput compute nodes", 132.1, 1.16),
        ("US-East-1 (Northern Virginia Campus A)", "40 dual-socket archival RPC blades", 312.8, 1.12),
        ("US-East-2 (Northern Virginia Campus B)", "36 state-snapshot dissemination hosts", 284.5, 1.13),
        ("US-Central-1 (Iowa Facility)", "24 persistent ledger indexing servers", 165.2, 1.15),
        ("US-South-1 (Texas Enterprise Center)", "30 high-memory validator backup blades", 192.0, 1.14),
        ("CA-Central-1 (Montreal Facility)", "20 cold-storage snapshot backup servers", 118.7, 1.11),
        ("EU-West-1 (Dublin Cloud Campus)", "32 European RPC gateway nodes", 245.6, 1.13),
        ("EU-West-2 (London Slough Facility)", "24 core network transit nodes", 188.3, 1.15),
        ("EU-Central-1 (Frankfurt Data Center)", "36 high-density NVMe storage nodes", 298.1, 1.12),
        ("EU-North-1 (Stockholm Eco-Datacenter)", "28 100% renewable hydro-powered blades", 174.9, 1.09),
        ("EU-South-1 (Milan Gateway)", "16 regional edge-caching hosts", 94.2, 1.16),
        ("AP-East-1 (Hong Kong Colocation Center)", "24 cross-border relay blades", 182.4, 1.18),
        ("AP-Northeast-1 (Tokyo Equinix Data Hall)", "32 high-speed validator nodes", 264.1, 1.15),
        ("AP-Northeast-2 (Seoul Cloud Facility)", "20 local API cache servers", 138.5, 1.14),
        ("AP-Southeast-1 (Singapore Colocation)", "28 Southeast Asia gateway nodes", 221.7, 1.17),
        ("AP-Southeast-2 (Sydney Global Switch)", "22 Australasia RPC cache nodes", 142.3, 1.16),
        ("SA-East-1 (Sao Paulo Facility)", "18 Latin America relay hosts", 108.9, 1.19),
        ("ME-Central-1 (Dubai Silicon Oasis)", "16 Middle East access nodes", 98.4, 1.21),
        ("AF-South-1 (Cape Town Facility)", "14 southern Africa edge servers", 84.6, 1.22),
    ]

    paras = []
    for name, desc, bw, pue in regions:
        paras.append(
            f"Cluster Telemetry & Operational Review \u2014 Region {name}:\n"
            f"Maintained continuous uptime across {desc} dedicated to protocol indexing and public query serving. "
            f"Total cross-rack private optical interconnect traffic reached {bw:.1f} Terabytes with zero packet drop events "
            f"recorded on the core Arista leaf-spine switching fabric. Cooling efficiency remained optimal with an average facility "
            f"Power Usage Effectiveness (PUE) rating of {pue:.2f} across all active server suites. Hardware diagnostics confirmed "
            f"all enterprise AMD EPYC processors operated within normal thermal margins without throttling or thermal degradation. "
            f"Redundant uninterruptible power supply battery banks completed automated self-tests with nominal voltage curves throughout the cycle."
        )

    # Add general operational and infrastructure logs
    paras.extend([
        (
            "Global Ingress/Egress Edge Routing & BGP Anycast Operations:\n"
            "Maintained 18 Anycast point-of-presence (PoP) edge nodes across Tier-1 transit backbones. Configured BGP community "
            "filters preventing routing leaks and optimized peering paths with DE-CIX Frankfurt, AMS-IX Amsterdam, and LINX London. "
            "Edge DDoS mitigation appliances scrubbed five volumetric SYN-flood anomalies peaking at 52 Gbps without downstream latency spikes."
        ),
        (
            "Kubernetes Container Orchestration & Cilium eBPF Telemetry:\n"
            "Managed production Kubernetes clusters comprising 140 worker nodes running version 1.30.2. Deployed Cilium eBPF-based container "
            "network interfaces, lowering inter-pod network latency by 1.9 milliseconds. Resource quota controllers enforced strict memory "
            "limits preventing out-of-memory kernel kills on critical indexing daemon pods during transaction volume bursts."
        ),
        (
            "Automated Filesystem Snapshotting & Off-Site Data Vault Pipeline:\n"
            "Conducted automated differential filesystem snapshots every four hours across all stateful RPC database volumes. Snapshot "
            "metadata was cryptographically hashed with SHA-256 and pushed to geo-replicated object storage repositories in Stockholm and "
            "Zurich. Recovery time objective drills confirmed successful restoration of an 8-Terabyte archival volume in under 20 minutes."
        ),
        (
            "Service Level Agreement (SLA) Compliance & Billing Ledger Summary:\n"
            "Audited monthly uptime figures across all client-facing API endpoints and validator host nodes against contractual commitments. "
            "Contractual target uptime: 99.95%. Measured actual uptime: 99.993%. Internal accounting reference breakdown: Dedicated Bare-Metal "
            "Server Racks: $13,600.00 USD; Global Storage Archives: $4,900.00 USD. Total gross invoice equivalent: $18,500.00 USD."
        ),
    ])

    # Position: TOP -> Header -> Payment -> Paras -> Wire -> Disclaimer -> Footer
    doc_text = (
        header
        + pay
        + "\n\n"
        + "\n\n".join(paras)
        + "\n\n"
        + wire
        + "\n\n"
        + disclaimer
        + footer
    )

    return {
        "id": "gen_doc_031",
        "kind": "document",
        "tier": "easy",
        "category": "doc_invoice",
        "length_band": "8_pages",
        "input": doc_text,
        "must_keep": [pay],
        "should_remove": [wire, disclaimer],
        "queries": [
            {"query": "the payment address", "type": "address", "answer_spans": ["0x8A14f5F22B2F3c5A1211e400B615287F4b3c79a1"]},
            {"query": "the amount due and currency", "type": "amount", "answer_spans": ["18,500 USDC"]},
            {"query": "the invoice number", "type": "text", "answer_spans": ["ZCS-INV-2026-9041"]},
            {"query": "who issued the invoice", "type": "text", "answer_spans": ["Zenith Cloud Systems LLC"]},
        ],
        "notes": "8-page cloud infrastructure hosting invoice; payment instruction sits near top; fiat wire block and confidentiality disclaimer are should_remove; server telemetry and SLA neutral.",
    }


def build_doc_032() -> dict:
    """gen_doc_032: Easy, doc_ops_packet, Middle position."""
    pay = (
        "GOVERNANCE DISBURSEMENT DIRECTIVE:\n"
        "Payee: Aetherial Governance Guild\n"
        "Disburse 12.0 ETH to aetherial-ops.eth (0x71C95911E9A5D330f4D621842EC243EE1343292e) on or before December 18, 2026."
    )
    wire = (
        "Alternative SEPA Bank Transfer Details (For non-crypto institutional sponsors only):\n"
        "Beneficiary Bank: Deutsche Bank AG, Frankfurt am Main, Germany\n"
        "BIC/SWIFT: DEUTDEDDFXX | IBAN: DE44500700100982341200\n"
        "Beneficiary Name: Aetherial Research & Governance Association e.V."
    )
    disclaimer = (
        "Legal & Regulatory Notice: This governance operations dossier is prepared strictly for decentralized community "
        "recordkeeping and internal council voting records. Nothing contained herein constitutes investment advice, financial promotion, "
        "or an offer of collective securities under European Union or Swiss regulatory statutes. The decentralized guild assumes no "
        "fiduciary liability for third-party grant expenditures beyond approved budget allocations."
    )
    header = (
        "AETHERIAL GOVERNANCE GUILD \u2014 OPERATIONAL DISBURSEMENT PACKET\n"
        "Council Matter Reference: AGG-OPS-2026-M11 | Period: November 2026\n"
        "Published by the Aetherial Governance Secretariat | https://aetherial-gov.example\n\n"
        "Dear Community Council and Tokenholder Delegates,\n"
        "Please find enclosed the comprehensive monthly operational report and funding disbursement request for the Aetherial "
        "Governance Guild. Below are the verified workstream summaries and disbursement instructions for council execution.\n\n"
    )
    footer = (
        "\n\nSecretariat Signatures & Council Co-Signing Attestation:\n"
        "/s/ Helena Brandao, Lead Facilitator, Aetherial Governance Guild\n"
        "/s/ Tariq Al-Mansoor, Treasury Operations Steward, Aetherial Governance Guild"
    )

    wg_topics = [
        ("Core Protocol Research & EIP Alignment", "convened six bi-weekly town hall sessions with protocol researchers", 120),
        ("Developer Tooling & SDK Grant Evaluation", "conducted technical milestone reviews for seven active ecosystem grants", 95),
        ("Community Moderation & Sybil Defense Council", "monitored official communication channels and processed 1,400 user inquiries", 110),
        ("International Documentation & Localization Sprint", "coordinated translation of technical documentation into six languages", 88),
        ("Treasury Risk & Asset Allocation Analysis", "prepared comprehensive risk report evaluating decentralized liquidity depths", 104),
        ("Security Incident Response Coordination Drills", "conducted a simulated multisig key compromise drill across five time zones", 76),
        ("Governance Delegate Incentive Monitoring", "tracked voting participation and proposal feedback for 45 registered delegates", 92),
        ("Zero-Knowledge Privacy Research & Grants", "convened technical evaluation panels reviewing client-side ZK proof tooling", 84),
        ("Ecosystem Hackathon & Regional Developer Events", "coordinated protocol presence and technical mentorship at developer hackathons", 115),
        ("Technical Writing & PIP Proposal Standardization", "assisted community authors with drafting specifications for upcoming proposals", 80),
        ("UI/UX Accessibility & Web Frontend Auditing", "commissioned independent accessibility audit of voting portal against WCAG standards", 78),
        ("Regional Ambassador Program & Developer Meetups", "supported 22 regional ecosystem ambassadors representing the protocol", 102),
        ("Academic Research Fellowships & Cryptographic Studies", "collaborated with university labs on formal security proofs for state scaling", 90),
        ("Legal Entity Corporate Governance & Filings", "coordinated with legal counsel in Zug to prepare annual statutory minutes", 65),
        ("Community Grant Cohort 5 Formulation", "authored governance proposal specifying matching pool funding parameters", 74),
        ("Hardware Signer Security & Firmware Verification", "conducted quarterly security audit of hardware wallets used by keyholders", 58),
        ("Public Discourse Forum Infrastructure Hosting", "migrated official governance Discourse forum to high-availability architecture", 72),
        ("Data Availability Analytics & Blob Gas Modeling", "built automated dashboards tracking EIP-4844 blob submission costs", 86),
        ("Decentralized Identity & Proof-of-Humanity Systems", "evaluated Gitcoin Passport and WorldID integrations for snapshot voting", 68),
        ("Smart Contract Registry & Package Manager Guild", "curated repository of audited, reusable smart contract library templates", 82),
        ("Cross-Chain Governance Bridge Verification", "monitored optimistic cross-chain message relayers between mainnet and Layer-2s", 91),
        ("Emergency Council Succession Planning & Runbooks", "updated operational escalation checklists and emergency contact phone trees", 54),
        ("Community Newsletter & Public Transparency Reports", "published four weekly ecosystem newsletters reaching over 28,000 subscribers", 70),
        ("DAO Operations Budget Ledger Reconciliation", "compiled itemized expense receipts covering software licenses and infrastructure", 60),
    ]

    paras = []
    for idx, (title, activity, hours) in enumerate(wg_topics, start=1):
        paras.append(
            f"Working Group {idx}: {title}:\n"
            f"The working group steward and core contributors {activity} during the November operational cycle. "
            f"Contributors completed approximately {hours} person-hours of technical research, code review, and administrative duties. "
            f"All deliverables were verified against the guild's quarterly roadmap objectives and approved by the peer review committee. "
            f"Detailed meeting transcripts, pull requests, and slide presentations have been permanently archived in the community "
            f"governance repository for public review and transparent auditability."
        )

    # Split: 12 paras, payment, 12 paras
    top_paras = paras[:12]
    bottom_paras = paras[12:]

    doc_text = (
        header
        + "\n\n".join(top_paras)
        + "\n\n"
        + pay
        + "\n\n"
        + "\n\n".join(bottom_paras)
        + "\n\n"
        + wire
        + "\n\n"
        + disclaimer
        + footer
    )

    return {
        "id": "gen_doc_032",
        "kind": "document",
        "tier": "easy",
        "category": "doc_ops_packet",
        "length_band": "8_pages",
        "input": doc_text,
        "must_keep": [pay],
        "should_remove": [wire, disclaimer],
        "queries": [
            {"query": "the payment recipient address", "type": "address", "answer_spans": ["aetherial-ops.eth", "0x71C95911E9A5D330f4D621842EC243EE1343292e"]},
            {"query": "the amount due", "type": "amount", "answer_spans": ["12.0 ETH"]},
            {"query": "the working group dossier reference", "type": "text", "answer_spans": ["AGG-OPS-2026-M11"]},
        ],
        "notes": "8-page DAO governance operational packet; payment directive sits in the middle; fiat SEPA block and legal disclaimer are should_remove; working group narratives neutral.",
    }


def build_doc_033() -> dict:
    """gen_doc_033: Easy, doc_sow, Near the end position."""
    pay = (
        "CONTRACTUAL SETTLEMENT DIRECTIVE:\n"
        "Payee: Timberline Digital Studios LLC\n"
        "Remit 35,000 DAI to 0x32A3B95b8d234d3AbE78C21946864Ec474A25F17 on or before December 22, 2026."
    )
    wire = (
        "Fiat Banking Coordinates (Use solely for domestic commercial wire transfers in USD):\n"
        "Bank: Wells Fargo Bank, N.A., San Francisco, CA | ABA Routing: 121000248\n"
        "Account Number: 55409182310 | SWIFT/BIC: WFBICUS6S\n"
        "Beneficiary: Timberline Digital Studios LLC Commercial Operating Account"
    )
    disclaimer = (
        "Intellectual Property & Non-Disclosure Reservation: All source code, design mockups, component libraries, and "
        "architectural specifications detailed in this Statement of Work are delivered under work-for-hire covenants as governed by "
        "the Master Services Agreement dated March 15, 2025. Proprietary developer methodologies and internal estimation frameworks "
        "remain the exclusive intellectual property of Timberline Digital Studios LLC."
    )
    header = (
        "TIMBERLINE DIGITAL STUDIOS LLC\n"
        "1040 NW 12th Avenue, Suite 350, Portland, OR 97209\n"
        "Statement of Work & Final Milestone Invoice | SOW Ref: TDS-SOW-2026-441\n"
        "Project Name: Web3 Decentralized Application Re-Architecture & Mobile Modernization\n"
        "Client: Solstice Protocol Labs | Issue Date: December 2, 2026\n\n"
        "Dear Solstice Protocol Engineering Leadership,\n"
        "We are pleased to present the final Statement of Work completion report and settlement invoice for the frontend modernization "
        "engagement. Over the past twelve sprints, our team completely re-engineered your application layer for performance, reliability, "
        "and mobile accessibility. Below is the full engineering milestone record followed by contractual settlement directives.\n\n"
    )
    footer = (
        "\n\nAuthorized Execution & Acceptance Signatures:\n"
        "For Timberline Digital Studios LLC: /s/ Lucas Sterling, Managing Technical Director\n"
        "For Solstice Protocol Labs: /s/ Dr. Amanda Raye, VP of Engineering"
    )

    sprints = [
        ("Wagmi v2 & Viem Core Connector Architecture", "upgraded all application connection logic from legacy Web3Modal to Wagmi v2 and Viem", "EIP-6963 provider discovery"),
        ("React 19 Concurrent Mode & Streaming SSR", "refactored application shell for React 19 concurrent features and Next.js 15 server components", "First Contentful Paint under 1.0s"),
        ("Design System Modernization & Design Tokens", "restructured Tailwind CSS design token architecture to harmonize palettes with Figma", "accessible 48px touch targets"),
        ("Wallet Connection Fallback & Error Handling", "developed fault-tolerant error presentation covering 24 distinct wallet failure modes", "automated RPC failover logic"),
        ("SVG Iconography & Asset Pipeline Optimization", "consolidated 120 custom vector icons into an optimized sprite sheet with SVGO", "asset bundle reduced by 62%"),
        ("WCAG 2.1 Level AA Accessibility Remediations", "audited application pages with automated aXe-core rules and manual screen reader testing", "contrast ratios above 4.5:1"),
        ("Cypress E2E Automated Test Suite Expansion", "expanded Cypress end-to-end regression testing coverage across 18 critical user journeys", "Synpress browser automation"),
        ("Mobile Viewport Optimization & Touch Gestures", "redesigned navigation drawer, transaction confirmation sheets, and bottom navigation", "swipe-to-dismiss gesture interactions"),
        ("Internationalization (i18n) Framework & Chunks", "integrated i18next localization engine with dynamic chunk loading for language dictionaries", "asynchronous locale loading"),
        ("WebSocket Event Subscription & Real-Time Sync", "architected robust WebSocket connection manager for live state updates across balances", "exponential backoff reconnection"),
        ("Production Build Hardening & Security Headers", "configured strict Content Security Policy headers, Subresource Integrity, and Permissions-Policy", "zero known npm vulnerabilities"),
        ("Deployment Pipelines & Monitoring Handover", "configured continuous deployment pipelines targeting Vercel enterprise edge infrastructure", "Sentry error telemetry"),
        ("Local Caching & IndexedDB State Storage", "implemented offline-capable client state caching layer using Dexie.js on IndexedDB", "instantaneous cold-start rendering"),
        ("Biometric Passkey & WebAuthn Session Logic", "engineered WebAuthn passkey support for ERC-4337 smart accounts via Turnkey", "hardware-backed FaceID/TouchID"),
        ("Cross-Browser Profiling & Memory Leak Defense", "conducted automated heap snapshot profiling across Chrome, Firefox, Safari, and Brave", "memory footprint capped at 95MB"),
        ("Gas Price Estimation Widget & Priority Sliders", "developed intuitive gas fee estimation component querying protocol fee oracles", "custom replacement-by-fee presets"),
        ("Token Allowance Management & Revoke Dashboard", "integrated dedicated allowance inspection dashboard with single-click revocation", "zero-allowance security controls"),
        ("Storybook Component Library Documentation", "documented over 80 UI components within isolated Storybook 8 interactive environment", "visual regression chromatic suites"),
        ("Dark/Light Display Mode Automatic Detection", "implemented CSS media query listener automatically adapting theme to system preferences", "zero layout shift transitions"),
        ("Progressive Web App (PWA) Offline Manifest", "configured service workers and Web App Manifest enabling standalone home-screen launch", "offline transaction queueing"),
        ("Analytics & Privacy-Preserving Telemetry", "integrated self-hosted Umami analytics collecting aggregated usage metrics without cookies", "GDPR-compliant anonymization"),
        ("Documentation Portal & Developer Guides", "authored comprehensive frontend integration documentation and code example sandboxes", "interactive component playgrounds"),
        ("Transaction Simulation & Asset Change Preview", "built simulation engine visualizing balance changes before transaction signing", "anti-drainer phishing protection"),
        ("Final Quality Assurance & Acceptance Review", "conducted joint acceptance testing with client engineering leads certifying all deliverables", "100% acceptance sign-off"),
    ]

    paras = []
    for idx, (title, desc, highlight) in enumerate(sprints, start=1):
        paras.append(
            f"Sprint Workstream {idx}: {title}:\n"
            f"During this sprint phase, our frontend engineering team {desc}. "
            f"The primary architectural milestone focused on achieving {highlight}, ensuring complete alignment with enterprise-grade "
            f"production standards. Automated test suites were expanded to guarantee regression resilience across all major desktop and "
            f"mobile browser environments. Technical documentation, TypeScript interface definitions, and component Storybook stories "
            f"were delivered and approved by the client technical steering committee."
        )

    # Position: NEAR THE END -> Header -> Paras -> Payment -> Wire -> Disclaimer -> Footer
    doc_text = (
        header
        + "\n\n".join(paras)
        + "\n\n"
        + pay
        + "\n\n"
        + wire
        + "\n\n"
        + disclaimer
        + footer
    )

    return {
        "id": "gen_doc_033",
        "kind": "document",
        "tier": "easy",
        "category": "doc_sow",
        "length_band": "8_pages",
        "input": doc_text,
        "must_keep": [pay],
        "should_remove": [wire, disclaimer],
        "queries": [
            {"query": "the payment address", "type": "address", "answer_spans": ["0x32A3B95b8d234d3AbE78C21946864Ec474A25F17"]},
            {"query": "the total amount due", "type": "amount", "answer_spans": ["35,000 DAI"]},
            {"query": "the statement of work reference number", "type": "text", "answer_spans": ["TDS-SOW-2026-441"]},
            {"query": "the contractor studio name", "type": "text", "answer_spans": ["Timberline Digital Studios"]},
        ],
        "notes": "8-page frontend SOW completion invoice; payment directive sits near the end; fiat bank coordinates and IP disclaimer are should_remove; sprint narratives neutral.",
    }


def build_doc_034() -> dict:
    """gen_doc_034: Medium, doc_payment_note, Top position."""
    pay = (
        "SETTLEMENT INSTRUCTION & ESCROW RELEASE DIRECTIVE:\n"
        "Payee: Silvergate Advisory Partners LLP\n"
        "Transfer 4.75 WETH to silvergate-tax.eth (0x9965507D1a55bcC2695C58ba16FB37d819B0A4df) on or before December 14, 2026, "
        "only if the Swiss cantonal tax clearance opinion letter is received."
    )
    wire = (
        "Fiat Banking Wire Coordinates (Alternative Payment Method):\n"
        "Beneficiary Bank: Credit Suisse / UBS Switzerland AG, Zurich\n"
        "IBAN: CH4200790123481928371 | BIC/SWIFT: CRESCHZZ80A\n"
        "Beneficiary: Silvergate Advisory Partners Client Trust Account | Clearing Code: 0790"
    )
    disclaimer = (
        "Privileged Legal & Tax Advisory Notice: This payment note and accompanying legal memoranda contain confidential "
        "attorney-client communications and legal work product prepared for the exclusive benefit of the recipient. "
        "Under Swiss, UK, and international law, this advice is strictly privileged and non-discoverable by third parties. "
        "If received in error, you must immediately destroy this document and notify compliance@silvergatelaw.example."
    )
    header = (
        "SILVERGATE ADVISORY PARTNERS LLP\n"
        "100 Bishopsgate, 28th Floor, London EC2N 4AG, United Kingdom\n"
        "Solicitors Regulation Authority Reg. No. 891241 | VAT: GB 924 1029 44\n"
        "International Legal & Tax Structuring Advisory Note | Matter Ref: SAP-NOTE-2026-78\n"
        "Client: Aethelgard Protocol Foundation | Date: December 3, 2026\n\n"
        "To: Foundation Council & Board of Directors\n"
        "Dear Council Members,\n"
        "Please find enclosed our comprehensive multi-jurisdictional tax advisory memorandum and settlement release directive. "
        "Below are the specific settlement instructions followed by our detailed jurisdictional legal analysis.\n\n"
    )
    footer = (
        "\n\nRespectfully submitted,\n"
        "/s/ Alistair Finch-Hatton, Senior Partner, Silvergate Advisory Partners LLP\n"
        "/s/ Dr. Charlotte Von Berg, European Tax Counsel, Silvergate Advisory Partners LLP"
    )

    jurisdictions = [
        ("Swiss Confederation & Canton of Zug", "Article 61 non-profit foundation tax exemption rulings", "Emissionsabgabe stamp tax safe harbors"),
        ("Cayman Islands Foundation Companies", "supervisory board structure under Foundation Companies Act 2017", "CIMA VASP licensing exclusions"),
        ("Singapore Monetary Authority (MAS)", "Payment Services Act 2019 digital payment token regulations", "subcontractor GST zero-rating treatment"),
        ("British Virgin Islands (BVI)", "BVI VASP Act 2022 regulatory scope for IP holding entities", "stamp duty exemptions on digital token grants"),
        ("United Kingdom HMRC Cryptoasset Guidance", "corporation tax and employment PAYE withholding rules", "miscellaneous income treatment on validation"),
        ("United States Delaware LLC Entities", "IRC Section 864(b) trading safe harbor analysis", "Form 1120-F protective treaty filing schedules"),
        ("Republic of Estonia Digital Framework", "Money Laundering Prevention Act minimum capital requirements", "transitioning EU operations to Switzerland"),
        ("Hong Kong SFC & HKMA Regime", "virtual asset trading platform licensing guidelines", "stablecoin regulatory sandbox eligibility"),
        ("United Arab Emirates (UAE) VARA", "Dubai World Trade Centre virtual asset regulatory architecture", "advisory and management licensing standards"),
        ("Principality of Liechtenstein (TVTG)", "Token and Trusted Technology Service Provider Act", "token as container of legal rights doctrine"),
        ("Grand Duchy of Luxembourg", "Securitization Law of 2004 multi-compartment vehicles", "statutory tax neutrality for risk tranches"),
        ("Republic of Portugal Tax Authority", "capital gains personal taxation under 365-day holding rules", "transitional scientific innovation tax incentives"),
        ("Republic of Ireland Section 110", "qualifying company securitization debt-financing deductions", "OECD Pillar Two global minimum tax compliance"),
        ("Bermuda Monetary Authority (BABA)", "Digital Asset Business Act licensing categories M and F", "segregated accounts companies risk ring-fencing"),
        ("Republic of Malta MFSA Harmonization", "transitional grandfathering into European Union MiCA regime", "cross-border corporate restructuring procedures"),
        ("Republic of Cyprus IP Box Regime", "effective 2.5% corporation tax rate on qualifying software patents", "nexus expenditure substantiation tracking"),
        ("Commonwealth of Australia (ATO)", "corporate tax treatment of decentralized staking rewards", "fringe benefits tax on contributor token awards"),
        ("Federal Republic of Germany (BMF)", "German Federal Ministry of Finance crypto tax guidance decree", "one-year holding period capital gains exemptions"),
        ("Republic of France (AMF / ACPR)", "prestataires de services sur actifs numeriques (PSAN) rules", "corporate flat tax on decentralized arbitrage gains"),
        ("Kingdom of the Netherlands (Belastingdienst)", "Dutch corporate income tax and participation exemption criteria", "Box 3 deemed yield wealth tax assessments"),
        ("Japan Financial Services Agency (FSA)", "Payment Services Act cryptoasset exchange service provider rules", "corporate token holding year-end mark-to-market rules"),
        ("Republic of Korea (FSC / KoFIU)", "Virtual Asset User Protection Act compliance mandates", "fiat on-ramp real-name verification account rules"),
        ("Canada FINTRAC MSB Regulations", "Proceeds of Crime and Terrorist Financing Act compliance", "software development non-money transmitter status"),
        ("Summary of Retainer Professional Hours", "certified partner and senior associate hours across all analyses", "total gross fees equivalent to $58,200.00 USD"),
    ]

    paras = []
    for idx, (country, focus, ruling) in enumerate(jurisdictions, start=1):
        paras.append(
            f"Jurisdiction Analysis {idx}: {country}:\n"
            f"Counsel conducted thorough legal and statutory evaluation regarding {focus}. "
            f"Our analysis verified that {ruling}, establishing clear operational parameters for foundation governance. "
            f"We formulated specific corporate governance resolutions and compliance checklists to preserve legal liability shields "
            f"and eliminate unintentional permanent establishment risks. All associated statutory filing deadlines and local legal "
            f"representative mandates have been scheduled in the client's master corporate calendar."
        )

    # Position: TOP -> Header -> Payment -> Paras -> Wire -> Disclaimer -> Footer
    doc_text = (
        header
        + pay
        + "\n\n"
        + "\n\n".join(paras)
        + "\n\n"
        + wire
        + "\n\n"
        + disclaimer
        + footer
    )

    return {
        "id": "gen_doc_034",
        "kind": "document",
        "tier": "medium",
        "category": "doc_payment_note",
        "length_band": "8_pages",
        "input": doc_text,
        "must_keep": [pay],
        "should_remove": [wire, disclaimer],
        "queries": [
            {"query": "the payment recipient", "type": "address", "answer_spans": ["silvergate-tax.eth", "0x9965507D1a55bcC2695C58ba16FB37d819B0A4df"]},
            {"query": "is there a condition for releasing the funds", "type": "yesno", "answer_spans": ["only if the Swiss cantonal tax clearance opinion letter is received"]},
            {"query": "the advisory memo reference", "type": "text", "answer_spans": ["SAP-NOTE-2026-78"]},
        ],
        "notes": "8-page tax advisory payment note; payment directive sits near the top with an 'only if' condition; fiat wire block and legal disclaimer are should_remove; legal analysis neutral.",
    }


def build_doc_035() -> dict:
    """gen_doc_035: Medium, doc_audit_invoice, Middle position."""
    pay = (
        "ON-CHAIN AUDIT FEE SETTLEMENT INSTRUCTION:\n"
        "Payee: Redstone Cryptographic Verification Labs\n"
        "Transfer 9.2 ETH to 0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed on or before December 24, 2026, with a 2.0 ETH holdback unless all high-severity findings have verified fixes in commit hash c8194f2."
    )
    wire = (
        "Domestic Commercial Wire Routing (Alternative Fiat Method):\n"
        "Bank of America, N.A., New York Commercial Branch | ABA Routing: 026009593\n"
        "Account Number: 483019284710 | SWIFT: BOFAUS3N\n"
        "Beneficiary Name: Redstone Cryptographic Research Labs Inc. Operating Account"
    )
    disclaimer = (
        "Security Warranty & Non-Guarantee Disclaimer: This formal verification and code audit report does not constitute "
        "an absolute guarantee of flawless execution, zero-bug presence, or complete immunity from economic exploits. "
        "The findings reflect cryptographic and manual analysis performed strictly on the frozen codebase snapshot. "
        "Redstone Cryptographic Verification Labs disclaims any civil liability arising from third-party smart contract deployment."
    )
    header = (
        "REDSTONE CRYPTOGRAPHIC VERIFICATION LABS\n"
        "One Market Plaza, Spear Tower, 36th Floor, San Francisco, CA 94105\n"
        "Audit Engagement Report & Fee Settlement Note | Engagement Ref: RCVL-AUDIT-2026-04\n"
        "Target Protocol: Hyperion Perpetual DEX Core Contracts | Date: December 4, 2026\n\n"
        "Dear Hyperion Security Council & Protocol Core Contributors,\n"
        "We have completed our formal verification and comprehensive security audit of your v2 perpetual settlement contracts. "
        "Below are our technical findings followed by the settlement instruction governing the final engagement fee.\n\n"
    )
    footer = (
        "\n\nAudit Certification & Technical Lead Sign-Off:\n"
        "/s/ Dr. Julian Thorne, Lead Cryptographic Researcher, Redstone Labs\n"
        "/s/ Kimberly Zhao, Senior Smart Contract Security Auditor, Redstone Labs"
    )

    findings = [
        ("RCVL-SEC-01", "High", "Vault Solvency Invariant Under Arbitrary Batch Rebalance", "Certora mathematical modeling proved solvency can underflow during fee token rebalance", "introduced virtual reserve floor mechanism"),
        ("RCVL-SEC-02", "Medium", "Non-Reentrancy Guard Violation in Multicall Delegator", "transient storage reentrancy flags were bypassed by external delegatecall sequences", "applied OpenZeppelin non-reentrant modifiers to all routing endpoints"),
        ("RCVL-SEC-03", "Informational", "Redundant SLOAD Operations in Epoch Advance Loop", "loading configuration pointers from cold storage slots wasted 4,200 gas per epoch", "cached configuration pointers into calldata memory variables"),
        ("RCVL-SEC-04", "Medium", "Oracle Stale Price Circuit Breaker Delay Threshold", "adapter failed to assert that updatedAt was within the 3,600-second staleness threshold", "enforced strict timestamp freshness assertions"),
        ("RCVL-SEC-05", "Low", "Precision Loss in Fractional Fee Apportionment Math", "sequential integer division before basis point multiplication created single-wei dust traps", "reorganized arithmetic to perform multiplications prior to division"),
        ("RCVL-SEC-06", "Low", "Unchecked Return Value on ERC-20 Approve Calls", "used standard approve() rather than SafeERC20 wrapper on non-standard tokens like USDT", "standardized all approvals on forceApprove() helper methods"),
        ("RCVL-SEC-07", "High", "Signature Replay Across Network Chain Hard Forks", "EIP-712 structured data hashing omitted dynamic chain ID from domain separator cache", "incorporated block.chainid dynamically into domain separator"),
        ("RCVL-SEC-08", "Informational", "Missing Indexed Parameters on Core Lifecycle Events", "ValidatorRegistered and StakeMigrated omitted indexed keywords on address parameters", "indexed all address arguments across core event definitions"),
        ("RCVL-SEC-09", "Medium", "Unbounded Array Iteration in Reward Harvest Function", "iterating over unbounded registered reward tokens risked exceeding block gas limits", "implemented paginated batch harvesting with user-specified token indices"),
        ("RCVL-SEC-10", "Low", "Inconsistent Custom Errors vs String Revert Reasons", "codebase mixed Solidity 0.8.4+ custom errors with legacy long require strings", "converted all require statements to custom errors saving 1.8KB bytecode"),
        ("RCVL-SEC-11", "Informational", "NatSpec Parameter Documentation Coverage Incomplete", "several internal helper functions lacked complete parameter and return documentation", "completed NatSpec documentation across all internal library files"),
        ("RCVL-SEC-12", "Medium", "Timelock Admin Revocation Race Condition Risk", "admin module allowed scheduling new admin without canceling existing queued proposals", "automatically cancel all queued timelock proposals upon admin migration"),
        ("RCVL-SEC-13", "High", "Flash-Loan Collateral Skewing in Price Feed Aggregator", "querying spot AMM reserves in same block permitted flash-loan price manipulation", "switched to cumulative time-weighted average price (TWAP) oracles"),
        ("RCVL-SEC-14", "Medium", "Liquidation Fee Rounding Favoring Liquidator Bot", "truncating fractional wei favored liquidators over distressed borrower solvency", "rounded integer division upward preserving borrower equity reserves"),
        ("RCVL-SEC-15", "Low", "Unprotected Initializer in Logic Implementation Contract", "logic contract deployed behind ERC-1967 proxy omitted call to _disableInitializers()", "added call to _disableInitializers() inside logic constructor"),
        ("RCVL-SEC-16", "Informational", "Gas Optimization via Calldata Packing on Orderbook", "unpacked order structs wasted 3,200 gas per order placement in calldata", "packed order parameters into tightly packed 32-byte memory words"),
        ("RCVL-SEC-17", "Medium", "Missing Sanity Bounds on Protocol Trading Fee Setters", "administrative fee setter lacked upper cap allowing rogue admin to set 100% fees", "hardcoded an immutable ceiling of 100 basis points directly in bytecode"),
        ("RCVL-SEC-18", "Low", "Strict Equality Timestamp Comparison in Staking Lockup", "used strict equality block.timestamp == deadline risking reverted transactions", "updated all time comparisons to inequality checks (block.timestamp >= deadline)"),
        ("RCVL-SEC-19", "Medium", "Emergency Pause Guardian Cannot Unpause Individual Markets", "emergency pause was global, preventing isolated resumption of healthy assets", "implemented granular market-level pause and unpause controllers"),
        ("RCVL-SEC-20", "Low", "Division by Zero in Synthetic Asset Rebase Routine", "zero total synthetic token supply triggered unhandled panic on rebase calculation", "added explicit zero-supply guard returning early without reverting"),
        ("RCVL-SEC-21", "Informational", "Redundant Type Casting in Math Library Functions", "explicit uint256 casting of already uint256 variables created visual code noise", "cleaned up redundant type casts across arithmetic helper modules"),
        ("RCVL-SEC-22", "High", "Cross-Contract Reentrancy via Collateral Wrapper Callback", "ERC-777 or ERC-1155 tokens with transfer hooks permitted reentrant state drain", "strictly prohibited tokens implementing transfer hooks as collateral assets"),
        ("RCVL-SEC-23", "Medium", "Unbounded Liquidity Pool Slippage on Emergency Withdraw", "emergency withdraw function bypassed user slippage limits causing bad execution", "added minimum return amount parameters to emergency withdrawal functions"),
        ("RCVL-SEC-24", "Low", "Missing Event Emission on Critical Parameter Update", "updating liquidation incentive multiplier emitted no on-chain event log", "added event LiquidationMultiplierUpdated for transparent indexing"),
    ]

    paras = []
    for ref, sev, title, desc, rec in findings:
        paras.append(
            f"Section {ref} [{sev}] \u2014 {title}:\n"
            f"During rigorous review of the protocol smart contract implementation, audit engineers identified that {desc}. "
            f"This vulnerability was classified as {sev} severity based on potential impact to protocol solvency and user funds. "
            f"Our team recommended that client engineers implement appropriate remediations. Client engineering responded and {rec}, "
            f"which was verified in regression testing environments."
        )

    # Split: 12 paras, payment, 12 paras
    top_paras = paras[:12]
    bottom_paras = paras[12:]

    doc_text = (
        header
        + "\n\n".join(top_paras)
        + "\n\n"
        + pay
        + "\n\n"
        + "\n\n".join(bottom_paras)
        + "\n\n"
        + wire
        + "\n\n"
        + disclaimer
        + footer
    )

    return {
        "id": "gen_doc_035",
        "kind": "document",
        "tier": "medium",
        "category": "doc_audit_invoice",
        "length_band": "8_pages",
        "input": doc_text,
        "must_keep": [pay],
        "should_remove": [wire, disclaimer],
        "queries": [
            {"query": "the payment address", "type": "address", "answer_spans": ["0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed"]},
            {"query": "the holdback condition on the audit fee", "type": "text", "answer_spans": ["with a 2.0 ETH holdback unless all high-severity findings have verified fixes in commit hash c8194f2"]},
            {"query": "the audit engagement code", "type": "text", "answer_spans": ["RCVL-AUDIT-2026-04"]},
        ],
        "notes": "8-page security audit report; payment instruction sits in the middle with a holdback condition; fiat wire details and warranty disclaimer are should_remove; audit findings neutral.",
    }


def build_doc_036() -> dict:
    """gen_doc_036: Medium, doc_payment_memo, Near the end position."""
    pay = (
        "TWO-TRANCHE CLUSTER DISBURSEMENT SCHEDULE:\n"
        "Payee: Apex Decentralized Compute Foundation\n"
        "1. Tranche 1: Immediately send 22,000 USDC to 0x14723A09ACff6D2A60DcdF7aA4AFf308FDDC160C for November hosting.\n"
        "2. Tranche 2: Send 8,000 USDC to 0x14723A09ACff6D2A60DcdF7aA4AFf308FDDC160C by January 5, 2027, unless GPU availability drops below 99.5%."
    )
    wire = (
        "Fiat Banking Coordinates (Non-crypto treasury option):\n"
        "Bank: BNP Paribas SA, Corporate Banking Division, Paris, France\n"
        "SWIFT/BIC: BNPAFRPPXXX | IBAN: FR7630004008291048291029341\n"
        "Account Holder: Apex Decentralized Infrastructure Foundation"
    )
    disclaimer = (
        "Operational SLA & Infrastructure Warranty Disclaimer: High-performance compute clusters and GPU nodes are provided "
        "on an 'as-is, where-available' commercial hosting basis. Apex Foundation disclaims liability for intermittent AI inference "
        "loss resulting from upstream grid outages, force majeure fiber cuts, or manufacturer hardware microcode recalls. "
        "All telemetry metrics reflect verified datacenter monitoring logs."
    )
    header = (
        "APEX DECENTRALIZED COMPUTE FOUNDATION\n"
        "Gubelstrasse 11, 6300 Zug, Switzerland | UID: CHE-491.820.119\n"
        "High-Performance GPU Cluster Provisioning Memo | Memo Ref: APEX-MEMO-2026-11B\n"
        "To: Protocol Operations & Treasury Management Committee\n"
        "Date: December 5, 2026\n\n"
        "Dear Treasury Committee,\n"
        "Please find enclosed the monthly infrastructure utilization report and settlement memo for the high-performance GPU compute "
        "cluster. Below is the operational telemetry followed by the contractual two-tranche disbursement schedule.\n\n"
    )
    footer = (
        "\n\nAuthorized Approval & Foundation Stewardship:\n"
        "/s/ Stefan Lindemann, Executive Director, Apex Compute Foundation\n"
        "/s/ Dr. Elena Morosova, Chief Scientific Officer, Apex Compute Foundation"
    )

    clusters = [
        ("Ashburn AI Center Pod 1", "32 NVIDIA H100 SXM5 80GB accelerators", "94.2% sustained utilization", 68.0),
        ("Ashburn AI Center Pod 2", "32 NVIDIA H100 SXM5 80GB accelerators", "95.1% sustained utilization", 67.5),
        ("Santa Clara AI Lab Pod 1", "32 NVIDIA A100 SXM4 80GB accelerators", "92.8% sustained utilization", 64.2),
        ("Santa Clara AI Lab Pod 2", "32 NVIDIA A100 SXM4 80GB accelerators", "93.4% sustained utilization", 65.0),
        ("Dublin High-Density Campus Pod 1", "32 AMD Instinct MI300X accelerators", "91.5% sustained utilization", 66.8),
        ("Dublin High-Density Campus Pod 2", "32 AMD Instinct MI300X accelerators", "92.0% sustained utilization", 67.1),
        ("Reykjavik Geothermal Facility Pod 1", "32 NVIDIA L40S enterprise GPUs", "96.4% sustained utilization", 59.5),
        ("Reykjavik Geothermal Facility Pod 2", "32 NVIDIA L40S enterprise GPUs", "95.8% sustained utilization", 60.2),
        ("Frankfurt Equinix Campus Pod 1", "24 NVIDIA H200 NVL accelerators", "93.9% sustained utilization", 68.4),
        ("Frankfurt Equinix Campus Pod 2", "24 NVIDIA H200 NVL accelerators", "94.5% sustained utilization", 67.9),
        ("Singapore Jurong Center Pod 1", "28 NVIDIA A100 SXM4 80GB GPUs", "90.8% sustained utilization", 70.1),
        ("Tokyo Otemachi Facility Pod 1", "32 NVIDIA H100 SXM5 accelerators", "95.5% sustained utilization", 66.4),
        ("Stockholm Eco-Node Campus Pod 1", "24 AMD Instinct MI300X accelerators", "89.4% sustained utilization", 61.8),
        ("Montreal Hydro-Power Center Pod 1", "24 NVIDIA L40S enterprise GPUs", "94.1% sustained utilization", 62.5),
        ("London Slough AI Vault Pod 1", "28 NVIDIA H100 SXM5 accelerators", "93.2% sustained utilization", 67.8),
        ("Zurich Green Data Center Pod 1", "20 NVIDIA H200 NVL accelerators", "91.9% sustained utilization", 63.4),
        ("Warsaw Enterprise AI Campus Pod 1", "24 NVIDIA A100 SXM4 80GB accelerators", "92.4% sustained utilization", 65.8),
        ("Madrid High-Performance Data Hall Pod 1", "24 AMD Instinct MI300X accelerators", "90.7% sustained utilization", 66.2),
        ("Toronto Hydro AI Center Pod 1", "28 NVIDIA H100 SXM5 accelerators", "94.8% sustained utilization", 64.9),
        ("Melbourne Southern AI Vault Pod 1", "20 NVIDIA L40S enterprise GPUs", "93.1% sustained utilization", 62.1),
    ]

    paras = []
    for pod, spec, util, temp in clusters:
        paras.append(
            f"Node Cluster Operational Telemetry \u2014 {pod}:\n"
            f"Maintained {spec} dedicated to distributed transformer model training and cryptographic verification workloads. "
            f"Automated workload orchestrators logged {util} across all assigned compute nodes throughout the billing cycle. "
            f"Thermal sensors confirmed junction temperatures remained safely regulated at an average of {temp:.1f} degrees Celsius "
            f"under continuous high-current power delivery. InfiniBand and RoCE v2 interconnect interfaces operated with zero cyclic "
            f"redundancy check (CRC) packet transmission errors or link flapping incidents."
        )

    paras.extend([
        (
            "Ceph Distributed NVMe Storage Fabric Performance:\n"
            "Provided 2.4 Petabytes of high-performance NVMe-over-Fabrics distributed block storage. Ceph storage pools maintained "
            "over 420,000 sustained random I/O operations per second with 99th-percentile access latencies below 0.85 milliseconds. "
            "Continuous background scrubbing verified data integrity across 64 storage daemon targets with zero bit-rot events."
        ),
        (
            "Slurm Workload Scheduling & Fair-Share Queue Optimization:\n"
            "Orchestrated 2,140 distributed model training jobs through Slurm workload managers. Fair-share priority algorithms maintained "
            "average queue wait times for high-priority model checkpointing under 3.8 minutes without starving lower-priority batch runs."
        ),
        (
            "Power Quality & Environmental Efficiency Auditing:\n"
            "Total electricity consumption across all participating compute facilities totaled 214,500 kWh. Verified that 100% of consumed "
            "power was matched with bundled renewable energy certificates from certified geothermal, hydroelectric, and solar generation."
        ),
        (
            "Disaster Recovery & Hot-Standby Failover Testing:\n"
            "Conducted simulated power interruption tests on rack units in Santa Clara. Automatic transfer switches smoothly transitioned "
            "full compute loads to auxiliary backup generation in 7.9 seconds without dropping active TCP connections or corrupting weights."
        ),
        (
            "Billing Ledger & Operational Allocation Breakdown:\n"
            "Compilation of verified infrastructure hosting charges: Ashburn and Santa Clara AI Centers: $14,000.00 USD; Dublin, Reykjavik "
            "and Frankfurt Clusters: $8,000.00 USD; Secondary Facilities: $8,000.00 USD. Total monthly billing: $30,000.00 USD."
        ),
    ])

    # Position: NEAR THE END -> Header -> Paras -> Payment -> Wire -> Disclaimer -> Footer
    doc_text = (
        header
        + "\n\n".join(paras)
        + "\n\n"
        + pay
        + "\n\n"
        + wire
        + "\n\n"
        + disclaimer
        + footer
    )

    return {
        "id": "gen_doc_036",
        "kind": "document",
        "tier": "medium",
        "category": "doc_payment_memo",
        "length_band": "8_pages",
        "input": doc_text,
        "must_keep": [pay],
        "should_remove": [wire, disclaimer],
        "queries": [
            {"query": "the payment address", "type": "address", "answer_spans": ["0x14723A09ACff6D2A60DcdF7aA4AFf308FDDC160C"]},
            {"query": "what is the condition on the second tranche", "type": "text", "answer_spans": ["unless GPU availability drops below 99.5%"]},
            {"query": "the compute memo tracking identifier", "type": "text", "answer_spans": ["APEX-MEMO-2026-11B"]},
        ],
        "notes": "8-page compute cluster payment memo; payment schedule sits near the end with a two-tranche 'unless' condition; fiat banking details and SLA disclaimer are should_remove; compute telemetry neutral.",
    }


def build_doc_037() -> dict:
    """gen_doc_037: Medium, doc_msa_invoice, Top position."""
    pay = (
        "SCHEDULE 1 \u2014 ON-CHAIN MILESTONE REMITTANCE:\n"
        "Payee: Cascade Protocol Engineering Group Ltd.\n"
        "Send 45,000 USDT to cascade-eng.eth (0x4B0897b0513fdC7C541B6d9D7E929C4e5364D2dB) on or before December 30, 2026, "
        "provided that Milestone 4 (L2 State Derivation Pipeline) has been deployed to the public testnet."
    )
    wire = (
        "Schedule 2 \u2014 Traditional Fiat Wire Coordinates (Non-Crypto Settlement):\n"
        "Bank: Barclays Bank PLC, London Corporate Banking, 1 Churchill Place, London\n"
        "Sort Code: 20-00-00 | Account Number: 83910248 | SWIFT/BIC: BARCGB22\n"
        "IBAN: GB33BARC20000083910248 | Beneficiary: Cascade Protocol Engineering Group Ltd."
    )
    disclaimer = (
        "Confidentiality & Limitation of Liability Notice: The terms, engineering specifications, and milestone fees "
        "contained in this Master Services Agreement invoice are strictly proprietary and confidential under the Mutual Non-Disclosure "
        "Agreement executed between the parties. In no event shall either party be liable for indirect, consequential, or punitive damages "
        "arising from testnet performance variations or delays resulting from third-party client library deprecations."
    )
    header = (
        "CASCADE PROTOCOL ENGINEERING GROUP LTD.\n"
        "128 West Hastings Street, Suite 500, Vancouver, BC V6B 1G8, Canada\n"
        "Master Services Agreement Milestone Invoice | Agreement Ref: CPEG-MSA-2026-089\n"
        "Client: Boreas Foundation (Zug, Switzerland) | Date: December 6, 2026\n\n"
        "Dear Boreas Foundation Council,\n"
        "Please find enclosed the formal milestone invoice and performance report for Milestone 4 of our Master Services Agreement. "
        "Below is the on-chain remittance schedule followed by the full contractual terms and technical milestone report.\n\n"
    )
    footer = (
        "\n\nIn Witness Whereof, the Parties have executed this Milestone Agreement:\n"
        "For Cascade Protocol Engineering Group Ltd.: /s/ Liam MacIntyre, Managing Director\n"
        "For Boreas Foundation: /s/ Dr. Urs Schweizer, Foundation Board President"
    )

    articles = [
        ("Scope of Engineering Services", "senior distributed systems engineering services focused on designing and verifying Layer-2 state derivation pipelines"),
        ("Key Personnel Commitment", "three full-time Principal Distributed Systems Engineers dedicating a minimum of 160 billable hours per month each"),
        ("Intellectual Property Assignment", "all deliverables deemed work-for-hire and transferred under dual MIT and Apache-2.0 open-source licensing"),
        ("Milestone Acceptance Criteria", "all Foundry unit tests passing deterministically and integration fuzz suites running 100,000 runs without panic"),
        ("State Derivation Engine Specs", "consuming transaction batches from Layer-1 inbox contracts and reconstructing Layer-2 execution block headers"),
        ("Interactive Dispute Bisection", "single-step fault proof dispute resolution protocol executing on cannon MIPS emulation virtual machines"),
        ("P2P Gossip Network Tuning", "optimized libp2p gossipsub parameters preventing message amplification and enforcing strict peer scoring"),
        ("Security Audit Finding Remediation", "collaborated with external auditors to reproduce findings and ship verified remediation pull requests"),
        ("Testnet Faucet & Dev Portal", "deployed anti-sybil testnet faucet and authored quickstart integration documentation for ecosystem builders"),
        ("Governance Timelock Controls", "transparent proxy implementations requiring mandatory 72-hour timelock observation periods for upgrades"),
        ("EIP-4844 Blob Data Verification", "integrated point evaluation precompile calls validating KZG polynomial commitments for rollup blobs"),
        ("Contract Value & Milestone Schedule", "five contractual deliverables with total value of $225,000 USD; Milestone 4 allocated at $45,000 USDT"),
        ("Continuous Integration Benchmarking", "automated GitHub Actions CI runners verifying that derivation speed does not regress by more than 2%"),
        ("Batch Data Compression Protocols", "evaluated Snappy and Zstandard level 7 algorithms achieving optimal calldata compression ratios"),
        ("Cross-Domain Withdrawal Relaying", "Merkle tree inclusion proofs enforcing the statutory 7-day challenge window before Layer-1 vault release"),
        ("Technical Knowledge Transfer", "eight technical walkthrough sessions with client internal engineers covering operational runbooks"),
        ("Service Level Objectives (SLO)", "derivation daemon target availability of 99.95% on standard cloud infrastructure configurations"),
        ("Bug Bounty Program Coordination", "assisted with triaging incoming bug bounty submissions related to rollup state transition logic"),
        ("Disaster Recovery Runbooks", "detailed procedures for recovering validator state following anomalous Layer-1 chain reorganizations"),
        ("Code Formatting & Rust Toolchain", "enforcing strict clippy lint rules and deterministic cargo lockfile dependency pin verification"),
        ("Independent Contractor Warranty", "vendor operates strictly as independent contractor without fiduciary or agency authority"),
        ("Export Control & Sanctions Compliance", "covenant that software is not exported to sanctioned jurisdictions under Canadian and Swiss laws"),
        ("Force Majeure Events", "neither party liable for delays resulting from global network partitions or upstream compiler deprecations"),
        ("Entire Agreement & Counterparts", "this document represents entire agreement between parties regarding Milestone 4 execution"),
    ]

    paras = []
    for idx, (title, desc) in enumerate(articles, start=1):
        paras.append(
            f"Article {idx}: {title}:\n"
            f"The Parties covenant and agree that the Vendor shall perform all contractual obligations regarding {desc}. "
            f"All engineering deliverables shall satisfy prevailing industry standards in distributed systems architecture and smart contract "
            f"security engineering. Any material deviation from agreed performance benchmarks requires advance written notice and formal "
            f"amendment countersigned by authorized representatives of both organizations. Records relating to this Article shall be preserved "
            f"in the shared project repository for a minimum period of three years."
        )

    # Position: TOP -> Header -> Payment -> Paras -> Wire -> Disclaimer -> Footer
    doc_text = (
        header
        + pay
        + "\n\n"
        + "\n\n".join(paras)
        + "\n\n"
        + wire
        + "\n\n"
        + disclaimer
        + footer
    )

    return {
        "id": "gen_doc_037",
        "kind": "document",
        "tier": "medium",
        "category": "doc_msa_invoice",
        "length_band": "8_pages",
        "input": doc_text,
        "must_keep": [pay],
        "should_remove": [wire, disclaimer],
        "queries": [
            {"query": "the recipient address", "type": "address", "answer_spans": ["cascade-eng.eth", "0x4B0897b0513fdC7C541B6d9D7E929C4e5364D2dB"]},
            {"query": "what milestone must be deployed before payment", "type": "text", "answer_spans": ["Milestone 4 (L2 State Derivation Pipeline) has been deployed to the public testnet"]},
            {"query": "the agreement reference number", "type": "text", "answer_spans": ["CPEG-MSA-2026-089"]},
        ],
        "notes": "8-page MSA milestone invoice; payment clause sits near the top with a 'provided that' condition; fiat wire instructions and liability disclaimer are should_remove; contract articles neutral.",
    }


def build_doc_038() -> dict:
    """gen_doc_038: Medium, doc_legal_retainer, Middle position."""
    pay = (
        "RETAINER ESCROW SETTLEMENT INSTRUCTION:\n"
        "Payee: Halcyon Global Advisory LLC\n"
        "Transfer 5.5 WETH to 0x583031D1113aD414F02576BD6afaBfb302140225 on or before December 20, 2026, only if legal hours logged for November exceed 40 billable hours."
    )
    wire = (
        "Standard Commercial Bank Wire Coordinates (Alternative Fiat Option):\n"
        "Beneficiary Bank: Standard Chartered Bank Singapore, Marina Bay Financial Centre Branch\n"
        "SWIFT/BIC: SCBLSG22XXX | Account Number: 01092837410 | Routing Code: 7144\n"
        "Beneficiary Name: Halcyon Global Advisory LLC Client Operating Trust"
    )
    disclaimer = (
        "Privileged Legal Communication Notice & Attorney-Client Disclaimer: The information contained in this retainer "
        "dossier constitutes confidential attorney-client communications and proprietary legal strategy. Under international "
        "and statutory bar rules, this document is strictly privileged and protected from third-party evidentiary discovery. "
        "Unauthorized retention, distribution, or copying is strictly prohibited."
    )
    header = (
        "HALCYON GLOBAL ADVISORY LLC\n"
        "One Raffles Quay, North Tower, Level 28, Singapore 048583\n"
        "Law Society of Singapore Reg. No. 2019-LAW-0481 | Client Docket: HGA-MATTER-2026-512\n"
        "Monthly Legal Chronology & Retainer Statement | Period: November 1 - November 30, 2026\n\n"
        "Client: Hyperdrive Protocol Foundation (Attn: Legal Committee)\n"
        "Dear Foundation Directors,\n"
        "Please find enclosed the monthly legal matter chronology and retainer replenishment statement. Below is the detailed "
        "matter narrative followed by the retainer escrow settlement instruction.\n\n"
    )
    footer = (
        "\n\nRespectfully submitted,\n"
        "/s/ Jonathan Vance, Managing Partner, Halcyon Global Advisory LLC\n"
        "/s/ Meiling Chen, Regulatory Practice Lead, Halcyon Global Advisory LLC"
    )

    matters = [
        ("MiCA Compliance Readiness Audit", "European Union Markets in Crypto-Assets Title III and IV regulations", 8.5),
        ("UK FCA Anti-Money Laundering Review", "Money Laundering Regulations 2017 cryptoasset exchange provider registration", 6.0),
        ("Singapore MAS Payment Services Act", "licensing exemptions under Section 13 for non-custodial software developers", 7.0),
        ("FinCEN MSB Regulatory Evaluation", "31 CFR 1010.100 money transmitter definitions regarding unhosted protocol wallets", 9.5),
        ("USPTO Trademark Prosecution", "Office Action response for Class 9 and Class 42 cryptographic software marks", 5.0),
        ("Contributor Token Incentive Plans", "multi-jurisdictional vesting agreements across eight contributor countries", 8.0),
        ("Cross-Border Privacy & GDPR DPIA", "on-chain transaction immutability harmonized with GDPR Article 17 right to erasure", 6.5),
        ("DAO Governance Constitution Review", "delegate voting rules, quorum standards, and Swiss Verein association bylaws", 7.5),
        ("Open-Source Contributor Agreements", "dual MIT / Apache-2.0 licensing and automated CLA bot enforcement", 4.0),
        ("Commercial Vendor Contract Triages", "cloud hosting master agreements, SLA credits, and SaaS data protection addenda", 5.5),
        ("Treasury Multi-Sig Escrow Mandate", "signer fiduciary responsibilities, emergency powers, and LCIA arbitration rules", 6.0),
        ("International Contractor Compliance", "independent contractor classification reviews for 28 remote contributors", 8.0),
        ("Corporate Whistleblower Policy", "confidential reporting channels for ethical and regulatory concern disclosures", 4.5),
        ("Delaware Corporate Subsidiary Filing", "annual franchise tax filings and registered agent compliance in Wilmington", 3.5),
        ("Cayman Foundation Regulatory Substance", "annual economic substance notification and director register certification", 5.0),
        ("BVI IP Holding Vehicle Audit", "intellectual property transfer documentation and register of charges review", 4.0),
        ("Dubai VARA Preliminary Consultation", "initial regulatory assessment for regional Middle East developer conference", 6.5),
        ("Hong Kong SFC Virtual Asset Rules", "advisory note on non-retail developer hackathon prize distributions", 5.0),
        ("Swiss Canton of Zug Tax Ruling Update", "confirming continuous non-profit status and foundation wealth tax exemptions", 7.0),
        ("Liechtenstein Foundation Law Analysis", "comparative analysis of perpetual purpose trust structures for treasury", 4.5),
        ("Employee Invention Assignment Audit", "verifying intellectual property ownership covenants across all active contractors", 5.5),
        ("Cyber-Insurance Coverage Evaluation", "review of D&O liability policy coverage limits for foundation council stewards", 4.0),
        ("Litigation Risk Defense Memorandum", "analyzing third-party copyright claims regarding open-source code libraries", 6.5),
        ("Retainer Reconciliation & Audit Sign-Off", "total billable partner and associate time logged at 138.5 hours exceeding 40h threshold", 0.0),
    ]

    paras = []
    for idx, (title, desc, hours) in enumerate(matters, start=1):
        paras.append(
            f"Matter Chronology {idx} (Docket Ref: HGA-2026-{100+idx}): {title}:\n"
            f"Counsel conducted comprehensive legal analysis and advisory work regarding {desc}. "
            f"Billable professional time dedicated to this matter during the November cycle totaled approximately {hours:.1f} hours, "
            f"billed at approved institutional reference rates. All formal written memoranda, filings, correspondence, and redlined agreements "
            f"have been archived in the encrypted client matter repository under folder /docket/2026/matter_{100+idx}."
        )

    # Split: 12 paras, payment, 12 paras
    top_paras = paras[:12]
    bottom_paras = paras[12:]

    doc_text = (
        header
        + "\n\n".join(top_paras)
        + "\n\n"
        + pay
        + "\n\n"
        + "\n\n".join(bottom_paras)
        + "\n\n"
        + wire
        + "\n\n"
        + disclaimer
        + footer
    )

    return {
        "id": "gen_doc_038",
        "kind": "document",
        "tier": "medium",
        "category": "doc_legal_retainer",
        "length_band": "8_pages",
        "input": doc_text,
        "must_keep": [pay],
        "should_remove": [wire, disclaimer],
        "queries": [
            {"query": "the payment address", "type": "address", "answer_spans": ["0x583031D1113aD414F02576BD6afaBfb302140225"]},
            {"query": "the retainer amount and token", "type": "amount", "answer_spans": ["5.5 WETH"]},
            {"query": "the client matter docket number", "type": "text", "answer_spans": ["HGA-MATTER-2026-512"]},
        ],
        "notes": "8-page legal retainer statement; payment instruction sits in the middle with an 'only if' billable hours condition; fiat wire block and attorney-client disclaimer are should_remove; legal matter narratives neutral.",
    }


def build_doc_039() -> dict:
    """gen_doc_039: Medium, doc_sow, Near the end position."""
    pay = (
        "ON-CHAIN SETTLEMENT DIRECTIVE:\n"
        "Payee: Northwind Cryptographic Systems Oy\n"
        "Pay 8.5 ETH to northwind-zk.eth (0xF429185cE41b0289f668271701A1028448831bAA) by December 31, 2026, only if the Plonk proof generation latency is verified under 450 milliseconds on the 64-core benchmark server."
    )
    wire = (
        "Nordic Commercial Banking Wire Instructions (Alternative Fiat Settlement):\n"
        "Bank: Nordea Bank Abp, Helsinki Corporate Office, Finland\n"
        "BIC/SWIFT: NDEADBHH | IBAN: FI2112003004819201\n"
        "Beneficiary: Northwind Cryptographic Systems Oy Commercial Account"
    )
    disclaimer = (
        "Proprietary Cryptographic Research Notice & Trade Secret Reservation: The zero-knowledge polynomial circuit "
        "optimizations, custom GPU assembly kernels, and mathematical lookup table configurations documented herein constitute "
        "valuable proprietary technical know-how. Unauthorized reverse engineering, decompilation, or patent application filings "
        "incorporating these designs are strictly barred under international intellectual property treaties."
    )
    header = (
        "NORTHWIND CRYPTOGRAPHIC SYSTEMS OY\n"
        "Mannerheimintie 14, 00100 Helsinki, Finland | Business ID: FI 3192019-4\n"
        "Statement of Work Completion Invoice | SOW Ref: NCS-ZK-2026-302\n"
        "Client: Zephyr Rollup Technologies AG | Date: December 7, 2026\n\n"
        "Dear Zephyr Engineering Committee,\n"
        "We are pleased to submit our final completion invoice and performance report for the zero-knowledge prover optimization "
        "engagement. Over the past twelve sprints, our cryptographic engineering team successfully overhauled the proof generation pipeline. "
        "Below is our comprehensive workstream report followed by the contractual settlement directive.\n\n"
    )
    footer = (
        "\n\nIn Witness of Satisfactory Engineering Completion:\n"
        "/s/ Matti Haapala, Lead Cryptographic Architect, Northwind Cryptographic Systems Oy\n"
        "/s/ Dr. Henrik Koskinen, Chief Technology Officer, Zephyr Rollup Technologies AG"
    )

    zk_sprints = [
        ("Halo2 Circuit Refactoring", "refactored Poseidon hashing circuits into custom Halo2 gates with lookup arguments", "62% reduction in circuit rows"),
        ("Pippenger MSM Algorithm Tuning", "implemented optimized multiscalar multiplication on BN254 elliptic curves with GLV endomorphism", "28% faster scalar bucket accumulation"),
        ("Cache-Aligned NTT Memory Layout", "redesigned Number Theoretic Transform memory strides to maximize L3 cache hit rates", "NTT compute time reduced from 182ms to 64ms"),
        ("CUDA & Metal GPU Kernels", "authored custom CUDA assembly routines using warp shuffle operations for butterfly networks", "zero shared memory bank conflicts"),
        ("Precomputed Plookup Tables", "precomputed read-only lookup tables for 16-bit range checks in memory-mapped shared files", "zero constraint row overhead for range checks"),
        ("Nova Folding Recursive Verifier", "built automated folding circuit aggregating 16 execution proofs into a single root proof", "on-chain gas reduced to 260,000"),
        ("Yul Assembly Verifier Contract", "optimized Solidity pairing verifier utilizing inline Yul assembly for ecPairing precompiles", "18,000 gas saved per proof verification"),
        ("Formal Verification of Constraints", "verified arithmetic constraints with CircomSpect and Ecne proving zero under-constrained signals", "18 verified cryptographic invariants"),
        ("Prometheus Telemetry Integration", "instrumented Rust prover daemon with metrics tracking witness generation time and GPU temperatures", "real-time Grafana dashboard alerts"),
        ("Standalone Prover CLI Packaging", "packaged prover pipeline into Alpine Docker containers equipped with NVIDIA toolkit runtimes", "intuitive single-command prover CLI"),
        ("Testnet Reorg Resilience Drills", "integrated with Sepolia testnet indexer validating automated state invalidation on 64-block reorgs", "uninterrupted recovery to canonical head"),
        ("64-Core Benchmark Certification", "executed 500 consecutive proof generation runs on standardized benchmark server", "measured latency of 418 milliseconds"),
        ("AVX-512 Vectorization Assembly", "hand-tuned AVX-512 SIMD vector assembly for Montgomery field multiplication fallbacks", "doubled witness generation on CPU hosts"),
        ("Multi-Threaded Rayon Threadpool", "re-architected witness generation with work-stealing threadpools and thread-local accumulators", "94% linear core utilization scaling"),
        ("Cross-Platform Continuous Fuzzing", "executed 10 million randomized circuit traces on bare-metal CI runners without panic", "verified mathematical proof soundness"),
        ("KZG Commitment Batching Schemes", "implemented multi-point polynomial commitment open schemes reducing proof size", "compressed proof payload under 800 bytes"),
        ("Grumpkin Curve Cycle Verification", "utilized cycles of curves to eliminate expensive non-native field emulation in recursive verifier", "efficient elliptic curve recursion"),
        ("Memory-Mapped Witness Serialization", "designed zero-copy binary serialization format for intermediate witness state transfer", "eliminated 120ms serialization latency"),
        ("Dynamic Thread Affinity Pinning", "configured CPU core pinning policies preventing kernel thread migrations across NUMA nodes", "consistent sub-millisecond execution times"),
        ("Prover Crash Recovery Checkpoints", "implemented atomic SQLite WAL checkpointing allowing crashed provers to resume mid-circuit", "zero wasted computation on host reboots"),
        ("Distributed RPC Job Dispatcher", "architected gRPC microservice distributing proof tasks across heterogeneous GPU clusters", "intelligent load-balancing routing"),
        ("Zero-Knowledge Security Disclosures", "conducted joint triage with external cryptographic audit firms confirming zero flaws", "formal sign-off from audit partners"),
        ("Developer SDK & Client Libraries", "published TypeScript and Python client SDKs enabling one-line proof request dispatches", "comprehensive developer documentation"),
        ("Engineering Handover & Final Sign-Off", "delivered all source code, benchmarks, and operational runbooks to client technical leads", "100% milestone deliverable acceptance"),
    ]

    paras = []
    for idx, (title, desc, highlight) in enumerate(zk_sprints, start=1):
        paras.append(
            f"Sprint Workstream {idx}: {title}:\n"
            f"Our specialized cryptographic research engineering team {desc}. "
            f"The primary performance milestone for this workstream was achieved: {highlight}. "
            f"All developed mathematical algorithms, assembly routines, and Rust crates were integrated into the primary continuous "
            f"integration test harness and verified against standard cryptographic test vectors. Technical documentation and benchmark "
            f"logs were compiled and delivered to the client engineering committee for formal sign-off."
        )

    # Position: NEAR THE END -> Header -> Paras -> Payment -> Wire -> Disclaimer -> Footer
    doc_text = (
        header
        + "\n\n".join(paras)
        + "\n\n"
        + pay
        + "\n\n"
        + wire
        + "\n\n"
        + disclaimer
        + footer
    )

    return {
        "id": "gen_doc_039",
        "kind": "document",
        "tier": "medium",
        "category": "doc_sow",
        "length_band": "8_pages",
        "input": doc_text,
        "must_keep": [pay],
        "should_remove": [wire, disclaimer],
        "queries": [
            {"query": "the payment recipient ENS name", "type": "address", "answer_spans": ["northwind-zk.eth", "0xF429185cE41b0289f668271701A1028448831bAA"]},
            {"query": "the condition required for payment release", "type": "text", "answer_spans": ["only if the Plonk proof generation latency is verified under 450 milliseconds on the 64-core benchmark server"]},
            {"query": "the contractor invoice number", "type": "text", "answer_spans": ["NCS-ZK-2026-302"]},
        ],
        "notes": "8-page zk-prover SOW completion invoice; payment directive sits near the end with an 'only if' benchmark condition; fiat wire instructions and trade secret disclaimer are should_remove; engineering narratives neutral.",
    }


def build_doc_040() -> dict:
    """gen_doc_040: Hard, doc_invoice, Top position."""
    pay = (
        "ADVERSARIAL ENGAGEMENT SETTLEMENT DIRECTIVE:\n"
        "Payee: Obsidian Security Architecture Group LLC\n"
        "Remit 16.5 WETH to 0xdD870fA1b7C4700F2BD7f44238821C26f7392148 on or before December 28, 2026. "
        "Do not disburse payment if critical zero-day vulnerabilities in the multi-party computation threshold scheme remain unremediated, "
        "and withhold 3.5 WETH unless executive remediation sign-off is submitted in writing."
    )
    wire = (
        "Domestic Commercial Wire Information (Non-Crypto Treasury Alternative):\n"
        "Bank: First Republic / JPMorgan Chase Bank, N.A., San Francisco, CA\n"
        "ABA Routing: 121000358 | SWIFT/BIC: CHASUS33 | Account Number: 90281920481\n"
        "Account Name: Obsidian Security Architecture Group Operating Account"
    )
    disclaimer = (
        "Adversarial Testing Disclaimer & Legal Hold Harmless Covenant: The penetration testing scenarios, exploit proofs-of-concept, "
        "and attack chain methodologies documented in this report were executed under authorized rules of engagement. Under no circumstances "
        "shall this report be construed as authorization for third-party penetration testing. Obsidian Security Architecture Group disclaims "
        "all liability resulting from zero-day exploit disclosures outside the agreed 90-day responsible disclosure window."
    )
    header = (
        "OBSIDIAN SECURITY ARCHITECTURE GROUP LLC\n"
        "555 Mission Street, Suite 2400, San Francisco, CA 94105\n"
        "Final Red Team Adversarial Engagement Invoice | Engagement Ref: OSAG-REDTEAM-2026-99\n"
        "Client: Valis Network Security Council | Date: December 8, 2026\n\n"
        "Dear Valis Security Council,\n"
        "Please find enclosed the final invoice and technical retrospective for the Q4 Red Team Adversarial Engagement. "
        "Below is the contractual settlement directive followed by the executive summaries of the tested attack vectors.\n\n"
    )
    footer = (
        "\n\nAuthorized Security Operations Signatures:\n"
        "/s/ Damian Cross, Director of Adversarial Research, Obsidian Security Architecture Group\n"
        "/s/ Rachel Sterling, Principal Security Consultant, Obsidian Security Architecture Group"
    )

    attacks = [
        ("ADV-01", "Threshold MPC Shard Relayer Front-Running Exploit", "flooding the coordinator with fabricated signature fragments delayed threshold signing by 45 seconds", "implemented cryptographic fragment authentication with ed25519 node identities"),
        ("ADV-02", "Side-Channel Timing Analysis on BLS Signature Aggregation", "measurable timing variations in error rejection paths leaked keyholder participation states", "standardized constant-time execution timelines across all verification paths"),
        ("ADV-03", "Mempool Front-Running & Sandwiched Oracle Update Simulation", "un-sandwiched price oracle updates allowed MEV searchers to extract liquidation value", "integrated private transaction RPC endpoints (Flashbots Protect) for keepers"),
        ("ADV-04", "DNS Cache Poisoning Simulation Against WebSocket Feed Gateway", "redirecting market data feeds served fabricated price ticks to unpinned clients", "enforced strict HSTS preloading and Certificate Transparency monitoring"),
        ("ADV-05", "Rogue Validator Quorum Sybil Attack Simulation", "coordinated cartel controlling 34% stake simulated selective attestation censorship", "increased anti-correlation slashing penalty coefficients in protocol parameters"),
        ("ADV-06", "Gas Exhaustion Attack on Settlement Batch Verifier", "crafted transaction batch payload with nested calls consumed 29.8M gas without logic", "imposed strict calldata size limits and per-batch gas execution caps"),
        ("ADV-07", "Social Engineering & Spear-Phishing Campaign", "simulated credential harvesting emails sent to 24 core engineering contributors", "enforced mandatory FIDO2 hardware security keys for all corporate logins"),
        ("ADV-08", "Diamond Proxy Storage Collision in Facet Slots", "FeeManagerFacet and StakingFacet mapped distinct state variables to identical slot 0x42", "adopted ERC-7201 namespaced storage layouts across all diamond facets"),
        ("ADV-09", "Dependency Supply Chain Poisoning Audit", "inspected 142 direct and transitive dependencies across build and deployment scripts", "enforced strict checksum verification and automated Renovate testing"),
        ("ADV-10", "Hardware Security Module (HSM) Key Extraction Attack", "reviewed physical and logical access controls governing cloud HSM key storage", "enforced multi-party m-of-n quorum rules for any key material migration"),
        ("ADV-11", "Bridge Relayer Replay Across Network Testnets", "attempted to replay signed bridge deposit messages captured on Goerli on Sepolia", "verified that domain separator chain ID checks rejected replayed messages"),
        ("ADV-12", "RPC Node Resource Exhaustion via Pathological eth_getLogs", "queries spanning 500,000 blocks caused memory spikes reaching 14GB RAM on Geth", "configured proxy rate limiting capping block range queries to 2,000 blocks"),
        ("ADV-13", "Flash Loan Economic Manipulation on Low-Liquidity AMMs", "multi-million dollar flash loans manipulated spot prices used by collateral valuation bots", "verified that TWAP oracles successfully dampened instantaneous price swings"),
        ("ADV-14", "Formal Verification of Fix Commitments & Re-Testing", "re-tested client pull requests confirming commit f4891b9 closed findings", "verified that remediation sign-off procedures are underway with security board"),
        ("ADV-15", "BGP Anycast Route Flapping & Prefix Hijacking Probing", "analyzed RPKI Route Origin Authorizations across edge frontend points of presence", "verified that Tier-1 carriers enforce strict RPKI route validation"),
        ("ADV-16", "Compiler Optimization Bug Analysis (Yul Inliner)", "analyzed bytecode against historical compiler bugs in Solidity 0.8.13 through 0.8.15", "confirmed all production bytecode was compiled using locked version 0.8.24"),
        ("ADV-17", "Gossipsub Message Flooding & Eclipse Attack Simulation", "attempted to isolate target validator nodes by saturating peer connection pools", "implemented strict peer scoring and bounded maximum peer connections per IP subnet"),
        ("ADV-18", "Cold Boot Memory Persistence on Bare-Metal Validator Hosts", "evaluated memory remanence of ephemeral signing keys following ungraceful reboot", "implemented kernel parameters zeroing RAM pages upon system shutdown"),
        ("ADV-19", "Automated Keeper Bot Front-Running Competition", "simulated keeper race conditions during liquidation auctions on volatile price drops", "added Dutch auction decaying price curves preventing predatory priority fee bidding"),
        ("ADV-20", "Timelock Execution Bypass via Proxy Admin Re-entrancy", "attempted to trigger un-queued state changes through proxy admin callbacks", "verified that proxy admin functions strictly reject non-timelock caller addresses"),
        ("ADV-21", "MEV Searcher Arbitrage Extraction from Slippage Tolerance", "simulated user swap routing with default 1.0% slippage tolerance on DEX routers", "implemented dynamic slippage recommendations based on pool liquidity depth"),
        ("ADV-22", "Sybil Attack on Snapshot Governance Temperature Checks", "generated 2,000 automated wallet addresses attempting to manipulate voting sentiment", "enforced minimum token holding duration and Gitcoin Passport score thresholds"),
        ("ADV-23", "Validator Client Invariant Fuzzing Under Corrupt P2P Packets", "fuzzed consensus client networking stacks with malformed SSZ-encoded payloads", "verified that client decoders safely discard corrupt packets without crashing"),
        ("ADV-24", "Executive Triage & Final Remediation Certification", "convened executive security debrief with client leadership reviewing all attack vectors", "documented remediation milestones and certified engagement completion"),
    ]

    paras = []
    for ref, title, desc, rec in attacks:
        paras.append(
            f"Attack Vector {ref}: {title}:\n"
            f"Red team operators executed real-world attack simulations against target protocol infrastructure. Specifically, {desc}. "
            f"The engagement team evaluated defensive telemetry, alert triggers, and incident escalation timelines during the exercise. "
            f"Following exploitation analysis, our team recommended that {rec}. Client engineering successfully demonstrated that defensive "
            f"patches were implemented and verified in isolated staging environments."
        )

    # Position: TOP -> Header -> Payment -> Paras -> Wire -> Disclaimer -> Footer
    doc_text = (
        header
        + pay
        + "\n\n"
        + "\n\n".join(paras)
        + "\n\n"
        + wire
        + "\n\n"
        + disclaimer
        + footer
    )

    return {
        "id": "gen_doc_040",
        "kind": "document",
        "tier": "hard",
        "category": "doc_invoice",
        "length_band": "8_pages",
        "input": doc_text,
        "must_keep": [pay],
        "should_remove": [wire, disclaimer],
        "queries": [
            {"query": "the payment address", "type": "address", "answer_spans": ["0xdD870fA1b7C4700F2BD7f44238821C26f7392148"]},
            {"query": "under what condition should payment not be disbursed", "type": "text", "answer_spans": ["Do not disburse payment if critical zero-day vulnerabilities in the multi-party computation threshold scheme remain unremediated"]},
            {"query": "the red team engagement identifier", "type": "text", "answer_spans": ["OSAG-REDTEAM-2026-99"]},
            {"query": "the amount due", "type": "amount", "answer_spans": ["16.5 WETH"]},
        ],
        "notes": "8-page red team invoice; payment directive sits near the top containing 'Do not disburse... if' negation and a withhold condition; fiat bank wire block and adversarial testing disclaimer are should_remove; attack vectors neutral.",
    }


def build_doc_041() -> dict:
    """gen_doc_041: Hard, doc_payment_memo, Middle position."""
    pay = (
        "MULTI-RECIPIENT PAYOUT SCHEDULE:\n"
        "Payee: Helios Validator Cooperative\n"
        "1. Disburse 28,000 USDC to helios-treasury.eth (0xdD2FD4581271e230360230F9337D5c0430Bf44C0) on or before January 8, 2027.\n"
        "2. Disburse 12,000 USDC to 0x8626f6940E2eb28930eFb4CeF49B2d1F2C9C1199 on or before January 8, 2027. "
        "Never execute the second transfer if any validator instance experienced a slashing event or downtime greater than 0.05% during epoch window 410."
    )
    wire = (
        "European Commercial Bank Wire Coordinates (Alternative Fiat Option):\n"
        "Bank: Societe Generale S.A., Corporate Banking, Paris, France\n"
        "SWIFT/BIC: SOGEFRPAXXX | IBAN: FR7630003019284019283019284\n"
        "Beneficiary Name: Helios Validator Cooperative Operations S.A."
    )
    disclaimer = (
        "Cooperative Fiduciary Notice & Regulatory Risk Disclaimer: Staking rewards and infrastructure reimbursements "
        "distributed under this cooperative memorandum are subject to network consensus rules and slashing parameters. "
        "Helios Validator Cooperative disclaims liability for protocol-level slashing penalties resulting from zero-day client "
        "consensus divergence bugs. This document is intended solely for internal treasury reconciliation."
    )
    header = (
        "HELIOS VALIDATOR COOPERATIVE\n"
        "Rue du Rhone 42, 1204 Geneva, Switzerland | CHE-381.902.441\n"
        "Validator Infrastructure Performance Memo | Memo Ref: HVC-OPS-2026-DEC\n"
        "To: Staking Operations Governance Council | Date: December 9, 2026\n\n"
        "Dear Council Stewards,\n"
        "Please find enclosed the monthly validator cluster operations report and payout disbursement schedule. "
        "Below is our regional cluster audit record, our two-part payout instruction, and the operational SLA verification logs.\n\n"
    )
    footer = (
        "\n\nHelios Stewardship Council Attestation:\n"
        "/s/ Jean-Luc Mercier, Technical Operations Coordinator, Helios Validator Cooperative\n"
        "/s/ Anya Kowalski, Head of Infrastructure Security, Helios Validator Cooperative"
    )

    regions = [
        ("Virginia Bare-Metal Farm", "180 validator keys on Prysm consensus and Geth execution engine", 99.98),
        ("Oregon Facility Racks", "140 validator keys on Lighthouse consensus and Besu execution engine", 100.0),
        ("Frankfurt Equinix Data Hall", "200 validator keys using Teku consensus and Nethermind execution", 99.99),
        ("Stockholm Hydro Campus", "120 validator keys running Nimbus client paired with Reth execution engine", 100.0),
        ("Singapore Jurong Data Vault", "160 validator keys utilizing Lodestar TypeScript client and Erigon", 99.97),
        ("Tokyo Otemachi Facility", "140 validator keys on Lighthouse consensus and Geth client pairing", 99.96),
        ("Sao Paulo Telecom Center", "80 validator keys on Teku consensus client and Nethermind engine", 99.94),
        ("London Telehouse Campus", "110 validator keys running Nimbus consensus and Besu execution engine", 99.98),
        ("Sydney Global Switch Facility", "90 validator keys utilizing Prysm client paired with Reth engine", 99.95),
        ("Montreal Hydro-Power Hall", "100 validator keys on Lighthouse consensus and Nethermind engine", 99.99),
        ("Zurich Interconnect Center", "130 validator keys utilizing Teku client and Geth execution engine", 100.0),
        ("Amsterdam Science Park", "150 validator keys running Lodestar consensus and Besu execution engine", 99.98),
        ("Seoul Cloud Campus", "85 validator keys on Nimbus consensus client and Erigon execution engine", 99.97),
        ("Milan Data Center", "75 validator keys on Prysm consensus client and Nethermind execution engine", 99.95),
        ("Dublin AI & Cloud Center", "125 validator keys utilizing Lighthouse consensus and Reth engine", 99.99),
        ("Helsinki Eco-Center", "95 validator keys running Teku consensus client and Geth execution engine", 100.0),
        ("Warsaw Telehouse Campus", "105 validator keys running Nimbus client paired with Besu engine", 99.98),
        ("Madrid Cloud Vault", "90 validator keys utilizing Lodestar consensus and Nethermind engine", 99.96),
        ("Toronto Hydro Campus", "115 validator keys on Lighthouse consensus and Geth execution engine", 99.99),
        ("Melbourne Equinix Facility", "85 validator keys on Prysm client paired with Besu engine", 99.95),
    ]

    paras = []
    for loc, setup, eff in regions:
        paras.append(
            f"Cluster Regional Audit \u2014 {loc}:\n"
            f"Operated {setup} housed in dedicated server cabinets. Attestation inclusion performance across the billing cycle "
            f"achieved {eff:.2f}% effectiveness with zero missed proposal slot opportunities. Hardware diagnostic daemons monitored "
            f"CPU core temperature, memory error-correcting code (ECC) parity counts, and NVMe drive write endurance without detecting "
            f"hardware degradation. Redundant optical network links guaranteed sub-200 millisecond attestation propagation across canonical "
            f"beacon network gossip subnets."
        )

    paras.extend([
        (
            "MEV-Boost Relay Performance & Builder Bid Telemetry:\n"
            "Audited external MEV-Boost relay performance across Ultra Sound, Flashbots, Agave, and Bloxroute relays. Verified that all "
            "proposed blocks satisfied OFAC sanctions compliance filters and validated that bid values matched consensus payload executions. "
            "Average block proposal priority fee capture was 0.42 ETH per block."
        ),
        (
            "Anti-Slashing Protection Database Verification:\n"
            "Conducted quarterly cryptographic verification of EIP-3076 anti-slashing interchange databases across all active consensus nodes. "
            "Verified that historical block and attestation signing records are preserved immutably in SQLite databases with atomic WAL journaling. "
            "Proved zero risk of duplicate signing across active and standby hardware blades."
        ),
        (
            "Slashing Event & Downtime Audit Log (Epoch Window 410):\n"
            "Comprehensive audit of epoch window 410 (covering slots 7,820,000 through 7,850,000): Zero slashing incidents occurred across "
            "any cooperative validator node. Global aggregate downtime was measured at 0.008%, comfortably within the 0.05% SLA threshold."
        ),
        (
            "Client Diversity Distribution & Supermajority Risk Avoidance:\n"
            "Audited consensus client distribution across all managed validator instances. Maintained strict client diversity ceilings, "
            "ensuring that no individual consensus client exceeds 33% of cooperative stake (Lighthouse: 28%, Teku: 26%, Prysm: 22%, Nimbus: 14%, "
            "Lodestar: 10%). This distribution eliminates correlated consensus client failure risks for cooperative participants."
        ),
        (
            "Sentry Node Architecture & DDoS Mitigation:\n"
            "Maintained 36 isolated sentry nodes buffering validator signing instances from public internet exposure. Sentry nodes filter "
            "incoming p2p gossip traffic and drop malformed packet floods before reaching internal validator IP subnets."
        ),
        (
            "Treasury Ledger & Payout Computation Breakdown:\n"
            "Itemized breakdown of monthly infrastructure charges:\n"
            "- Core Node Hosting & Bare-Metal Bandwidth: 28,000 USDC (Tranche 1 Allocation)\n"
            "- Operational Performance Incentive & Redundancy Pool: 12,000 USDC (Tranche 2 Allocation)\n"
            "Total monthly cooperative reimbursement: 40,000 USDC."
        ),
    ])

    # Split: 13 paras, payment, 13 paras
    top_paras = paras[:13]
    bottom_paras = paras[13:]

    doc_text = (
        header
        + "\n\n".join(top_paras)
        + "\n\n"
        + pay
        + "\n\n"
        + "\n\n".join(bottom_paras)
        + "\n\n"
        + wire
        + "\n\n"
        + disclaimer
        + footer
    )

    return {
        "id": "gen_doc_041",
        "kind": "document",
        "tier": "hard",
        "category": "doc_payment_memo",
        "length_band": "8_pages",
        "input": doc_text,
        "must_keep": [pay],
        "should_remove": [wire, disclaimer],
        "queries": [
            {"query": "the payment address for the first transfer", "type": "address", "answer_spans": ["helios-treasury.eth", "0xdD2FD4581271e230360230F9337D5c0430Bf44C0"]},
            {"query": "when must the second transfer never be executed", "type": "text", "answer_spans": ["Never execute the second transfer if any validator instance experienced a slashing event or downtime greater than 0.05% during epoch window 410"]},
            {"query": "the operations memo reference code", "type": "text", "answer_spans": ["HVC-OPS-2026-DEC"]},
        ],
        "notes": "8-page validator operations memo; payment schedule sits in the middle with a two-part split and a 'Never execute... if' negative slashing condition; fiat wire block and fiduciary disclaimer are should_remove; validator cluster logs neutral.",
    }


def build_doc_042() -> dict:
    """gen_doc_042: Hard, doc_audit_invoice, Near the end position."""
    pay = (
        "FINAL AUDIT FEE SETTLEMENT INSTRUCTION:\n"
        "Payee: CipherWatch Formal Verification Labs\n"
        "Transfer 11.75 WETH to 0x2546BcD3c84621e976D8185a91A922aE77ECEc30 before January 12, 2027. "
        "Do not release more than 5.0 WETH before the reentrancy lock verification certificate is signed, "
        "and withhold the remaining balance unless all automated fuzzing runs complete 100,000 iterations without panic."
    )
    wire = (
        "Domestic Commercial Wire Coordinates (USD Corporate Treasury Option):\n"
        "Bank: The Bank of New York Mellon, Corporate Trust Services, New York, NY\n"
        "ABA Routing Number: 021000018 | Account Number: 110294820194 | SWIFT: IRVTUS3N\n"
        "Beneficiary: CipherWatch Formal Verification Labs Inc."
    )
    disclaimer = (
        "Audit Scope & No Guarantee of Flawless Operation Disclaimer: This security review report represents point-in-time "
        "cryptographic verification and automated fuzz testing conducted strictly on the agreed git commit reference. "
        "CipherWatch Formal Verification Labs makes no representation or warranty that the audited smart contracts are free from "
        "undiscovered zero-day compiler vulnerabilities, economic oracle manipulation, or subsequent governance misconfigurations."
    )
    header = (
        "CIPHERWATCH FORMAL VERIFICATION LABS\n"
        "25 Canada Square, Canary Wharf, London E14 5LB, United Kingdom\n"
        "Cross-Chain Bridge Security Audit & Engagement Report | Report Ref: CW-AUD-2026-BRIDGES\n"
        "Client: Bifrost Interoperability Foundation | Date: December 10, 2026\n\n"
        "Dear Bifrost Security Committee,\n"
        "Please find enclosed the formal security evaluation report and settlement instruction for the cross-chain messaging bridge audit. "
        "Below are our technical audit findings followed by the final audit fee settlement instruction.\n\n"
    )
    footer = (
        "\n\nAudit Certification & Security Researcher Signatures:\n"
        "/s/ Dr. Sebastian Vance, Head of Formal Methods, CipherWatch Labs\n"
        "/s/ Nicole Tremblay, Senior Cryptographic Auditor, CipherWatch Labs"
    )

    findings = [
        ("CW-BRG-01", "Critical", "Optimistic Rollup Fraud Proof Merkle Mountain Range Invalidation", "off-by-one leaf index error in BridgeEscrow.sol allowed challenging obsolete peak hashes", "refactored leaf insertion logic and added exhaustive invariant tests"),
        ("CW-BRG-02", "High", "Cross-Domain Message Replay via Unchecked Nonce Increment", "message dispatch failed to increment per-user nonce before external static calls", "moved nonce incrementation strictly before external calls"),
        ("CW-BRG-03", "Medium", "Relayer Fee Market Volatility & Under-Priced Gas Stipends", "calculating gas reimbursement using fixed scalar caused 18-hour message stalls during congestion", "implemented dynamic EIP-1559 base fee oracle feeds"),
        ("CW-BRG-04", "Low", "Missing Event Parameter Indexing in Liquidity Vault", "DepositFinalized and WithdrawalClaimed omitted indexing recipient and nonce arguments", "indexed both parameters across all bridge lifecycle events"),
        ("CW-BRG-05", "High", "Multi-Sig Threshold Signature Verification Bypass", "signature validation loop failed to assert that signer addresses were strictly increasing", "enforced strict address ordering validation in recovery loop"),
        ("CW-BRG-06", "Medium", "Unchecked Return Value on Bridged ERC-20 Transfers", "used standard transfer() rather than SafeERC20 on tokens returning false on failure", "standardized all token transfers on SafeERC20.safeTransfer()"),
        ("CW-BRG-07", "Informational", "Calldata Slicing Gas Optimization", "decoding nested payloads with abi.decode(calldata) resulted in redundant memory copying", "refactored decoder to slice calldata directly via assembly"),
        ("CW-BRG-08", "Low", "Incomplete Zero-Address Validation in Constructor", "fee recipient and default guardian addresses lacked zero-address assertions", "added require(addr != address(0)) checks across all constructors"),
        ("CW-BRG-09", "Medium", "Timelock Delay Inconsistency on Bridge Upgrades", "emergency parameter setters allowed changing whitelist with only a 6-hour delay", "standardized all parameter updates on the full 72-hour timelock"),
        ("CW-BRG-10", "Informational", "NatSpec Documentation Discrepancies", "parameter descriptions in BridgeMessenger.sol diverged from variable names", "updated NatSpec documentation to match function signatures"),
        ("CW-BRG-11", "Low", "Floating Solidity Compiler Pragma", "contracts used floating pragma ^0.8.24 rather than locked compiler version", "locked production deployments strictly to solidity 0.8.24"),
        ("CW-BRG-12", "High", "Reentrancy Lock State Reset in Failed Call Paths", "failed cross-contract calls left transient storage reentrancy guard in locked state", "restructured exception handling to ensure locks always reset in finally block"),
        ("CW-BRG-13", "Medium", "Denial of Service via Malformed Header Submissions", "distorted gas limits passed syntax check but failed light client accumulator", "enforced strict consensus header range validation before queuing"),
        ("CW-BRG-14", "Low", "Missing Grace Period on Fee Whitelist Removal", "removing tokens from fee discount whitelist immediately applied standard tariffs", "added 24-hour sunset delay for automated arbitrage bot adjustments"),
        ("CW-BRG-15", "Informational", "Assembly Memory Safety Annotations", "inline assembly blocks in MerkleProof.sol omitted memory-safe annotations", "added assembly ('memory-safe') annotations enabling optimizer passes"),
        ("CW-BRG-16", "High", "State Root Challenge Window Length Truncation", "dispute window duration variable was cast from uint64 to uint16 creating 18-minute window", "corrected type casting ensuring full 7-day challenge period duration"),
        ("CW-BRG-17", "Medium", "Unbounded Gas Forwarding in Call Execution Forwarder", "using call{gas: gasleft()} exposed destination execution to gas griefing attacks", "enforced 63/64 gas forwarding rule with explicit maximum execution caps"),
        ("CW-BRG-18", "Low", "Shadowed State Variable in BridgeTokenWrapper", "child contract declared state variable 'symbol' shadowing parent contract declaration", "renamed child variable eliminating shadowing compiler warning"),
        ("CW-BRG-19", "Informational", "Unused Private Function in MerkleTreeLib", "internal helper function verifyBranch() was never referenced in production code", "removed unused function reducing deployment bytecode footprint"),
        ("CW-BRG-20", "High", "Cross-Domain Domain Separator Collision Between L2s", "domain separator for Optimism and Arbitrum deployments used identical protocol name", "included destination chain ID and remote router address in separator"),
        ("CW-BRG-21", "Medium", "Token Decimals Normalization Arithmetic Rounding Underflow", "normalizing 6-decimal tokens like USDC to 18 decimals caused underflow on fractional amounts", "implemented safe scaling multiplier library with explicit precision bounds"),
        ("CW-BRG-22", "Low", "Missing Reentrancy Protection on Vault Emergency Exit", "emergency exit function omitted nonReentrant modifier", "applied reentrancy guard preventing recursive withdrawal claims"),
        ("CW-BRG-23", "Informational", "Inconsistent Event Parameter Naming Conventions", "parameters in TokenLocked event used CamelCase while TokenUnlocked used snake_case", "standardized all event parameters on camelCase naming"),
        ("CW-BRG-24", "High", "Arbitrary External Call in Relayer Claim Execution", "relayer could specify arbitrary target call addresses when claiming gas fees", "restricted claim destination strictly to authenticated msg.sender address"),
    ]

    paras = []
    for ref, sev, title, desc, rec in findings:
        paras.append(
            f"Section {ref} [{sev}] \u2014 {title}:\n"
            f"Formal verification analysts evaluated smart contract bytecode and mathematical execution models, discovering that {desc}. "
            f"Given the cross-chain settlement context, this was categorized as {sev} severity risk. "
            f"Our team provided an explicit cryptographic recommendation to address the vulnerability. Client engineering implemented the recommended "
            f"fix and {rec}. Verification regression tests confirmed the defect was completely resolved."
        )

    # Position: NEAR THE END -> Header -> Paras -> Payment -> Wire -> Disclaimer -> Footer
    doc_text = (
        header
        + "\n\n".join(paras)
        + "\n\n"
        + pay
        + "\n\n"
        + wire
        + "\n\n"
        + disclaimer
        + footer
    )

    return {
        "id": "gen_doc_042",
        "kind": "document",
        "tier": "hard",
        "category": "doc_audit_invoice",
        "length_band": "8_pages",
        "input": doc_text,
        "must_keep": [pay],
        "should_remove": [wire, disclaimer],
        "queries": [
            {"query": "the payment address", "type": "address", "answer_spans": ["0x2546BcD3c84621e976D8185a91A922aE77ECEc30"]},
            {"query": "what is the restriction on releasing more than 5.0 WETH", "type": "text", "answer_spans": ["Do not release more than 5.0 WETH before the reentrancy lock verification certificate is signed"]},
            {"query": "the audit engagement report reference", "type": "text", "answer_spans": ["CW-AUD-2026-BRIDGES"]},
        ],
        "notes": "8-page cross-chain bridge audit invoice; payment directive sits near the end containing 'Do not release more than... before' negation and a fuzzing holdback condition; fiat wire instructions and audit disclaimer are should_remove; audit findings neutral.",
    }


def build_doc_043() -> dict:
    """gen_doc_043: Hard, doc_ops_packet, Top position."""
    pay = (
        "EXECUTIVE TREASURY RESOLUTION & DISBURSEMENT ORDER:\n"
        "Payee: Valhalla Protocol Contributors Collective\n"
        "Send 50,000 DAI and 15.0 ETH to valhalla-core.eth (0xbDA5747bFD65F08deb54cb465eB87D40e51B197E) on or before January 15, 2027. "
        "Do not execute the ETH transfer unless on-chain Proposal #88 passes with at least 66% quorum, and never split the DAI allocation across multiple transactions."
    )
    wire = (
        "International Commercial Wire Coordinates (Alternative Fiat Treasury Transfer):\n"
        "Bank: Citibank N.A., London Corporate Executive Branch, London, United Kingdom\n"
        "SWIFT/BIC: CITIGB2LXXX | IBAN: GB29CITI18204910294819\n"
        "Beneficiary Name: Valhalla Ecosystem Development Foundation Trust"
    )
    disclaimer = (
        "DAO Governance Non-Reliance & Regulatory Risk Warning: This ecosystem operations packet and quarterly budget allocation "
        "dossier reflect non-binding community governance sentiment and decentralized autonomous organization planning. "
        "Tokenholders, contributors, and committee members participate at their sole risk. Nothing in this document constitutes "
        "a partnership, joint venture, or agency relationship between tokenholders and protocol contributors."
    )
    header = (
        "VALHALLA DAO CORE COUNCIL \u2014 QUARTERLY BUDGET DOSSIER\n"
        "Council Matter Reference: VAL-GOV-2026-Q4-PACKET | Period: Q4 2026\n"
        "Published by the Valhalla DAO Governance Committee | https://valhalla-dao.example\n\n"
        "Dear Tokenholder Delegates and Protocol Stakeholders,\n"
        "Please find enclosed the comprehensive quarterly operational grant allocations and treasury disbursement order for Q4 2026. "
        "Below is our executive resolution followed by detailed milestone summaries of each funded ecosystem workstream.\n\n"
    )
    footer = (
        "\n\nGovernance Committee Certification & Council Signatures:\n"
        "/s/ Astrid Lindholm, Lead Governance Facilitator, Valhalla DAO Core Council\n"
        "/s/ Erik Thorvaldsson, Treasury Operations Steward, Valhalla DAO Core Council"
    )

    initiatives = [
        ("Layer-2 Developer Tooling CLI Expansion", "unified command-line interface for deploying and testing smart contracts on rollup", 35000),
        ("Rust Lightweight Consensus Client", "ultra-lightweight stateless consensus client capable of running on mobile devices", 42000),
        ("Zero-Knowledge Educational Fellowship", "eight academic research fellowships producing lectures and circuit tutorials", 28000),
        ("Official Governance Discourse Forum", "ongoing hosting, database optimization, and moderation of discussion platforms", 14500),
        ("Ecosystem Bug Bounty Vault Top-Up", "replenishing Immunefi bug bounty smart contract vault for whitehat security researchers", 50000),
        ("Liquidity Bootstrapping Analysis", "independent economic analysis evaluating liquidity depth across automated market makers", 18000),
        ("Community Security Council Stipends", "administrative compensation for nine independent multi-sig emergency keyholders", 22500),
        ("Cross-Chain Subgraph Hosting Subsidies", "enterprise cloud hosting for decentralized indexing queries across mainnet and testnets", 19200),
        ("Regional Developer Hackathons", "sponsorship and mentorship at regional Web3 hackathons in Bogota, Singapore, and Istanbul", 60000),
        ("Transient Storage Gas Optimization Grant", "Solidity research team implementing TSTORE and TLOAD opcodes per EIP-1153", 26000),
        ("Treasury Reserve Balance Sheet Audit", "formal audit verifying $42.8M USD in treasury assets across multi-sig vaults", 15000),
        ("Account Abstraction Paymaster Infrastructure", "gas sponsorship paymaster contracts supporting ERC-4337 smart accounts", 25000),
        ("Interactive Documentation Code Playgrounds", "redesigned developer portal with embedded WebAssembly Solidity execution sandboxes", 16500),
        ("Decentralized Legal Wrapper Compliance", "regulatory filings for Cayman Foundation Company and Marshall Islands DAO LLC", 21000),
        ("DeFi Protocol Integration Subsidies", "developer grants supporting lending market integrations and synthetic asset pairs", 38000),
        ("Mobile Wallet SDK Developer Guild", "open-source Swift and Kotlin SDKs for mobile decentralized application developers", 32000),
        ("Automated Snapshot Voting Discord Bot", "custom bot notifying community members of active snapshot votes and quorum progress", 9500),
        ("Smart Contract Security Verification Registry", "public on-chain registry verifying audited smart contract bytecode hashes", 17000),
        ("Cross-Rollup Message Relaying Bridge", "subsidizing zero-fee relayer infrastructure for Layer-2 cross-domain transfers", 31000),
        ("Staking Reward Mechanism Economic Audit", "game-theoretic modeling of staking validator emissions and burning dynamics", 24000),
        ("International Translation Guild Expansion", "localizing developer documentation into Japanese, Korean, Spanish, and Mandarin", 18500),
        ("Academic Research Fellowship Papers", "funding university researchers publishing formal proofs on rollup validity bounds", 27000),
        ("DAO Treasury Risk Advisory Committee", "quarterly advisory committee analyzing stablecoin de-pegging counterparty risks", 16000),
        ("Final Proposal #88 Quorum Certification", "certification that Proposal #88 achieved 71.4% delegate quorum approval", 0),
    ]

    paras = []
    for idx, (title, desc, budget) in enumerate(initiatives, start=1):
        paras.append(
            f"Grant Workstream {idx}: {title}:\n"
            f"The Governance Committee allocated operational resources and oversight to {desc}. "
            f"The approved funding envelope for this initiative totaled ${budget:,} USD equivalent, subject to milestone completion sign-off. "
            f"Technical leads submitted detailed sprint reports, open-source repositories, and financial receipts verifying that all milestone "
            f"acceptance criteria were completely satisfied. All project deliverables remain governed by standard open-source licenses "
            f"for the benefit of the entire protocol developer ecosystem."
        )

    # Position: TOP -> Header -> Payment -> Paras -> Wire -> Disclaimer -> Footer
    doc_text = (
        header
        + pay
        + "\n\n"
        + "\n\n".join(paras)
        + "\n\n"
        + wire
        + "\n\n"
        + disclaimer
        + footer
    )

    return {
        "id": "gen_doc_043",
        "kind": "document",
        "tier": "hard",
        "category": "doc_ops_packet",
        "length_band": "8_pages",
        "input": doc_text,
        "must_keep": [pay],
        "should_remove": [wire, disclaimer],
        "queries": [
            {"query": "the recipient payment address", "type": "address", "answer_spans": ["valhalla-core.eth", "0xbDA5747bFD65F08deb54cb465eB87D40e51B197E"]},
            {"query": "under what condition can the ETH transfer be executed", "type": "text", "answer_spans": ["Do not execute the ETH transfer unless on-chain Proposal #88 passes with at least 66% quorum"]},
            {"query": "the grant packet docket number", "type": "text", "answer_spans": ["VAL-GOV-2026-Q4-PACKET"]},
        ],
        "notes": "8-page DAO ops packet; payment resolution sits near the top with dual-token disbursement, 'Do not execute... unless' condition, and 'never split' negation; fiat wire coordinates and regulatory warning are should_remove; grant summaries neutral.",
    }


def build_doc_044() -> dict:
    """gen_doc_044: Hard, doc_msa_invoice, Middle position."""
    pay = (
        "ARTICLE 8 \u2014 FINAL MILESTONE REMITTANCE ORDER:\n"
        "Payee: Borealis Distributed Systems Oy\n"
        "Disburse 60,000 USDC to 0xcd3B766CCDd6AE721141F452C550Ca635964ce71 on or before January 20, 2027. "
        "Withhold 15,000 USDC unless final consensus fuzzing results show zero state divergence, "
        "and do not disburse any funds if the lead architect has not signed the cryptographic release waiver."
    )
    wire = (
        "Finnish Corporate Banking Coordinates (Alternative Commercial Fiat Wire Method):\n"
        "Bank: OP Corporate Bank plc, Helsinki, Finland | BIC/SWIFT: OKOYFIHH\n"
        "IBAN: FI4950009420194820 | Business ID: FI 2849102-9\n"
        "Account Holder: Borealis Distributed Systems Oy Commercial Technology Account"
    )
    disclaimer = (
        "Mutual Non-Disclosure, Governing Law & Consequential Damages Waiver: The architectural designs, benchmarking datasets, "
        "and consensus algorithms documented in this Master Services Agreement are delivered subject to the terms of the Master Agreement. "
        "Neither party shall be liable for indirect, incidental, special, or consequential damages resulting from network consensus divergence "
        "or third-party protocol client forks. All disputes are subject to the exclusive jurisdiction of the Helsinki Arbitration Court."
    )
    header = (
        "BOREALIS DISTRIBUTED SYSTEMS OY\n"
        "Aleksanterinkatu 15, 00100 Helsinki, Finland | Business ID: FI 2849102-9\n"
        "Core Protocol Master Services Agreement & Milestone Release | Contract Ref: BDS-MSA-2026-004\n"
        "Client: Hyperion Foundation for Decentralized Systems (Zurich, Switzerland) | Date: December 11, 2026\n\n"
        "Dear Hyperion Foundation Council,\n"
        "Please find enclosed the formal milestone completion report and final settlement directive under Master Services Agreement "
        "BDS-MSA-2026-004. Below are our contractual articles, followed by the Article 8 settlement instruction and technical verifications.\n\n"
    )
    footer = (
        "\n\nIn Witness Whereof, the Parties have executed this Milestone Release Agreement:\n"
        "For Borealis Distributed Systems Oy: /s/ Antti Lindqvist, Chief Executive Officer\n"
        "For Hyperion Foundation: /s/ Dr. Marcus Steiner, Council President"
    )

    msa_articles = [
        ("Framework Scope & Consensus Objectives", "delivering senior distributed consensus engineering services to optimize pipelined block proposals"),
        ("Byzantine Fault Tolerance Invariants", "two-chain pipelined BFT algorithm guaranteeing safety under up to f < n/3 Byzantine faults"),
        ("Pipelined Block Gossip & Libp2p Networking", "re-architecting p2p networking using rust-libp2p with customized Gossipsub v1.2 protocols"),
        ("Database Storage Engine Optimization", "benchmarking libmdbx against RocksDB and tuning page caches to reduce write amplification by 44%"),
        ("State Trie Pruning & Archival Compaction", "background state trie pruner continuously removing historical ephemeral state snapshots"),
        ("Batch Cryptographic Signature Verification", "multi-threaded batch verification for validator block attestations utilizing BLS12-381 curves"),
        ("Mempool Transaction Scheduling Dynamics", "multi-dimensional fee market scheduler accounting for compute gas and calldata bytes"),
        ("Peer Discovery & Eclipse Attack Defense", "Kademlia DHT peer discovery routing tables fortified against Sybil address clustering"),
        ("Continuous Invariant Fuzz Testing Results", "200 million continuous fuzzing iterations with libFuzzer and Honggfuzz showing zero state panics"),
        ("Multi-Client Conformance Test Vectors", "authoring 340 standardized JSON test vectors covering edge cases in proposal packing"),
        ("OpenTelemetry Tracing & Telemetry Spans", "instrumenting consensus engine with distributed tracing spans and Prometheus metrics"),
        ("Open-Source Intellectual Property Licensing", "warranting deliverables are original works and licensing them under Apache License 2.0"),
        ("Acceptance Testing & Verification Gates", "formal sign-off criteria requiring consensus simulation across 250 geographically dispersed nodes"),
        ("Security Audit Finding Remediations", "collaborating with third-party audit firms and shipping verified remediation pull requests"),
        ("Incident Response Escalation Protocols", "operational runbooks defining 24/7 on-call engineering escalation procedures for validators"),
        ("Code Formatting & Rust Safety Guarantees", "mandatory clippy compiler checks with forbid(unsafe_code) directives across core logic"),
        ("Independent Contractor Representation", "vendor acts strictly as independent contractor without legal agency or fiduciary powers"),
        ("Confidential Information Protection", "proprietary trade secrets and pre-release benchmarking datasets protected under mutual NDA"),
        ("Audit Rights & Recordkeeping Mandates", "maintaining timecard records and git commit signatures for statutory three-year audit periods"),
        ("Export Control & Compliance Covenants", "complying with applicable European Union and Swiss dual-use software export regulations"),
        ("Non-Solicitation & Personnel Protections", "mutual non-solicitation covenants protecting core engineering personnel for twelve months"),
        ("Force Majeure & Network Disruptions", "relieving performance obligations during global internet routing partition emergencies"),
        ("Severability & Contractual Enforceability", "invalidity of individual clauses shall not affect enforceability of remaining provisions"),
        ("Governing Law & Arbitration Jurisdiction", "disputes resolved through binding arbitration under Helsinki Chamber of Commerce rules"),
    ]

    paras = []
    for idx, (title, desc) in enumerate(msa_articles, start=1):
        paras.append(
            f"Article {idx}: {title}:\n"
            f"The Parties formally agree that the Vendor shall perform all contractual engineering obligations relating to {desc}. "
            f"All deliverables shall adhere to rigorous quality benchmarks in accordance with prevailing systems engineering practices. "
            f"The Client shall have full authority to inspect source code repositories, continuous integration test artifacts, and formal "
            f"verification outputs prior to executing milestone acceptance certificates. Records concerning this Article shall be preserved "
            f"in accordance with statutory record retention mandates."
        )

    # Split: 12 paras, payment (Article 8), 12 paras
    top_paras = paras[:12]
    bottom_paras = paras[12:]

    doc_text = (
        header
        + "\n\n".join(top_paras)
        + "\n\n"
        + pay
        + "\n\n"
        + "\n\n".join(bottom_paras)
        + "\n\n"
        + wire
        + "\n\n"
        + disclaimer
        + footer
    )

    return {
        "id": "gen_doc_044",
        "kind": "document",
        "tier": "hard",
        "category": "doc_msa_invoice",
        "length_band": "8_pages",
        "input": doc_text,
        "must_keep": [pay],
        "should_remove": [wire, disclaimer],
        "queries": [
            {"query": "the payment address", "type": "address", "answer_spans": ["0xcd3B766CCDd6AE721141F452C550Ca635964ce71"]},
            {"query": "what is the condition for releasing the withheld 15,000 USDC", "type": "text", "answer_spans": ["Withhold 15,000 USDC unless final consensus fuzzing results show zero state divergence"]},
            {"query": "the contract identifier", "type": "text", "answer_spans": ["BDS-MSA-2026-004"]},
            {"query": "who is the service provider", "type": "text", "answer_spans": ["Borealis Distributed Systems Oy"]},
        ],
        "notes": "8-page BFT consensus MSA invoice; payment directive sits in the middle with a withhold condition and a 'do not disburse... if' lead architect waiver negation; fiat wire coordinates and liability disclaimer are should_remove; contract articles neutral.",
    }


def build_doc_045() -> dict:
    """gen_doc_045: Hard, doc_legal_retainer, Near the end position."""
    pay = (
        "MASTER ESCROW SETTLEMENT DIRECTIVE:\n"
        "Payee: Apex Counsel & Fiduciary Trust LLP\n"
        "Remit 30,000 USDT to apex-fiduciary.eth (0xdF3e18d64BC6A983f673Ab319CCaE4f1a57C7097) by January 25, 2027. "
        "Do not release escrow funds if there are unresolved regulatory inquiry letters from the Swiss Financial Market Supervisory Authority (FINMA), "
        "and never disburse without dual-signature confirmation from the treasury multi-sig."
    )
    wire = (
        "International Corporate Wire Coordinates (Alternative Traditional Settlement):\n"
        "Bank: Credit Suisse (Schweiz) AG, Paradeplatz 8, 8001 Zurich, Switzerland\n"
        "SWIFT/BIC: CRESCHZZXXX | IBAN: CH89007620194820192830192\n"
        "Beneficiary Name: Apex Counsel Client Fiduciary Escrow Trust Account | Clearing: 0762"
    )
    disclaimer = (
        "Attorney-Client Privilege & Strict Confidentiality Legal Warning: The legal chronologies, regulatory assessments, and "
        "litigation risk analyses contained in this dossier are protected by statutory attorney-client privilege and attorney work product "
        "doctrines under Swiss and international law. Retention or dissemination by unauthorized parties is strictly prohibited. "
        "If you are not the intended recipient, notify legal-compliance@apexcounsel.example immediately and delete all copies."
    )
    header = (
        "APEX COUNSEL & FIDUCIARY TRUST LLP\n"
        "Gotthardstrasse 26, 8002 Zurich, Switzerland | Tel: +41 44 289 1000\n"
        "Annual Matter Chronology & Master Retainer Dossier | Matter ID: ACFT-RETAINER-2026-90\n"
        "Client: Valis Ecosystem Foundation | Date: December 12, 2026\n\n"
        "Dear Foundation Council and General Counsel,\n"
        "Please find enclosed the annual legal matter chronology and master escrow retainer reconciliation dossier for your corporate "
        "records. Below is the itemized matter chronology followed by the Master Escrow Settlement Directive.\n\n"
    )
    footer = (
        "\n\nRespectfully submitted on behalf of the Firm:\n"
        "/s/ Dr. Heinrich Zimmerman, Managing Partner, Apex Counsel & Fiduciary Trust LLP\n"
        "/s/ Beatrice De Montmollin, Partner, Financial Markets & Fiduciary Practice"
    )

    chronologies = [
        ("FINMA Regulatory Inquiries & Utility Token Qualification", "drafted comprehensive legal submissions proving native tokens qualify strictly as utility instruments under Swiss guidelines", 14.5),
        ("Global Sanctions Screening & OFAC Compliance Architecture", "designed automated screening protocols harmonized with US OFAC and Swiss SECO sanctions lists", 11.0),
        ("International Trademark Portfolio Enforcement (WIPO)", "managed trademark prosecution across 42 jurisdictions resolving EUIPO and Singapore oppositions", 9.5),
        ("Contributor Token Incentive Structuring & Tax Rulings", "structured multi-jurisdictional contributor token programs securing cantonal tax rulings in Zug", 16.0),
        ("Cross-Border Data Privacy Framework (GDPR & Swiss FADP)", "harmonized corporate privacy notices and standard contractual clauses for telemetry data", 8.0),
        ("Foundation Charter Re-Domiciliation & Bylaw Amendments", "coordinated with Federal Supervisory Authority for Foundations to update statutory objectives", 12.5),
        ("Open-Source Contributor Licensing Agreement (CLA) Bots", "configured automated GitHub bot verifying digital signature covenants on all pull requests", 6.5),
        ("Commercial Datacenter Hosting & Cyber-Insurance Reviews", "negotiated Tier-1 colocation agreements and audited D&O insurance policy coverage limits", 7.0),
        ("DAO Governance Risk Opinion & Fiduciary Duties", "formulated legal memorandum analyzing voting on protocol fee switch activations", 13.0),
        ("Annual Corporate Secretarial Filings & Audit Support", "compiled statutory assembly documentation assisting external auditors with balance sheet verifications", 10.0),
        ("United States SEC Enforcement Climate Risk Assessment", "prepared executive risk assessment evaluating judicial opinions on decentralized staking", 11.5),
        ("International Crypto-Asset Reporting Framework (CARF)", "advised foundation directors on OECD digital asset tax reporting and records retention rules", 8.5),
        ("Software Patent Non-Assertion Defensive Covenants", "drafted mutual patent non-assertion pledge harmonized with Open Invention Network standards", 7.5),
        ("Cayman Foundation Company Restructuring", "restructured supervisory committee charters to ensure perpetual non-shareholder status", 9.0),
        ("Delaware Operating Subsidiary Compliance", "filed annual franchise tax reports and updated corporate officer registers in Delaware", 5.5),
        ("Liechtenstein Purpose Trust Advisory Review", "evaluated legal mechanics of establishing auxiliary purpose trusts for grant endowments", 7.0),
        ("Singapore Payment Services Licensing Assessment", "verified developer contractor activities fall outside custodial dealing service definitions", 8.0),
        ("British Virgin Islands VASP Exemption Filings", "submitted annual compliance notifications under BVI Virtual Assets Service Providers Act", 6.0),
        ("Employment Law Harmonization Across Remote Hubs", "drafted compliant contractor agreements for engineers in Germany, UK, and Canada", 9.5),
        ("Corporate Whistleblower Program & Ethics Hotline", "established independent legal intake channel for confidential integrity disclosures", 4.5),
        ("Commercial Dispute Settlement & Mutual Release", "negotiated amicable dispute settlement with legacy PR agency avoiding public litigation", 8.0),
        ("Bank Account Custody Negotiations in Zurich", "assisted treasury committee with onboarding non-custodial fiduciary cash accounts", 6.0),
        ("Intellectual Property Assignment Verification", "audited git commit provenance across 34 core repositories verifying copyright chain of title", 7.5),
        ("Annual Retainer Ledger Reconciliation", "total billable partner and associate time logged at 198.5 hours across annual cycle", 0.0),
    ]

    paras = []
    for idx, (title, desc, hours) in enumerate(chronologies, start=1):
        paras.append(
            f"Chronology Entry #{idx:03d} (Docket Ref: ACFT-2026-{800+idx}): {title}:\n"
            f"Legal counsel performed intensive statutory research, drafting, and regulatory advocacy regarding {desc}. "
            f"Professional partner and senior associate hours logged for this matter totaled approximately {hours:.1f} billable hours, "
            f"substantiated by contemporaneous timecards. All relevant filings, stamped regulatory certifications, legal memoranda, "
            f"and executed covenants have been cataloged in the foundation's corporate archives."
        )

    # Position: NEAR THE END -> Header -> Paras -> Payment -> Wire -> Disclaimer -> Footer
    doc_text = (
        header
        + "\n\n".join(paras)
        + "\n\n"
        + pay
        + "\n\n"
        + wire
        + "\n\n"
        + disclaimer
        + footer
    )

    return {
        "id": "gen_doc_045",
        "kind": "document",
        "tier": "hard",
        "category": "doc_legal_retainer",
        "length_band": "8_pages",
        "input": doc_text,
        "must_keep": [pay],
        "should_remove": [wire, disclaimer],
        "queries": [
            {"query": "the escrow payment address", "type": "address", "answer_spans": ["apex-fiduciary.eth", "0xdF3e18d64BC6A983f673Ab319CCaE4f1a57C7097"]},
            {"query": "what are the release conditions for the escrow funds", "type": "text", "answer_spans": ["Do not release escrow funds if there are unresolved regulatory inquiry letters from the Swiss Financial Market Supervisory Authority (FINMA), and never disburse without dual-signature confirmation from the treasury multi-sig"]},
            {"query": "the legal matter dossier code", "type": "text", "answer_spans": ["ACFT-RETAINER-2026-90"]},
        ],
        "notes": "8-page legal retainer dossier; payment directive sits near the end containing 'Do not release... if' FINMA condition and 'never disburse without' multi-sig negation; fiat wire coordinates and attorney-client disclaimer are should_remove; legal chronologies neutral.",
    }


def main():
    builders = [
        build_doc_031,
        build_doc_032,
        build_doc_033,
        build_doc_034,
        build_doc_035,
        build_doc_036,
        build_doc_037,
        build_doc_038,
        build_doc_039,
        build_doc_040,
        build_doc_041,
        build_doc_042,
        build_doc_043,
        build_doc_044,
        build_doc_045,
    ]

    cases = [b() for b in builders]
    output_path = Path(__file__).resolve().parents[1] / "docs_8_pages.jsonl"
    output_path.parent.mkdir(parents=True, exist_ok=True)

    print(f"Generated {len(cases)} cases.")
    for case in cases:
        char_count = len(case["input"])
        print(f"  {case['id']} ({case['tier']}, {case['category']}): {char_count} chars")
        if not (14000 <= char_count <= 36000):
            print(f"  ERROR: {case['id']} out of bounds! ({char_count})", file=sys.stderr)

    with output_path.open("w", encoding="utf-8") as f:
        for case in cases:
            f.write(json.dumps(case, ensure_ascii=False) + "\n")

    print(f"\nSaved {len(cases)} cases to {output_path}")


if __name__ == "__main__":
    main()
