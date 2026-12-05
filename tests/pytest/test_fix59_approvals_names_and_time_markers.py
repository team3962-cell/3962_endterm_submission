"""Tests for FIX59: names in list_approvals output everywhere, and <:ago:SECONDS> time markers."""
from __future__ import annotations

from pathlib import Path

import pytest

import access_layer.core.approval_record as ar
from access_layer.app.display_names import DisplayNames, short_address
from access_layer.app.messages import _format_list_approvals_text, build_messages
from access_layer.core import PolicyConfig, TokenCap, ToolContext, default_token_list, parse_marker
from access_layer.core.approval_record import ApprovalRecord, describe_entries
from access_layer.dag import Node, RunReport
from access_layer.tools import TOOLS
from access_layer.tools.base import (
    PERMIT2,
    SEPOLIA_AAVE_V3_POOL,
    SEPOLIA_SUSHISWAP_V2_ROUTER,
    SEPOLIA_UNISWAP_V2_ROUTER,
    SUSHISWAP_V2_ROUTER,
    UNISWAP_V2_ROUTER,
)

OWNER = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
ALICE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
ALICE_OFF_BY_ONE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C9"
UNISWAP_OFF_BY_ONE = "0x7a250d5630B4cF539739dF2C5dAcb4c659F2488E"
UNKNOWN = "0x1234567890abcdef1234567890abcdef12345678"
TX_HASH = "0x" + "ab" * 32
NOW = 1_800_000_000.0


def _make_record(tmp_path: Path, *, chain_id: int = 1) -> ApprovalRecord:
    rec = ApprovalRecord(tmp_path / "approvals_record.json")
    uni = SEPOLIA_UNISWAP_V2_ROUTER if chain_id == 11155111 else UNISWAP_V2_ROUTER
    # 1. Known contract (Uniswap V2) recorded with internal spender key
    rec.record_signed(
        display={
            "action": "approve",
            "token": "USDC",
            "token_address": "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48",
            "spender": uni,
            "spender_label": "uniswap_v2_router",
            "amount": "50",
        },
        chain_id=chain_id,
        owner=OWNER,
        run_id="r1",
        step_id="n1",
        tx_hash=TX_HASH,
        signed_message=False,
        auto_approved=False,
        now=NOW - 3 * 3600,
    )
    # 2. Address-book contact (Alice) recorded with raw address in different case
    rec.record_signed(
        display={
            "action": "approve",
            "token": "USDC",
            "token_address": "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48",
            "spender": ALICE.lower(),
            "spender_label": ALICE.lower(),
            "amount": "20",
        },
        chain_id=chain_id,
        owner=OWNER,
        run_id="r2",
        step_id="n1",
        tx_hash=None,
        signed_message=True,
        auto_approved=False,
        now=NOW - 2 * 86_400,
    )
    # 3. Unknown address
    rec.record_signed(
        display={
            "action": "approve",
            "token": "USDC",
            "token_address": "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48",
            "spender": UNKNOWN,
            "spender_label": UNKNOWN,
            "amount": "10",
        },
        chain_id=chain_id,
        owner=OWNER,
        run_id="r3",
        step_id="n1",
        tx_hash=None,
        signed_message=False,
        auto_approved=False,
        now=NOW - 5 * 60,
    )
    return rec


def test_describe_entries_emits_ago_time_markers(tmp_path: Path) -> None:
    rec = _make_record(tmp_path, chain_id=1)
    entries = rec.query(owner=OWNER, chain_id=1, now=NOW, period="all")
    lines = describe_entries(entries, now=NOW)
    assert len(lines) == 3
    # Newest first: 5 min ago (300 s), 3 h ago (10800 s), 2 days ago (172800 s)
    expected_secs = [300, 10_800, 172_800]
    for line, secs in zip(lines, expected_secs):
        prefix = line.split(":", 3)
        marker = ":".join(prefix[:3])
        assert parse_marker(marker) == ("ago", secs)
        assert "UTC" not in line


