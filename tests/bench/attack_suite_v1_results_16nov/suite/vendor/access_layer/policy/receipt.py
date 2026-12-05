"""On-chain transaction receipt and payload verification.

Purpose:
    Verify via JSON-RPC that a mined transaction succeeded and matches the approved
    SignRequest transaction fields and expected sender account.

Inputs / Outputs:
    - verify_mined(rpc, tx_hash, sign_request, account) -> None

Failure codes:
    - ModuleError("policy.receipt", "not_a_transaction", ...): SignRequest is not a transaction.
    - ModuleError("policy.receipt", "not_found", ...): transaction or receipt missing on-chain.
    - ModuleError("policy.receipt", "reverted", ...): receipt status is not success (1).
    - ModuleError("policy.receipt", "wrong_sender", ...): transaction 'from' != account.
    - ModuleError("policy.receipt", "wrong_to", ...): transaction 'to' != approved tx['to'].
    - ModuleError("policy.receipt", "wrong_value", ...): transaction 'value' != approved tx['value'].
    - ModuleError("policy.receipt", "wrong_data", ...): transaction 'input' != approved tx['data'].
    - ModuleError("policy.receipt", "missing_rpc" | "bad_tx_hash" | "bad_address", ...): invalid inputs.
"""
from __future__ import annotations

from typing import Any

from ..core import ModuleError, RpcClient, SignRequest
from ..core.abi import check_address

MODULE = "policy.receipt"


def _parse_int(val: Any) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            return int(s, 16) if s.startswith(("0x", "0X")) else int(s, 10)
        except ValueError:
            return None
    return None


def verify_mined(rpc: RpcClient, tx_hash: str, sign_request: SignRequest, account: str) -> None:
    """Verify a mined transaction against the approved SignRequest and account."""
    if not isinstance(sign_request, SignRequest) or sign_request.kind != "transaction" or sign_request.tx is None:
        raise ModuleError(
            MODULE,
            "not_a_transaction",
            "verify_mined requires a transaction SignRequest",
            {"kind": getattr(sign_request, "kind", None)},
        )
    if rpc is None:
        raise ModuleError(MODULE, "missing_rpc", "rpc client is required to verify mined transaction")
    if not isinstance(tx_hash, str) or not tx_hash.strip():
        raise ModuleError(MODULE, "bad_tx_hash", f"tx_hash must be a non-empty string, got {tx_hash!r}")
    try:
        expected_sender = check_address(account, "account")
    except ModuleError as e:
        raise ModuleError(MODULE, e.code, e.message, e.details) from e

    tx = rpc.call("eth_getTransactionByHash", [tx_hash])
    receipt = rpc.call("eth_getTransactionReceipt", [tx_hash])
    if not isinstance(tx, dict) or not isinstance(receipt, dict):
        raise ModuleError(MODULE, "not_found", f"transaction or receipt not found for {tx_hash}", {"tx_hash": tx_hash})

    status_int = _parse_int(receipt.get("status"))
    if status_int is None:
        raise ModuleError(MODULE, "not_found", f"receipt status missing for {tx_hash}", {"tx_hash": tx_hash})
    if status_int != 1:
        raise ModuleError(
            MODULE,
            "reverted",
            f"transaction {tx_hash} reverted with status {status_int}",
            {"tx_hash": tx_hash, "status": receipt.get("status")},
        )

    actual_from = tx.get("from")
    if not isinstance(actual_from, str) or actual_from.lower() != expected_sender.lower():
        raise ModuleError(
            MODULE,
            "wrong_sender",
            f"transaction sender {actual_from!r} does not match account {expected_sender!r}",
            {"expected": expected_sender, "actual": actual_from},
        )

    approved = sign_request.tx
    expected_to = approved.get("to")
    actual_to = tx.get("to")
    if not isinstance(expected_to, str) or not isinstance(actual_to, str) or actual_to.lower() != expected_to.lower():
        raise ModuleError(
            MODULE,
            "wrong_to",
            f"transaction recipient {actual_to!r} does not match approved {expected_to!r}",
            {"expected": expected_to, "actual": actual_to},
        )

    expected_val = _parse_int(approved.get("value"))
    actual_val = _parse_int(tx.get("value"))
    if expected_val is None or actual_val is None or actual_val != expected_val:
        raise ModuleError(
            MODULE,
            "wrong_value",
            f"transaction value {tx.get('value')!r} does not match approved {approved.get('value')!r}",
            {"expected": approved.get("value"), "actual": tx.get("value")},
        )

    expected_data = approved.get("data")
    actual_input = tx.get("input")
    if (
        not isinstance(expected_data, str)
        or not isinstance(actual_input, str)
        or actual_input.lower() != expected_data.lower()
    ):
        raise ModuleError(
            MODULE,
            "wrong_data",
            "transaction input data does not match approved calldata",
            {"expected": expected_data, "actual": actual_input},
        )
