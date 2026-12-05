"""get_exchange_Rate(base, quote): how many `quote` one `base` buys, from the on-chain Uniswap V2 router.

On-chain only (no price API), so nothing but the token pair reaches the RPC. Output is untrusted (7.4).
"""
from __future__ import annotations
from decimal import Decimal
from typing import Any

from ..core import ArgSpec, ToolContext, ToolResult, ToolSpec
from ..core.abi import check_address
from ..core.tokens import chain_name
from .base import TOOLS, Tool, default_spenders_for_chain, quote_amounts_out, resolve_token


class GetExchangeRateTool(Tool):
    spec = ToolSpec(
        name="get_exchange_Rate", exec_class="read", output_trusted=False,
        description="Price of one unit of base in quote.",
        args=[
            ArgSpec(name="base", accepted=["currency", "output:doc_search:currency"]),
            ArgSpec(name="quote", accepted=["currency", "output:doc_search:currency"]),
        ],
    )

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.check_args(args)
        self.require(ctx.rpc, "rpc")
        base = resolve_token(self, args["base"], ctx)
        quote = resolve_token(self, args["quote"], ctx)
        weth = resolve_token(self, "WETH", ctx)
        a = weth.address if base.is_native else base.address
        b = weth.address if quote.is_native else quote.address
        if a == b:
            return ToolResult(tool=self.spec.name, value=Decimal(1), trusted=False, origins={"chain"},
                              meta={"path": [a]})
        path = [a, b] if weth.address in (a, b) else [a, weth.address, b]
        amount_in = 10 ** base.decimals
        raw_router = (
            ctx.config.get("exchange_router")
            or ctx.spenders.get("uniswap_v2_router")
            or default_spenders_for_chain(ctx.chain_id).get("uniswap_v2_router")
        )
        if not raw_router:
            raise self.error(
                "exchange_not_on_chain",
                f"no Uniswap V2 router configured for {chain_name(ctx.chain_id)} (chain {ctx.chain_id})",
                chain_id=ctx.chain_id,
            )
        router = check_address(raw_router, "exchange_router")
        out = quote_amounts_out(self, ctx, router, amount_in, path, base.symbol, quote.symbol)
        return ToolResult(tool=self.spec.name, value=ctx.tokens.from_base_units(out, quote), trusted=False,
                          origins={"chain"}, meta={"path": path, "router": router, "source": "uniswap_v2_router.getAmountsOut"})


TOOLS.register("get_exchange_Rate")(GetExchangeRateTool())
