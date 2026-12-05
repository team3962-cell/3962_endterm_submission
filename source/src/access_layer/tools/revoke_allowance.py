"""revoke_allowance(token, spender): build an UNSIGNED ERC-20 approve(spender, 0). Python never signs.

Purpose:
    Build an unsigned ERC-20 `approve(spender, 0)` SignRequest to revoke an existing allowance.

Inputs / Outputs:
    - args: {"token": str, "spender": table name or 0x address}
    - returns: ToolResult(sign_request=SignRequest(kind="transaction", ...))

Failure codes:
    - ModuleError("tool.revoke_allowance", "bad_arguments" | "bad_symbol" | "unknown_token"
      | "native_not_approvable" | "bad_address" | "bad_spender" | "unknown_spender", ...)
"""
from __future__ import annotations
from typing import Any

from ..core import ArgSpec, SignRequest, ToolContext, ToolResult, ToolSpec
from ..core.abi import SELECTORS, enc_address, enc_uint
from .base import TOOLS, Tool, require_contract_code, resolve_spender, resolve_token


class RevokeAllowanceTool(Tool):
    spec = ToolSpec(
        name="revoke_allowance",
        description="Build an unsigned ERC-20 approve(spender, 0) to revoke an allowance.",
        exec_class="sign",
        args=[
            ArgSpec(name="token", accepted=["currency", "output:doc_search:currency"], description="ERC-20 token symbol"),
            ArgSpec(
                name="spender",
                accepted=["string", "crypto_address", "output:check_registry", "output:websearch:address", "output:doc_search:address"],
                description="spender address or protocol name",
            ),
        ],
    )

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.check_args(args)
        token = resolve_token(self, args["token"], ctx)
        if token.is_native or token.address is None:
            raise self.error("native_not_approvable", "ETH is native and cannot have an allowance")
        spender, label = resolve_spender(self, args["spender"], ctx, allow_raw=True)
        require_contract_code(self, ctx, token.address, token.symbol)
        data = SELECTORS["approve(address,uint256)"] + enc_address(spender) + enc_uint(0)
        display = {
            "action": "revoke_allowance",
            "token": token.symbol,
            "token_address": token.address,
            "spender": spender,
            "spender_label": label,
            "amount": "0",
            "amount_base_units": "0",
        }
        return ToolResult(
            tool=self.spec.name,
            value={"token": token.symbol, "spender": spender, "amount": "0"},
            sign_request=SignRequest(
                kind="transaction",
                chain_id=ctx.chain_id,
                summary=f"Revoke {label} ({spender}) allowance for {token.symbol}",
                tx={"to": token.address, "value": "0x0", "data": data},
                display=display,
            ),
        )


TOOLS.register("revoke_allowance")(RevokeAllowanceTool())
