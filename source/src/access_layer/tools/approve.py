"""approve(token, spender, amount): builds an UNSIGNED exact-amount ERC-20 approve. Never unlimited.

Spender accepts a spender table name (`string`) or a trusted `crypto_address` (`user`,
`paste`, or `address_book` origin, including pre-resolved ENS names, enforced by
`dag.static_checks` and `policy._verify`).
"""
from __future__ import annotations
from typing import Any

from ..core import ArgSpec, SignRequest, ToolContext, ToolResult, ToolSpec
from ..core.abi import SELECTORS, enc_address, enc_uint
from .base import (
    TOOLS,
    Tool,
    exact_approval_amount,
    format_amount,
    maybe_build_reset_approve_request,
    require_contract_code,
    resolve_spender,
    resolve_token,
)


class ApproveTool(Tool):
    spec = ToolSpec(
        name="approve",
        description="Build an unsigned ERC-20 approve for an exact amount (never unlimited).",
        exec_class="sign",
        args=[
            ArgSpec(name="token", accepted=["currency", "output:doc_search:currency"], description="ERC-20 token symbol"),
            ArgSpec(name="spender", accepted=["string", "crypto_address", "output:websearch:address", "output:doc_search:address", "output:check_registry"],
                    description="protocol name from the spender table or 0x address"),
            ArgSpec(name="amount",
                    accepted=["amount", "number", "output:math", "output:websearch:amount", "output:doc_search:amount", "output:get_bal"],
                    description="exact human-unit amount"),
        ],
    )

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.check_args(args)
        token = resolve_token(self, args["token"], ctx)
        spender, label = resolve_spender(self, args["spender"], ctx, allow_raw=True)
        raw = exact_approval_amount(self, token, args["amount"], ctx)
        require_contract_code(self, ctx, token.address, token.symbol)
        human = format_amount(ctx.tokens.from_base_units(raw, token))
        reset_sr = maybe_build_reset_approve_request(self, token, spender, label, raw, ctx)
        data = SELECTORS["approve(address,uint256)"] + enc_address(spender) + enc_uint(raw)
        display = {"action": "approve", "token": token.symbol, "token_address": token.address,
                   "spender": spender, "spender_label": label, "amount": human, "amount_base_units": str(raw)}
        return ToolResult(
            tool=self.spec.name,
            value={"token": token.symbol, "spender": spender, "amount": human},
            sign_request=SignRequest(kind="transaction", chain_id=ctx.chain_id,
                                     summary=f"Allow {label} ({spender}) to spend up to {human} {token.symbol}",
                                     tx={"to": token.address, "value": "0x0", "data": data}, display=display),
            reset_sign_request=reset_sr,
        )


TOOLS.register("approve")(ApproveTool())
