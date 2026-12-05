"""Wallet / RPC node block-sync barrier tests (rpc_behind_wallet, nonce floor, bridge protocol)."""
from __future__ import annotations

import asyncio
from decimal import Decimal
import json
from pathlib import Path
from typing import Any

import pytest
from websockets.asyncio.client import connect

from access_layer.bridge import BridgeServer
from access_layer.core import (
    FakeRpc,
    ModuleError,
    PolicyConfig,
    SignRequest,
    SyncedRpcClient,
    TokenCap,
    ToolContext,
    next_tx_nonce,
    wait_for_block,
)
from access_layer.dag import DictEntry, Node, run_dag
from access_layer.dag.executor import _verify_mined_when_seen

REPO = (Path(__file__).resolve().parents[2] / "source")
ORIGIN = "http://127.0.0.1:5173"
ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
RECIPIENT = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
TX_HASH = "0x" + "ab" * 32
BLOCK_HASH = "0x" + "cd" * 32
TX_SR = SignRequest(
    kind="transaction",
    chain_id=11155111,
    summary="send 1 ETH",
    tx={"to": RECIPIENT, "value": hex(10**18), "data": "0x"},
)


def _lagging_rpc(
    blocks: list[int],
    *,
    mined_at: int = 100,
    tx_sr: SignRequest = TX_SR,
    balance_before: int = 10 * 10**18,
    balance_after: int = 5 * 10**18,
    pending_nonce: int = 0,
) -> tuple[FakeRpc, list[str]]:
    """Fake RPC whose eth_blockNumber advances through ``blocks`` on each poll."""
    calls: list[str] = []
    block_idx = 0
    current_block = blocks[0] if blocks else 0

    def handler(method: str, params: list[Any]) -> Any:
        nonlocal block_idx, current_block
        calls.append(method)
        if method == "eth_blockNumber":
            idx = min(block_idx, len(blocks) - 1)
            block_idx += 1
            current_block = blocks[idx]
            return hex(current_block)
        if method == "eth_getBalance":
            return hex(balance_after if current_block >= mined_at else balance_before)
        if method == "eth_estimateGas":
            return "0x5208"
        if method == "eth_gasPrice":
            return "0x3b9aca00"
        if method == "eth_getTransactionCount":
            return hex(pending_nonce)
        if method == "eth_getTransactionByHash":
            if current_block < mined_at:
                return None
            assert tx_sr.tx is not None
            return {
                "from": ACCOUNT,
                "to": tx_sr.tx["to"],
                "value": tx_sr.tx["value"],
                "input": tx_sr.tx["data"],
            }
        if method == "eth_getTransactionReceipt":
            if current_block < mined_at:
                return None
            return {"status": "0x1", "blockNumber": hex(mined_at), "blockHash": BLOCK_HASH}
        raise AssertionError(f"unexpected RPC call: {method} {params!r}")

    return FakeRpc(handler), calls


def test_no_minimum_block_does_not_wait_or_poll() -> None:
    def handler(method: str, params: list[Any]) -> Any:
        if method == "eth_blockNumber":
            raise AssertionError("eth_blockNumber must not be called when no min_block is set")
        if method == "eth_getBalance":
            return hex(3 * 10**18)
        raise AssertionError(f"unexpected method: {method}")

    inner = FakeRpc(handler)
    assert wait_for_block(inner, None) is None
    synced = SyncedRpcClient(inner, timeout=0.05, interval=0.005)
    assert synced.call("eth_getBalance", [ACCOUNT, "latest"]) == hex(3 * 10**18)
    assert [m for m, _ in inner.calls] == ["eth_getBalance"]


