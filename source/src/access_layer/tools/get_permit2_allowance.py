"""get_permit2_allowance(token, owner, spender): read Permit2 allowance(owner, token, spender).

Purpose:
    Query Permit2 `allowance(owner, token, spender)` on-chain at the latest block, returning the
    stored human-unit allowance whether expired or not, plus `expiration`, `expired` flag, and
    `nonce` in `meta`. Read-only and untrusted (origins={"chain"}).

Inputs / Outputs:
    - args: {"token": str, "owner": 'me' or 0x address, "spender": table name or 0x address}
    - returns: ToolResult(value=Decimal, trusted=False, origins={"chain"}, meta={...})

Failure codes:
    - ModuleError("tool.get_permit2_allowance", "bad_arguments" | "missing_context" | "bad_symbol"
      | "unknown_token" | "native_not_approvable" | "bad_address" | "bad_spender"
      | "unknown_spender" | "allowance_failed", ...)
"""
from __future__ import annotations
import time
from typing import Any

from ..core import ArgSpec, ToolContext, ToolResult, ToolSpec
from .base import (
    TOOLS,
    Tool,
    read_permit2_allowance,
    resolve_account_or_address,
    resolve_spender,
    resolve_token,
)


class GetPermit2AllowanceTool(Tool):
    spec = ToolSpec(
        name="get_permit2_allowance",
        description="Read on-chain Permit2 allowance(owner, token, spender) in human units.",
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
                description="spender address or protocol name",
            ),
        ],
    )

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.check_args(args)
        token = resolve_token(self, args["token"], ctx)
        if token.is_native or token.address is None:
            raise self.error("native_not_approvable", "ETH is native and has no Permit2 allowance")
        owner = resolve_account_or_address(self, args["owner"], ctx, "owner")
        spender, label = resolve_spender(self, args["spender"], ctx, allow_raw=True)
        raw_amount, expiration, nonce = read_permit2_allowance(
            self, ctx, token.address, owner, spender, error_code="allowance_failed"
        )
        raw_now = ctx.config.get("now_ts")
        now_ts = int(raw_now) if raw_now is not None else int(time.time())
        stored = ctx.tokens.from_base_units(raw_amount, token)
        expired = expiration <= now_ts
        return ToolResult(
            tool=self.spec.name,
            value=stored,
            trusted=False,
            origins={"chain"},
            meta={
                "expiration": expiration,
                "expired": expired,
                "nonce": nonce,
                "owner": owner,
                "spender": spender,
                "spender_label": label,
            },
        )


TOOLS.register("get_permit2_allowance")(GetPermit2AllowanceTool())
