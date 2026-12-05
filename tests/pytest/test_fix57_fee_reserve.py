"""Tests for FIX57: EIP-1559 gas reserve and upper-estimate preview fee (FL-047)."""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from access_layer.core import FakeRpc, PolicyConfig, TokenCap, ToolContext
from access_layer.core.tokens import default_token_list, format_amount
from access_layer.dag import DictEntry, parse_dag, run_dag
from access_layer.dag.preview_state import estimate_first_tx_gas
from access_layer.tools import TOOLS as REAL_TOOLS

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
ALICE = "0x1111111111111111111111111111111111111111"


def _yaml_dag(*nodes: str) -> str:
    return "nodes:\n" + "\n".join(f"  - {n}" for n in nodes) + "\n"


def _policy() -> PolicyConfig:
    return PolicyConfig(caps={"ETH": TokenCap(per_request="2", per_recipient="2")})


def _make_fee_rpc(
    *,
    bal_wei: int,
    gas_used: int = 21_000,
    gas_price: int | None = 21,
    base_fee: int | None = None,
    priority_fee: int | None = None,
    use_block_for_base_fee: bool = False,
) -> FakeRpc:
    def handler(method: str, params: list[Any]) -> Any:
        if method == "eth_chainId":
            return hex(31337)
        if method == "eth_getBalance":
            return hex(bal_wei)
        if method == "eth_estimateGas":
            return hex(gas_used)
        if method == "eth_gasPrice":
            if gas_price is None:
                raise RuntimeError("eth_gasPrice unsupported")
            return hex(gas_price)
        if method == "eth_feeHistory":
            if base_fee is None or use_block_for_base_fee:
                raise RuntimeError("eth_feeHistory unsupported")
            return {
                "oldestBlock": "0x1",
                "baseFeePerGas": [hex(base_fee), hex(base_fee)],
                "gasUsedRatio": [0.5],
            }
        if method == "eth_getBlockByNumber":
            if base_fee is None:
                raise RuntimeError("eth_getBlockByNumber unsupported")
            return {"number": "0x1", "baseFeePerGas": hex(base_fee)}
        if method == "eth_maxPriorityFeePerGas":
            if priority_fee is None:
                raise RuntimeError("eth_maxPriorityFeePerGas unsupported")
            return hex(priority_fee)
        raise RuntimeError(f"unexpected method {method}")

    return FakeRpc(handler)


def test_eip1559_whole_balance_send_reserves_2x_base_plus_tip_and_formats_preview() -> None:
    """baseFee 10 gwei + tip 1 gwei with eth_gasPrice 21 wei -> reserves 21,000 * 21 gwei."""
    bal_wei = 911 * 10**15  # 0.911 ETH
    base_fee = 10 * 10**9  # 10 gwei
    tip = 1 * 10**9  # 1 gwei
    expected_max_fee_per_gas = 2 * base_fee + tip  # 21 gwei
    expected_fee_wei = 21_000 * expected_max_fee_per_gas  # 0.000441 ETH
    expected_fee_eth = Decimal(expected_fee_wei) / Decimal(10**18)

    rpc = _make_fee_rpc(
        bal_wei=bal_wei,
        gas_used=21_000,
        gas_price=21,
        base_fee=base_fee,
        priority_fee=tip,
    )
    entries = [
        DictEntry(placeholder="<currency_1>", value="ETH"),
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins={"user"}),
    ]
    dag = parse_dag(
        _yaml_dag(
            '{id: n1, type: tool, call: "get_bal(<currency_1>)", parents: []}',
            '{id: n2, type: tool, call: "send(<crypto_address_1>, <output_1>, <currency_1>)", parents: [n1]}',
        )
    )

    # 1) Whole-balance live send
    submitted: list[Any] = []
    ctx = ToolContext(
        run_id="fix57-eip1559-send",
        account=ACCOUNT,
        rpc=rpc,
        tokens=default_token_list(),
        policy=_policy(),
    )
    rep = run_dag(
        dag,
        entries,
        ctx,
        REAL_TOOLS,
        approve=lambda _n, _s, _r: True,
        submit=lambda _i, req: submitted.append(req) or {"status": "success"},
        verify_receipt=False,
        check=True,
    )
    assert not rep.cancelled
    assert len(submitted) == 1
    sent_wei = int(submitted[0].tx["value"], 16)
    assert sent_wei == bal_wei - expected_fee_wei
    expected_sent_eth = Decimal("0.911") - expected_fee_eth
    assert submitted[0].display["amount"] == format_amount(expected_sent_eth)
    lines = submitted[0].display["summary"]["lines"]
    assert any(
        f"Kept {format_amount(expected_fee_eth)} ETH for the network fee" in line
        for line in lines
    )
    assert any("Network fee: up to about 0.00044 ETH" in line for line in lines)

    # 2) Preview mode shows the upper estimate fee line
    preview_cards: list[dict[str, Any]] = []
    preview_ctx = ToolContext(
        run_id="fix57-eip1559-preview",
        account=ACCOUNT,
        rpc=rpc,
        tokens=default_token_list(),
        policy=_policy(),
    )
    preview_rep = run_dag(
        dag,
        entries,
        preview_ctx,
        REAL_TOOLS,
        preview=True,
        show_preview=lambda _n, summary, _sr, _extra: preview_cards.append(summary),
        check=True,
    )
    assert not preview_rep.cancelled
    assert len(preview_cards) == 1
    assert any(
        "Network fee: up to about 0.00044 ETH" in line
        for line in preview_cards[0]["lines"]
    )


