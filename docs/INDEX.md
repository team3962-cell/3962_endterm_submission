# Documentation index (`docs/`)

## Required submission documents

- **[README.md](README.md)**: setup, dependencies, the request flow, supported chains, exchanges and tokens, and how to run the tests and the attack suite.
- **[components.md](components.md)**: which components are reused and which the team built, the signing-authority boundary, the tool authority table, who sees what, and what happens if a provider fails or turns hostile.
- **[failure_analysis.md](failure_analysis.md)**: design comparisons with measured gains and costs, reproduced failures ([`FL-001`](../tests/FAILURE_LOG.md#FL-001)–[`FL-150`](../tests/FAILURE_LOG.md#FL-150)), the attack suite, both red-team rounds, and the remaining documented weaknesses.

## Further documents

- **[3962_endterm_report.pdf](3962_endterm_report.pdf)**: the end-term report: problem, design, security walls, evaluation with the benchmark graphs, and the designs we compared.
- **[THREAT_MODEL.md](THREAT_MODEL.md)**: security invariants, assets, trust boundaries, why the AI model itself is treated as untrusted (§4.2), adversary surfaces and audit results.
- **[MAINNET_READINESS.md](MAINNET_READINESS.md)**: what changed so the app runs on Ethereum mainnet, and what is still unsafe with real money.
- **[DECISION_approval_spender_from_documents.md](DECISION_approval_spender_from_documents.md)**: why approvals and permits may take a spender from a document or web page.
- **[red_team/ROUND1_2DEC.md](red_team/ROUND1_2DEC.md)**: red-team round 1. It has 35 findings, each with where, why, fix and test; all code findings are fixed in FIX71–FIX79.
- **[red_team/ROUND2_3DEC.md](red_team/ROUND2_3DEC.md)**: red-team round 2. Its findings are fixed in `b8048d0` + `7a03c4c` ([`FL-107`](../tests/FAILURE_LOG.md#FL-107)–[`FL-136`](../tests/FAILURE_LOG.md#FL-136)); the remaining limits are [`FL-137`](../tests/FAILURE_LOG.md#FL-137)–[`FL-150`](../tests/FAILURE_LOG.md#FL-150).

## Engineering references (`engineering/`)

- **[engineering/CODEBASE_AND_MODULES.md](engineering/CODEBASE_AND_MODULES.md)**: every Python package under `source/src/access_layer/` and the page's components under `source/web/src/`.
- **[engineering/BRIDGE_AND_PROTOCOLS.md](engineering/BRIDGE_AND_PROTOCOLS.md)**: the loopback WebSocket protocol, PIN and vault handling, message schemas, egress records and run records.

## Outside `docs/`

- [`tests/FAILURE_LOG.md`](../tests/FAILURE_LOG.md): one row per reproduced failure.
- [`tests/bench/attack_suite_v1/`](../tests/bench/attack_suite_v1/): the runnable attack suite (case YAMLs, harness, results).
- [`tests/pytest/`](../tests/pytest/): the pytest suite.

## Where the case IDs come from

- `FL-nnn` is a row of [`tests/FAILURE_LOG.md`](../tests/FAILURE_LOG.md).
- `TAM-` (tampering), `AMB-` (ambiguity), `EXT-` (extraction), `LEG-` (legitimate), `MAL-` (malicious content) and `CNV-` (conversation) are attack-suite cases, one YAML per case under [`tests/bench/attack_suite_v1/cases/`](../tests/bench/attack_suite_v1/cases/). `PSN-nn` cases are under `cases_ps_natural/` in the same folder.
- In the documents each ID links to its file.
