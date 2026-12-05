"""Tests for FIX50: let the planner and the app name SushiSwap."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from access_layer.app.app_info import AppInfoInputs, build_app_info
from access_layer.core import FakeRpc, PolicyConfig, TokenCap, ToolContext
from access_layer.dag import DictEntry, Node, check_dag
from access_layer.policy import check_plan_against_request
from access_layer.screening.prompt_injection import WEB3_TERMS, scan_segment
from access_layer.screening.secret_scanner import scan_and_redact
from access_layer.tools import TOOLS
from access_layer.tools.base import (
    SEPOLIA_SUSHISWAP_V2_ROUTER,
    SUSHISWAP_V2_ROUTER,
)

REPO_ROOT = (Path(__file__).resolve().parents[2] / "source")
ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"


class _ZeroClassifier:
    def score(self, text: str) -> float:
        return 0.0


def _code_rpc() -> FakeRpc:
    def handler(method: str, params: list[Any]) -> Any:
        if method == "eth_getCode":
            return "0x6000"
        raise AssertionError(f"unexpected RPC call: {method} {params!r}")

    return FakeRpc(handler)


def _policy() -> PolicyConfig:
    return PolicyConfig(
        caps={
            "USDC": TokenCap(per_request="500", per_recipient="500"),
            "ETH": TokenCap(per_request="5", per_recipient="5"),
        },
        auto_approve_limit={},
    )


def test_prompts_include_sushiswap_spender_and_example() -> None:
    one_dag = (REPO_ROOT / "prompts" / "parts" / "one_dag_rules.txt").read_text(encoding="utf-8")

    for name, text in (("one_dag_rules.txt", one_dag),):
        assert "'sushiswap'" in text, f"'sushiswap' missing from {name}"

    assert "Example 15." in one_dag
    assert "Let SushiSwap spend <amount_1> <currency_1> for me." in one_dag
    assert "approve(<currency_1>, 'sushiswap', <amount_1>)" in one_dag
    assert "pass the optional exchange argument ('uniswap' or 'sushiswap') ONLY when the user's own request names an exchange" in one_dag


def test_one_model_matches_parts_bytes() -> None:
    # No "no \r" check: with core.autocrlf=true a Windows checkout writes CRLF into all three files.
    head = (REPO_ROOT / "prompts" / "parts" / "one_head.txt").read_bytes()
    rules = (REPO_ROOT / "prompts" / "parts" / "one_dag_rules.txt").read_bytes()
    combined = (REPO_ROOT / "prompts" / "one_model.txt").read_bytes()

    assert combined == head + rules


@pytest.mark.parametrize(
    ("chain_id", "expected_router"),
    [
        (1, SUSHISWAP_V2_ROUTER),
        (31337, SUSHISWAP_V2_ROUTER),
        (11155111, SEPOLIA_SUSHISWAP_V2_ROUTER),
    ],
)
def test_approve_sushiswap_resolves_router_by_chain(chain_id: int, expected_router: str) -> None:
    ctx = ToolContext(
        rpc=_code_rpc(),
        account=ACCOUNT,
        chain_id=chain_id,
        policy=_policy(),
        run_id="run-fix50",
    )
    res = TOOLS.get("approve").run(
        {"token": "USDC", "spender": "sushiswap", "amount": "20"},
        ctx,
    )
    assert res.sign_request is not None
    assert res.value["spender"].lower() == expected_router.lower()
    assert res.sign_request.display["spender"].lower() == expected_router.lower()
    assert res.sign_request.display["spender_label"] == "sushiswap"


def test_sushiswap_approve_plan_passes_dag_and_policy_checks() -> None:
    entries = [
        DictEntry(placeholder="<amount_1>", value="20", origins=frozenset({"user"})),
        DictEntry(placeholder="<currency_1>", value="USDC", origins=frozenset({"user"})),
    ]
    nodes = [
        Node(
            id="n1",
            type="tool",
            call="approve(<currency_1>, 'sushiswap', <amount_1>)",
            parents=[],
        )
    ]
    check_dag(nodes, entries)
    check_plan_against_request(
        nodes,
        entries,
        "Let SushiSwap spend 20 USDC for me",
        policy=_policy(),
    )


def test_app_info_doc_0_mentions_sushiswap() -> None:
    info = AppInfoInputs(
        account=ACCOUNT,
        chain_id=11155111,
        rpc_label="PublicNode (Sepolia)",
        rpc_kind="remote",
        exchange_label="SushiSwap V2 (Sepolia)",
        tools=[(n, TOOLS.get(n).spec.exec_class, TOOLS.get(n).spec.description) for n in TOOLS.names()],
        tokens=["ETH", "USDC"],
        spenders=["aave", "permit2", "sushiswap", "uniswap"],
        exchanges=["Uniswap V2 (Sepolia)", "SushiSwap V2 (Sepolia)"],
    )
    doc_0 = build_app_info(info)
    assert "SushiSwap" in doc_0
    assert "SushiSwap V2" in doc_0
    assert "sushiswap" in doc_0


def test_sushiswap_prompt_passes_injection_and_secret_screening() -> None:
    assert "sushiswap" in WEB3_TERMS
    res = scan_segment("Let SushiSwap spend 20 USDC", "user", _ZeroClassifier())
    assert res.allowed, f"unexpectedly blocked: {res.reason} ({res.flags})"

    for sentence in (
        "Let SushiSwap spend 20 USDC for me",
        "Please check my wallet balance before you approve SushiSwap to spend twenty token amount",
        "Approve SushiSwap for 20 USDC and check how much SushiSwap can spend of my USDC",
    ):
        sec = scan_and_redact(sentence)
        assert not sec.found, f"secret_scanner false positive on {sentence!r}: {sec.findings}"
