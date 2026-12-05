"""allowance(token, owner, spender): read ERC-20 allowance(owner, spender) in human units.

Purpose:
    Query on-chain ERC-20 allowance(owner, spender) at the latest block and flag unlimited
    approvals (>= 2**255). Read-only and untrusted (origins={"chain"}).

Inputs / Outputs:
    - args: {"token": str, "owner": str ('me' or 0x), "spender": str ('me', table name, or 0x)}
    - returns: ToolResult(value=Decimal, trusted=False, origins={"chain"}, meta={...})

Failure codes:
    - ModuleError("tool.allowance", "bad_arguments" | "missing_context" | "bad_symbol"
      | "unknown_token" | "native_not_approvable" | "bad_address" | "bad_spender"
      | "unknown_spender" | "allowance_failed", ...)
"""
from __future__ import annotations
from typing import Any

from ..core import ArgSpec, ToolContext, ToolResult, ToolSpec
from .base import (
    TOOLS,
    Tool,
    read_erc20_allowance,
    resolve_account_or_address,
    resolve_spender,
    resolve_token,
)


class AllowanceTool(Tool):
    spec = ToolSpec(
        name="allowance",
        description="Read on-chain ERC-20 allowance(owner, spender) in human units.",
        exec_class="read",
        output_trusted=False,
        args=[
            ArgSpec(name="token", accepted=["currency", "output:doc_search:currency"], description="ERC-20 token symbol"),
            ArgSpec(
                name="owner",
                accepted=["string", "crypto_address", "output:check_registry", "output:websearch:address", "output:doc_search:address"],
                description="owner address or 'me'",
            ),
            ArgSpec(
                name="spender",
                accepted=["string", "crypto_address", "output:check_registry", "output:websearch:address", "output:doc_search:address"],
                description="spender address, table name, or 'me'",
            ),
        ],
    )

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.check_args(args)
        token = resolve_token(self, args["token"], ctx)
        if token.is_native or token.address is None:
            raise self.error("native_not_approvable", "ETH is native and has no allowance")
        owner = resolve_account_or_address(self, args["owner"], ctx, "owner")
        spender, label = resolve_spender(self, args["spender"], ctx, allow_raw=True, allow_me=True)
        raw = read_erc20_allowance(self, ctx, token.address, owner, spender)
        value = ctx.tokens.from_base_units(raw, token)
        return ToolResult(
            tool=self.spec.name,
            value=value,
            trusted=False,
            origins={"chain"},
            meta={
                "owner": owner,
                "spender": spender,
                "spender_label": label,
                "token": token.symbol,
                "unlimited": raw >= 2**255,
            },
        )


TOOLS.register("allowance")(AllowanceTool())
