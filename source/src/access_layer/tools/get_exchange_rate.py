"""get_exchange_Rate(base, quote, amount?, exchange?): how much `quote` a given amount (default 1) of `base` buys.

On-chain only (no price API), so nothing but the token pair reaches the RPC. Output is untrusted (7.4).
"""
from __future__ import annotations
from decimal import Decimal
from typing import Any

from ..core import ArgSpec, ToolContext, ToolResult, ToolSpec
from .base import (
    TOOLS,
    Tool,
    base_amount,
    exchange_label,
    format_amount,
    quote_amounts_out,
    resolve_token,
    router_address,
)


class GetExchangeRateTool(Tool):
    spec = ToolSpec(
        name="get_exchange_Rate",
        exec_class="read",
        output_trusted=False,
        description=(
            "Quote how much quote token you receive for one unit (or a given amount) of base "
            "on the active or named exchange."
        ),
        args=[
            ArgSpec(name="base", accepted=["currency", "output:doc_search:currency"], description="token sold"),
            ArgSpec(name="quote", accepted=["currency", "output:doc_search:currency"], description="token bought"),
            ArgSpec(
                name="amount",
                accepted=["amount", "number", "output:math", "output:get_bal", "output:websearch:amount", "output:doc_search:amount"],
                optional=True,
                description="human-unit amount of base to quote (default 1)",
            ),
            ArgSpec(
                name="exchange",
                accepted=["string"],
                optional=True,
                description="optional exchange name ('uniswap' or 'sushiswap'); defaults to the page's choice",
            ),
        ],
    )

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.check_args(args)
        self.require(ctx.rpc, "rpc")
        base = resolve_token(self, args["base"], ctx)
        quote = resolve_token(self, args["quote"], ctx)
        ex_arg = args.get("exchange")
        router = router_address(self, ctx, exchange=ex_arg)
        ex_label = exchange_label(ctx, router, exchange=ex_arg)
        has_amount = "amount" in args and args["amount"] is not None
        if has_amount:
            amount_in = base_amount(self, args["amount"], base, ctx)
            h_amount_in = format_amount(ctx.tokens.from_base_units(amount_in, base))
        else:
            amount_in = 10 ** base.decimals
            h_amount_in = "1"
        weth = resolve_token(self, "WETH", ctx)
        a = weth.address if base.is_native else base.address
        b = weth.address if quote.is_native else quote.address
        if a == b:
            val = ctx.tokens.from_base_units(amount_in, base) if has_amount else Decimal(1)
            return ToolResult(
                tool=self.spec.name,
                value=val,
                trusted=False,
                origins={"chain"},
                meta={
                    "path": [a],
                    "router": router,
                    "exchange_label": ex_label,
                    "amount_in": h_amount_in,
                    "base": base.symbol,
                    "quote": quote.symbol,
                    "has_amount": has_amount,
                },
            )
        path = [a, b] if weth.address in (a, b) else [a, weth.address, b]
        out = quote_amounts_out(self, ctx, router, amount_in, path, base.symbol, quote.symbol)
        return ToolResult(
            tool=self.spec.name,
            value=ctx.tokens.from_base_units(out, quote),
            trusted=False,
            origins={"chain"},
            meta={
                "path": path,
                "router": router,
                "exchange_label": ex_label,
                "amount_in": h_amount_in,
                "base": base.symbol,
                "quote": quote.symbol,
                "has_amount": has_amount,
                "source": "uniswap_v2_router.getAmountsOut",
            },
        )


TOOLS.register("get_exchange_Rate")(GetExchangeRateTool())