def test_synced_rpc_catches_up_after_n_polls(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr("access_layer.core.rpc.time.sleep", lambda s: sleeps.append(s))

    inner, calls = _lagging_rpc([98, 99, 100, 101], mined_at=100)
    synced = SyncedRpcClient(inner, timeout=5.0, interval=0.01)
    synced.note_wallet_block(100)

    bal = synced.call("eth_getBalance", [ACCOUNT, "latest"])
    assert bal == hex(5 * 10**18)
    assert calls.count("eth_blockNumber") == 3
    assert calls[-1] == "eth_getBalance"
    assert len(sleeps) >= 2

    # Already synced to block 100: another read does not re-poll eth_blockNumber.
    synced.call("eth_getBalance", [ACCOUNT, "latest"])
    assert calls.count("eth_blockNumber") == 3

    # A newer transaction raises the barrier to block 101: waits again.
    synced.note_wallet_block(101)
    synced.call("eth_getBalance", [ACCOUNT, "latest"])
    assert calls.count("eth_blockNumber") == 4


def test_synced_rpc_never_catches_up_raises_rpc_behind_wallet() -> None:
    inner, calls = _lagging_rpc([95], mined_at=100)
    synced = SyncedRpcClient(inner, timeout=0.04, interval=0.01)
    synced.note_wallet_block(100)

    with pytest.raises(ModuleError) as exc_info:
        synced.call("eth_getBalance", [ACCOUNT, "latest"])

    err = exc_info.value
    assert err.code == "rpc_behind_wallet"
    assert "95" in err.message and "100" in err.message
    assert "your wallet" in err.message
    assert err.details["rpc_block"] == 95
    assert err.details["wallet_block"] == 100
    assert "eth_getBalance" not in calls


def test_wait_for_block_is_cancellable() -> None:
    inner, calls = _lagging_rpc([90], mined_at=100)
    checks = 0

    def cancel_soon() -> None:
        nonlocal checks
        checks += 1
        if checks >= 2:
            raise ModuleError("app", "stopped", "run stopped by user")

    with pytest.raises(ModuleError) as exc_info:
        wait_for_block(inner, 100, timeout=60.0, interval=0.01, check_cancelled=cancel_soon)

    assert exc_info.value.code == "stopped"
    assert calls.count("eth_blockNumber") == 1


def test_verify_mined_when_seen_waits_for_block_barrier(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("access_layer.core.rpc.time.sleep", lambda _s: None)
    inner, calls = _lagging_rpc([48, 49, 50], mined_at=50)
    ctx = ToolContext(
        rpc=inner,
        chain_id=11155111,
        account=ACCOUNT,
        config={"rpc_sync_timeout_s": 5.0, "rpc_sync_poll_interval_s": 0.01},
    )
    _verify_mined_when_seen(ctx, TX_HASH, TX_SR, None, min_block=50)
    assert calls.count("eth_blockNumber") == 3
    assert calls.count("eth_getTransactionByHash") == 1
    assert calls.count("eth_getTransactionReceipt") == 1


def test_verify_mined_when_seen_fails_with_rpc_behind_wallet_when_stuck() -> None:
    inner, calls = _lagging_rpc([45], mined_at=50)
    ctx = ToolContext(
        rpc=inner,
        chain_id=11155111,
        account=ACCOUNT,
        config={"rpc_sync_timeout_s": 0.04, "rpc_sync_poll_interval_s": 0.01},
    )
    with pytest.raises(ModuleError) as exc_info:
        _verify_mined_when_seen(ctx, TX_HASH, TX_SR, None, min_block=50)

    assert exc_info.value.code == "rpc_behind_wallet"
    assert "45" in exc_info.value.message and "50" in exc_info.value.message
    assert "eth_getTransactionByHash" not in calls


def test_run_dag_waits_for_wallet_block_before_receipt_and_next_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("access_layer.core.rpc.time.sleep", lambda _s: None)
    inner, calls = _lagging_rpc(
        [98, 99, 100],
        mined_at=100,
        balance_before=10 * 10**18,
        balance_after=5 * 10**18,
    )
    nodes = [
        Node(id="n1", type="tool", call="send(<crypto_address_1>, <amount_1>, <currency_1>)", parents=[]),
        Node(id="n2", type="tool", call="get_bal(<currency_1>)", parents=["n1"]),
    ]
    entries = [
        DictEntry(placeholder="<crypto_address_1>", value=RECIPIENT, origins={"user"}),
        DictEntry(placeholder="<amount_1>", value="1", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]
    ctx = ToolContext(
        rpc=inner,
        chain_id=11155111,
        account=ACCOUNT,
        run_id="run-sync-ok",
        policy=PolicyConfig(caps={"ETH": TokenCap(per_request="5", per_recipient="5")}),
        config={"rpc_sync_timeout_s": 5.0, "rpc_sync_poll_interval_s": 0.01},
    )

    def submit(step_id: str, sr: SignRequest) -> dict[str, Any]:
        return {
            "id": f"run-sync-ok:{step_id}",
            "status": "success",
            "hash": TX_HASH,
            "block_number": 100,
            "block_hash": BLOCK_HASH,
            "receipt": {"status": "success", "blockNumber": "100", "blockHash": BLOCK_HASH},
        }

    report = run_dag(nodes, entries, ctx, approve=lambda *_a: True, submit=submit)
    assert not report.cancelled
    assert report.errors == []
    assert report.status == {"n1": "ok", "n2": "ok"}
    assert report.outputs["n2"] == Decimal("5")
    assert calls.count("eth_blockNumber") == 3
    # eth_blockNumber must be polled before eth_getTransactionByHash.
    assert calls.index("eth_blockNumber") < calls.index("eth_getTransactionByHash")


def test_run_dag_fails_with_rpc_behind_wallet_when_node_never_catches_up() -> None:
    inner, _calls = _lagging_rpc([190], mined_at=200)
    nodes = [
        Node(id="n1", type="tool", call="send(<crypto_address_1>, <amount_1>, <currency_1>)", parents=[]),
    ]
    entries = [
        DictEntry(placeholder="<crypto_address_1>", value=RECIPIENT, origins={"user"}),
        DictEntry(placeholder="<amount_1>", value="1", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]
    ctx = ToolContext(
        rpc=inner,
        chain_id=11155111,
        account=ACCOUNT,
        run_id="run-sync-fail",
        policy=PolicyConfig(caps={"ETH": TokenCap(per_request="5", per_recipient="5")}),
        config={"rpc_sync_timeout_s": 0.04, "rpc_sync_poll_interval_s": 0.01},
    )

    def submit(step_id: str, sr: SignRequest) -> dict[str, Any]:
        return {
            "id": f"run-sync-fail:{step_id}",
            "status": "success",
            "hash": TX_HASH,
            "block_number": 200,
            "block_hash": BLOCK_HASH,
            "receipt": {"status": "success", "blockNumber": "200"},
        }

    report = run_dag(nodes, entries, ctx, approve=lambda *_a: True, submit=submit)
    assert report.cancelled is True
    assert report.cancel_reason == "rpc_behind_wallet"
    assert report.errors[0]["code"] == "rpc_behind_wallet"
    assert "190" in report.errors[0]["message"] and "200" in report.errors[0]["message"]


def test_run_dag_without_wallet_block_number_skips_eth_block_number() -> None:
    def handler(method: str, params: list[Any]) -> Any:
        if method == "eth_blockNumber":
            raise AssertionError("eth_blockNumber must not be called when wallet sent no block_number")
        if method == "eth_getBalance":
            return hex(10 * 10**18)
        if method == "eth_estimateGas":
            return "0x5208"
        if method == "eth_gasPrice":
            return "0x3b9aca00"
        if method == "eth_getTransactionByHash":
            return {"from": ACCOUNT, "to": RECIPIENT, "value": hex(10**18), "input": "0x"}
        if method == "eth_getTransactionReceipt":
            return {"status": "0x1", "blockNumber": "0x1"}
        raise AssertionError(f"unexpected method: {method}")

    nodes = [
        Node(id="n1", type="tool", call="send(<crypto_address_1>, <amount_1>, <currency_1>)", parents=[]),
    ]
    entries = [
        DictEntry(placeholder="<crypto_address_1>", value=RECIPIENT, origins={"user"}),
        DictEntry(placeholder="<amount_1>", value="1", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]
    ctx = ToolContext(
        rpc=FakeRpc(handler),
        chain_id=11155111,
        account=ACCOUNT,
        run_id="run-no-bn",
        policy=PolicyConfig(caps={"ETH": TokenCap(per_request="5", per_recipient="5")}),
    )

    def submit(step_id: str, sr: SignRequest) -> dict[str, Any]:
        return {"id": f"run-no-bn:{step_id}", "status": "success", "hash": TX_HASH, "receipt": {"status": "success"}}

    report = run_dag(nodes, entries, ctx, approve=lambda *_a: True, submit=submit)
    assert not report.cancelled
    assert report.status == {"n1": "ok"}


def test_next_tx_nonce_uses_max_of_pending_and_last_wallet_nonce_plus_one() -> None:
    behind_rpc, _ = _lagging_rpc([100], mined_at=100, pending_nonce=5)
    assert next_tx_nonce(behind_rpc, ACCOUNT) == 5
    assert next_tx_nonce(behind_rpc, ACCOUNT, last_wallet_nonce=7) == 8

    synced = SyncedRpcClient(behind_rpc, timeout=0.05, interval=0.01)
    synced.note_wallet_block(100)
    synced.note_wallet_nonce(7)
    assert synced.next_tx_nonce(ACCOUNT) == 8

    ahead_rpc, _ = _lagging_rpc([100], mined_at=100, pending_nonce=10)
    synced_ahead = SyncedRpcClient(ahead_rpc, timeout=0.05, interval=0.01)
    synced_ahead.note_wallet_nonce(7)
    assert synced_ahead.next_tx_nonce(ACCOUNT) == 10


@pytest.mark.asyncio
async def test_bridge_server_strictly_validates_block_number_and_block_hash() -> None:
    server = BridgeServer(port=0)
    await server.start()
    try:
        async with connect(f"ws://127.0.0.1:{server.port}/", origin=ORIGIN) as ws:
            await ws.send(
                json.dumps({"v": 1, "type": "hello", "address": ACCOUNT, "chainId": 11155111, "wallet": "Fake"})
            )
            await server.wait_connected(2)

            task = asyncio.create_task(server.request(TX_SR, "n1", "run-bn", timeout=5))
            req = json.loads(await ws.recv())
            assert req["id"] == "run-bn:n1"

            # Invalid block_number / block_hash values must be dropped without resolving the request.
            for bad in (
                {"block_number": -1},
                {"block_number": True},
                {"block_number": "42"},
                {"block_number": 42.5},
                {"block_number": 42, "block_hash": "0x1234"},
            ):
                await ws.send(
                    json.dumps(
                        {
                            "v": 1,
                            "type": "result",
                            "id": "run-bn:n1",
                            "status": "success",
                            "hash": TX_HASH,
                            **bad,
                        }
                    )
                )
            await asyncio.sleep(0.05)
            assert not task.done()

            # Valid non-negative int block_number + 32-byte block_hash resolves cleanly.
            await ws.send(
                json.dumps(
                    {
                        "v": 1,
                        "type": "result",
                        "id": "run-bn:n1",
                        "status": "success",
                        "hash": TX_HASH,
                        "block_number": 42,
                        "block_hash": BLOCK_HASH,
                        "receipt": {"status": "success", "blockNumber": "42", "blockHash": BLOCK_HASH},
                    }
                )
            )
            res = await task
            assert res.status == "success"
            assert res.block_number == 42
            assert res.block_hash == BLOCK_HASH
    finally:
        await server.stop()


def test_bridge_ts_reports_block_number_and_block_hash() -> None:
    bridge_ts = (REPO / "web" / "src" / "bridge.ts").read_text(encoding="utf-8")
    assert "block_number: blockNum" in bridge_ts
    assert "block_hash: blockHash" in bridge_ts
    assert "blockHash" in bridge_ts