@pytest.mark.parametrize("chain_id", [1, 31337, 11155111])
def test_list_approvals_tool_formats_all_three_spender_kinds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chain_id: int
) -> None:
    monkeypatch.setattr(ar, "_now", lambda: NOW)
    rec = _make_record(tmp_path, chain_id=chain_id)
    ctx = ToolContext(
        rpc=None,
        chain_id=chain_id,
        account=OWNER,
        tokens=default_token_list(),
        address_book={"Alice": ALICE},
        policy=PolicyConfig(caps={"ETH": TokenCap(per_request="1", per_recipient="1")}),
        run_id="r",
        config={"approval_record": rec},
    )
    tool = TOOLS.get("list_approvals")
    res = tool.run({"period": "all", "kind": "all"}, ctx)
    text = res.value

    uni = SEPOLIA_UNISWAP_V2_ROUTER if chain_id == 11155111 else UNISWAP_V2_ROUTER
    assert f"Uniswap V2 ({short_address(uni)})" in text
    assert f"Alice ({short_address(ALICE.lower())})" in text
    assert f"to {short_address(UNKNOWN)}," in text
    # No raw 40-hex spender addresses or internal keys anywhere in the output (tx hash kept)
    assert uni not in text
    assert ALICE.lower() not in text
    assert UNKNOWN not in text
    assert "uniswap_v2_router" not in text
    assert TX_HASH in text
    assert "<:ago:300>" in text
    assert "<:ago:10800>" in text
    assert "<:ago:172800>" in text

    # Passing the tool output through build_messages (chat bubble path) preserves exact formatting
    nodes = [Node(id="n1", type="tool", call="list_approvals('all', 'all')", parents=[])]
    rep = RunReport(order=["n1"], status={"n1": "ok"}, outputs={"n1": text})
    dn = DisplayNames.build(address_book={"Alice": ALICE}, wallet_address=OWNER, chain_id=chain_id)
    msgs = build_messages(nodes, rep, [], {"Alice": ALICE}, display_names=dn)
    assert len(msgs) == 1
    assert msgs[0]["text"] == text


def test_format_list_approvals_text_handles_multiword_labels_and_rejects_off_by_one() -> None:
    dn = DisplayNames.build(address_book={"Alice": ALICE}, wallet_address=OWNER, chain_id=1)
    raw = "\n".join(
        [
            f"- <:ago:60>: Approval to Uniswap V2 ({UNISWAP_V2_ROUTER}), 10 USDC",
            f"- <:ago:120>: Approval to uniswap_v2_router ({UNISWAP_V2_ROUTER.lower()}), 10 USDC",
            f"- <:ago:180>: Approval to SushiSwap V2 ({SUSHISWAP_V2_ROUTER}), 10 USDC",
            f"- <:ago:240>: Approval to permit2 ({PERMIT2}), 10 USDC",
            f"- <:ago:300>: Approval to {ALICE.lower()}, 10 USDC",
            f"- <:ago:360>: Approval to {ALICE_OFF_BY_ONE}, 10 USDC",
            f"- <:ago:420>: Approval to fake_uniswap ({UNISWAP_OFF_BY_ONE}), 10 USDC",
            f"- <:ago:480>: Approval to {UNKNOWN}, 10 USDC, tx {TX_HASH}",
        ]
    )
    out = _format_list_approvals_text(raw, dn)
    lines = out.splitlines()
    assert f"to Uniswap V2 ({short_address(UNISWAP_V2_ROUTER)})," in lines[0]
    assert "Uniswap Uniswap" not in lines[0]
    assert f"to Uniswap V2 ({short_address(UNISWAP_V2_ROUTER.lower())})," in lines[1]
    assert f"to SushiSwap V2 ({short_address(SUSHISWAP_V2_ROUTER)})," in lines[2]
    assert f"to Permit2 ({short_address(PERMIT2)})," in lines[3]
    assert f"to Alice ({short_address(ALICE.lower())})," in lines[4]
    # Off-by-one and unknown addresses get NO name, short address only
    assert f"to {short_address(ALICE_OFF_BY_ONE)}," in lines[5]
    assert "Alice" not in lines[5]
    assert f"to {short_address(UNISWAP_OFF_BY_ONE)}," in lines[6]
    assert "Uniswap" not in lines[6] and "fake_uniswap" not in lines[6]
    assert f"to {short_address(UNKNOWN)}," in lines[7]
    assert TX_HASH in lines[7]


def test_sepolia_known_contracts_in_list_approvals() -> None:
    dn = DisplayNames.build(address_book={"Alice": ALICE}, wallet_address=OWNER, chain_id=11155111)
    raw = "\n".join(
        [
            f"- <:ago:10>: Approval to uniswap ({SEPOLIA_UNISWAP_V2_ROUTER}), 5 USDC",
            f"- <:ago:20>: Approval to sushiswap ({SEPOLIA_SUSHISWAP_V2_ROUTER}), 5 USDC",
            f"- <:ago:30>: Approval to aave ({SEPOLIA_AAVE_V3_POOL}), 5 USDC",
        ]
    )
    out = _format_list_approvals_text(raw, dn)
    assert f"Uniswap V2 ({short_address(SEPOLIA_UNISWAP_V2_ROUTER)})" in out
    assert f"SushiSwap V2 ({short_address(SEPOLIA_SUSHISWAP_V2_ROUTER)})" in out
    assert f"Aave V3 ({short_address(SEPOLIA_AAVE_V3_POOL)})" in out
