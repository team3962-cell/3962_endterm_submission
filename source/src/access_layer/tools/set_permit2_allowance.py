"""set_permit2_allowance(token, spender, amount): build an UNSIGNED Permit2 approve call. Python never signs.

Purpose:
    The owner records a Permit2 allowance on chain without a signature: an unsigned
    `Permit2.approve(token, spender, amount, expiration)` transaction. The spender can then pull up
    to `amount` with `permit2_transferfrom` until `expiration` (policy.permit_expiry_seconds from now,
    30 minutes by default).
    Permit2 can only move tokens the owner already allowed it to move with `approve_permit2`.

Inputs / Outputs:
    - args: {"token": str, "spender": protocol name or 0x address, "amount": human amount}
    - returns: ToolResult(sign_request=SignRequest(kind="transaction", tx.to=PERMIT2, ...))

Failure codes:
    - ModuleError("tool.set_permit2_allowance", "bad_arguments" | "missing_context" | "bad_symbol"
      | "unknown_token" | "native_not_approvable" | "bad_amount" | "unlimited_rejected"
      | "too_many_decimals" | "bad_spender" | "unknown_spender" | "spender_not_on_chain"
      | "no_contract_code" | "allowance_failed", ...)
"""
from __future__ import annotations
from typing import Any

from ..core import ArgSpec, SignRequest, ToolContext, ToolResult, ToolSpec
from ..core.abi import SELECTORS, enc_address, enc_uint
from .base import (
    PERMIT2,
    TOOLS,
    Tool,
    address,
    permit2_deadline,
    exact_approval_amount,
    format_amount,
    read_erc20_allowance,
    require_contract_code,
    resolve_spender,
    resolve_token,
)

_PERMIT2_UNLIMITED = 2**160 - 1


class SetPermit2AllowanceTool(Tool):
    spec = ToolSpec(
        name="set_permit2_allowance",
        description=(
            "Build an unsigned Permit2.approve(token, spender, amount, expiration) transaction that "
            "records a Permit2 allowance on chain (exact amount, expiry from policy.permit_expiry_seconds)."
        ),
        exec_class="sign",
        args=[
            ArgSpec(name="token", accepted=["currency", "output:doc_search:currency"], description="ERC-20 token symbol"),
            ArgSpec(
                name="spender",
                accepted=["string", "crypto_address", "output:websearch:address", "output:doc_search:address", "output:check_registry"],
                description="protocol name from the spender table or 0x address",
            ),
            ArgSpec(
                name="amount",
                accepted=["amount", "number", "output:math", "output:websearch:amount", "output:doc_search:amount", "output:get_bal"],
                description="exact human-unit amount below 2**160 - 1",
            ),
        ],
    )

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.check_args(args)
        token = resolve_token(self, args["token"], ctx)
        if token.is_native or token.address is None:
            raise self.error("native_not_approvable", "ETH is native and cannot be used with Permit2")
        owner = address(self, self.require(ctx.account, "account"), "owner")
        spender, label = resolve_spender(self, args["spender"], ctx, allow_raw=True)
        if spender.lower() == owner.lower():
            raise self.error("bad_arguments", "spender cannot be the connected account")
        raw = exact_approval_amount(self, token, args["amount"], ctx)
        if raw >= _PERMIT2_UNLIMITED:
            raise self.error("unlimited_rejected", "Permit2 amount must be below 2**160 - 1")
        require_contract_code(self, ctx, PERMIT2, "permit2")
        expiration = permit2_deadline(ctx)
        human = format_amount(ctx.tokens.from_base_units(raw, token))
        # Informational: Permit2 can only move what the token lets it move (approve_permit2).
        erc20_to_permit2 = read_erc20_allowance(self, ctx, token.address, owner, PERMIT2)
        data = (
            SELECTORS["approve(address,address,uint160,uint48)"]
            + enc_address(token.address)
            + enc_address(spender)
            + enc_uint(raw)
            + enc_uint(expiration)
        )
        display = {
            "action": "set_permit2_allowance",
            "token": token.symbol,
            "token_address": token.address,
            "spender": spender,
            "spender_label": label,
            "amount": human,
            "amount_base_units": str(raw),
            "expiration": expiration,
            "permit2": PERMIT2,
            "erc20_allowance_to_permit2": format_amount(ctx.tokens.from_base_units(erc20_to_permit2, token)),
        }
        return ToolResult(
            tool=self.spec.name,
            value={"token": token.symbol, "spender": spender, "amount": human, "expiration": expiration},
            sign_request=SignRequest(
                kind="transaction",
                chain_id=ctx.chain_id,
                summary=(
                    f"Record a Permit2 allowance: {label} ({spender}) may move up to {human} "
                    f"{token.symbol} through Permit2 until {expiration}"
                ),
                tx={"to": PERMIT2, "value": "0x0", "data": data},
                display=display,
            ),
        )


TOOLS.register("set_permit2_allowance")(SetPermit2AllowanceTool())