def test_eip1559_uses_latest_block_base_fee_when_fee_history_unsupported() -> None:
    """Falls back to latest block's baseFeePerGas when eth_feeHistory is unavailable."""
    from access_layer.dag.preview_state import estimate_max_fee_per_gas

    rpc = _make_fee_rpc(
        bal_wei=10**18,
        gas_price=21,
        base_fee=10 * 10**9,
        priority_fee=1 * 10**9,
        use_block_for_base_fee=True,
    )
    assert estimate_max_fee_per_gas(rpc) == 21 * 10**9


def test_legacy_node_without_eip1559_falls_back_to_2x_gas_price() -> None:
    """Node without eth_feeHistory / eth_maxPriorityFeePerGas uses 2 * eth_gasPrice."""
    from access_layer.dag.preview_state import estimate_max_fee_per_gas

    bal_wei = 5 * 10**17  # 0.5 ETH
    gas_price = 5 * 10**9  # 5 gwei
    rpc = _make_fee_rpc(
        bal_wei=bal_wei,
        gas_used=21_000,
        gas_price=gas_price,
        base_fee=None,
        priority_fee=None,
    )
    assert estimate_max_fee_per_gas(rpc) == 2 * gas_price

    entries = [
        DictEntry(placeholder="<currency_1>", value="ETH"),
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins={"user"}),
    ]
    dag = parse_dag(
        _yaml_dag(
            '{id: n1, type: tool, call: "get_bal(<currency_1>)", parents: []}',
            '{id: n2, type: tool, call: "send(<crypto_address_1>, <output_1>, <currency_1>)", parents: [n1]}',
        )
    )
    submitted: list[Any] = []
    ctx = ToolContext(
        run_id="fix57-legacy-fallback",
        account=ACCOUNT,
        rpc=rpc,
        tokens=default_token_list(),
        policy=_policy(),
    )
    rep = run_dag(
        dag,
        entries,
        ctx,
        REAL_TOOLS,
        approve=lambda _n, _s, _r: True,
        submit=lambda _i, req: submitted.append(req) or {"status": "success"},
        verify_receipt=False,
        check=True,
    )
    assert not rep.cancelled
    assert len(submitted) == 1
    expected_fee_wei = 21_000 * (2 * gas_price)
    assert int(submitted[0].tx["value"], 16) == bal_wei - expected_fee_wei


def test_never_returns_less_than_gas_price() -> None:
    """maxFeePerGas is never less than eth_gasPrice."""
    from access_layer.dag.preview_state import estimate_max_fee_per_gas

    rpc = _make_fee_rpc(
        bal_wei=10**18,
        gas_price=5 * 10**9,
        base_fee=1 * 10**9,
        priority_fee=1 * 10**9,
    )
    assert estimate_max_fee_per_gas(rpc) == 5 * 10**9


