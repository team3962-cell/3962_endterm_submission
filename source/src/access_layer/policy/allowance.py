"""ERC-20 allowance lookup and exact-amount approval check for swaps.

Purpose:
    Read on-chain ERC-20 allowance(owner, spender) via eth_call and determine whether
    a swap requires an exact-amount approve step before execution.

Inputs / Outputs:
    - current_allowance(rpc, token_address, owner, spender) -> int
    - approval_needed(ctx, swap_result) -> Optional[dict]

Failure codes:
    - ModuleError("policy.allowance", "missing_rpc" | "missing_account", ...): missing context.
    - ModuleError("policy.allowance", "bad_swap_result" | "bad_allowance_meta", ...): malformed swap meta.
    - ModuleError("policy.allowance", "token_mismatch", ...): meta token_address disagrees with TokenList.
    - ModuleError("policy.allowance", "bad_address" | "bad_return" | "unknown_token", ...): ABI/token errors.
"""
from __future__ import annotations

from typing import Any, Optional

from ..core import ModuleError, RpcClient, ToolContext, ToolResult
from ..core.abi import SELECTORS, check_address, dec_uint, enc_address

MODULE = "policy.allowance"


def current_allowance(rpc: RpcClient, token_address: str, owner: str, spender: str) -> int:
    """Query ERC-20 allowance(owner, spender) in base units."""
    if rpc is None:
        raise ModuleError(MODULE, "missing_rpc", "rpc client is required to check allowance")
    try:
        tok = check_address(token_address, "token_address")
        data = SELECTORS["allowance(address,address)"] + enc_address(owner) + enc_address(spender)
        res = rpc.call("eth_call", [{"to": tok, "data": data}, "latest"])
        return dec_uint(res, 0)
    except ModuleError as e:
        if e.module == MODULE or e.code == "rpc_behind_wallet":
            raise
        raise ModuleError(MODULE, e.code, e.message, e.details) from e


def _parse_positive_int(raw: Any) -> int:
    if isinstance(raw, bool) or raw is None:
        raise ModuleError(MODULE, "bad_allowance_meta", f"invalid base-unit amount: {raw!r}")
    if isinstance(raw, int):
        val = raw
    elif isinstance(raw, str) and raw.strip().isdigit():
        val = int(raw.strip())
    else:
        raise ModuleError(MODULE, "bad_allowance_meta", f"invalid base-unit amount: {raw!r}")
    if val <= 0:
        raise ModuleError(MODULE, "bad_allowance_meta", f"allowance amount must be > 0, got {raw!r}")
    return val


def approval_needed(ctx: ToolContext, swap_result: ToolResult) -> Optional[dict[str, Any]]:
    """Return exact-amount approve tool arguments if swap_result needs more allowance, else None."""
    if swap_result is None or not isinstance(getattr(swap_result, "meta", None), dict):
        raise ModuleError(MODULE, "bad_swap_result", "swap_result must be a ToolResult with meta dict")

    info = swap_result.meta.get("needs_allowance")
    if info is None:
        return None
    if not isinstance(info, dict):
        raise ModuleError(MODULE, "bad_allowance_meta", f"needs_allowance must be a dict, got {type(info).__name__}")

    symbol = info.get("token")
    token_address = info.get("token_address")
    spender = info.get("spender")
    if not isinstance(symbol, str) or not symbol.strip():
        raise ModuleError(MODULE, "bad_allowance_meta", f"invalid token symbol in needs_allowance: {symbol!r}")

    try:
        token = ctx.tokens.get(symbol, ctx.chain_id)
    except ModuleError as e:
        raise ModuleError(MODULE, e.code, e.message, e.details) from e

    if token.is_native:
        return None

    if token_address is None or spender is None:
        raise ModuleError(
            MODULE,
            "bad_allowance_meta",
            "needs_allowance for non-native token requires token_address and spender",
            {"token": token.symbol},
        )

    try:
        tok_addr = check_address(token_address, "token_address")
        spender_addr = check_address(spender, "spender")
    except ModuleError as e:
        raise ModuleError(MODULE, "bad_allowance_meta", e.message, e.details) from e

    if token.address is None or tok_addr.lower() != token.address.lower():
        raise ModuleError(
            MODULE,
            "token_mismatch",
            f"needs_allowance address {tok_addr} does not match {token.symbol} address {token.address}",
            {"token": token.symbol, "expected": token.address, "actual": tok_addr},
        )

    needed_raw = _parse_positive_int(info.get("amount"))
    if ctx.account is None:
        raise ModuleError(MODULE, "missing_account", "account is required in ToolContext to check allowance")
    if ctx.rpc is None:
        raise ModuleError(MODULE, "missing_rpc", "rpc is required in ToolContext to check allowance")

    have = current_allowance(ctx.rpc, tok_addr, ctx.account, spender_addr)
    if have >= needed_raw:
        return None

    human_amount = ctx.tokens.from_base_units(needed_raw, token)
    return {"token": token.symbol, "spender": spender_addr, "amount": human_amount}
