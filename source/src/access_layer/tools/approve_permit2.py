"""approve_permit2(token, amount): build an UNSIGNED ERC-20 approve(PERMIT2, amount). Python never signs.

Purpose:
    Build an unsigned ERC-20 `approve(PERMIT2, amount)` SignRequest for an exact human-unit amount.

Inputs / Outputs:
    - args: {"token": str, "amount": human amount}
    - returns: ToolResult(sign_request=SignRequest(kind="transaction", ...))

Failure codes:
    - ModuleError("tool.approve_permit2", "bad_arguments" | "bad_symbol" | "unknown_token"
      | "native_not_approvable" | "bad_amount" | "unlimited_rejected" | "too_many_decimals", ...)
"""
from __future__ import annotations
from typing import Any

from ..core import ArgSpec, SignRequest, ToolContext, ToolResult, ToolSpec
from ..core.abi import SELECTORS, enc_address, enc_uint
from .base import (
    PERMIT2,
    TOOLS,
    Tool,
    exact_approval_amount,
    format_amount,
    maybe_build_reset_approve_request,
    require_contract_code,
    resolve_token,
)


class ApprovePermit2Tool(Tool):
    spec = ToolSpec(
        name="approve_permit2",
        description="Build an unsigned ERC-20 approve for Permit2 with an exact amount (never unlimited).",
        exec_class="sign",
        args=[
            ArgSpec(name="token", accepted=["currency", "output:doc_search:currency"], description="ERC-20 token symbol"),
            ArgSpec(
                name="amount",
                accepted=["amount", "number", "output:math", "output:websearch:amount", "output:doc_search:amount", "output:get_bal"],
                description="exact human-unit amount",
            ),
        ],
    )

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.check_args(args)
        token = resolve_token(self, args["token"], ctx)
        raw = exact_approval_amount(self, token, args["amount"], ctx)
        require_contract_code(self, ctx, token.address, token.symbol)
        require_contract_code(self, ctx, PERMIT2, "permit2")
        human = format_amount(ctx.tokens.from_base_units(raw, token))
        reset_sr = maybe_build_reset_approve_request(self, token, PERMIT2, "permit2", raw, ctx)
        data = SELECTORS["approve(address,uint256)"] + enc_address(PERMIT2) + enc_uint(raw)
        display = {
            "action": "approve_permit2",
            "token": token.symbol,
            "token_address": token.address,
            "spender": PERMIT2,
            "spender_label": "permit2",
            "amount": human,
            "amount_base_units": str(raw),
        }
        return ToolResult(
            tool=self.spec.name,
            value={"token": token.symbol, "spender": PERMIT2, "amount": human},
            sign_request=SignRequest(
                kind="transaction",
                chain_id=ctx.chain_id,
                summary=f"Allow permit2 ({PERMIT2}) to spend up to {human} {token.symbol}",
                tx={"to": token.address, "value": "0x0", "data": data},
                display=display,
            ),
            reset_sign_request=reset_sr,
        )


TOOLS.register("approve_permit2")(ApprovePermit2Tool())