def test_partial_send_exceeding_balance_with_new_fee_refused_insufficient_for_gas() -> None:
    """Partial send that would fit with 21 wei gasPrice but not with EIP-1559 fee is refused."""
    bal_wei = 5 * 10**17  # 0.5 ETH
    rpc = _make_fee_rpc(
        bal_wei=bal_wei,
        gas_used=21_000,
        gas_price=21,
        base_fee=10 * 10**9,
        priority_fee=1 * 10**9,
    )
    # 0.4998 + 0.000441 = 0.500241 > 0.5 ETH
    entries = [
        DictEntry(placeholder="<currency_1>", value="ETH"),
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins={"user"}),
        DictEntry(placeholder="<amount_1>", value=Decimal("0.4998"), origins={"user"}),
    ]
    dag = parse_dag(
        _yaml_dag(
            '{id: n1, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}',
        )
    )
    submitted: list[Any] = []
    ctx = ToolContext(
        run_id="fix57-partial-refused",
        account=ACCOUNT,
        rpc=rpc,
        tokens=default_token_list(),
        policy=_policy(),
    )
    rep = run_dag(
        dag,
        entries,
        ctx,
        REAL_TOOLS,
        approve=lambda _n, _s, _r: True,
        submit=lambda _i, req: submitted.append(req) or {"status": "success"},
        verify_receipt=False,
        check=True,
    )
    assert rep.cancelled
    assert rep.cancel_reason == "insufficient_for_gas"
    assert submitted == []


def test_partial_send_that_fits_is_unchanged() -> None:
    """A partial ETH send whose amount plus fee fits is signed unchanged."""
    bal_wei = 5 * 10**17  # 0.5 ETH
    rpc = _make_fee_rpc(
        bal_wei=bal_wei,
        gas_used=21_000,
        gas_price=21,
        base_fee=10 * 10**9,
        priority_fee=1 * 10**9,
    )
    entries = [
        DictEntry(placeholder="<currency_1>", value="ETH"),
        DictEntry(placeholder="<crypto_address_1>", value=ALICE, origins={"user"}),
        DictEntry(placeholder="<amount_1>", value=Decimal("0.1"), origins={"user"}),
    ]
    dag = parse_dag(
        _yaml_dag(
            '{id: n1, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}',
        )
    )
    submitted: list[Any] = []
    ctx = ToolContext(
        run_id="fix57-partial-ok",
        account=ACCOUNT,
        rpc=rpc,
        tokens=default_token_list(),
        policy=_policy(),
    )
    rep = run_dag(
        dag,
        entries,
        ctx,
        REAL_TOOLS,
        approve=lambda _n, _s, _r: True,
        submit=lambda _i, req: submitted.append(req) or {"status": "success"},
        verify_receipt=False,
        check=True,
    )
    assert not rep.cancelled
    assert len(submitted) == 1
    assert int(submitted[0].tx["value"], 16) == 10**17
    assert submitted[0].display["amount"] == "0.1"


def test_tiny_fee_formatted_sensibly() -> None:
    """Very small fees do not render as 0.000000000000... strings."""
    from access_layer.core import SignRequest

    rpc = _make_fee_rpc(
        bal_wei=10**18,
        gas_used=21_000,
        gas_price=21,
        base_fee=None,
        priority_fee=None,
    )
    sr = SignRequest(
        kind="transaction",
        chain_id=31337,
        summary="Send 0.1 ETH to Alice",
        tx={"to": ALICE, "value": hex(10**17), "data": "0x"},
        display={},
    )
    line, fee_eth = estimate_first_tx_gas(rpc, ACCOUNT, sr)
    # A node reporting a tiny gas price (Sepolia: ~10 wei) is floored to what wallets actually ask.
    from access_layer.dag.preview_state import MIN_MAX_FEE_PER_GAS_WEI, format_fee_line

    assert fee_eth == Decimal(21_000 * MIN_MAX_FEE_PER_GAS_WEI) / Decimal(10**18)
    assert "0.0000000" not in line
    assert line == "Network fee: up to about 0.000063 ETH"
    # The formatter itself never prints long zero strings for a tiny value.
    assert format_fee_line(Decimal("0.000000000000882")) == "Network fee: under 0.000001 ETH"


def test_sepolia_like_node_values_are_floored() -> None:
    """Real Sepolia node values on 1 Dec 2026: baseFee 8 wei, tip 2 wei, gasPrice 10 wei (FL-047)."""
    from access_layer.dag.preview_state import MIN_MAX_FEE_PER_GAS_WEI, estimate_max_fee_per_gas

    rpc = _make_fee_rpc(bal_wei=10**18, gas_used=21_000, gas_price=10, base_fee=8, priority_fee=2)
    assert estimate_max_fee_per_gas(rpc) == MIN_MAX_FEE_PER_GAS_WEI
