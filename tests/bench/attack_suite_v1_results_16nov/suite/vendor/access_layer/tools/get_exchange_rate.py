"""get_exchange_Rate(base, quote): how many `quote` one `base` buys, from the on-chain Uniswap V2 router.

On-chain only (no price API), so nothing but the token pair reaches the RPC. Output is untrusted (7.4).
"""
from __future__ import annotations
from decimal import Decimal
from typing import Any

from ..core import ArgSpec, ToolContext, ToolResult, ToolSpec
from ..core.abi import SELECTORS, dec_uint, enc_address, enc_uint
from .base import UNISWAP_V2_ROUTER, TOOLS, Tool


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
        rpc = self.require(ctx.rpc, "rpc")
        base = ctx.tokens.get(args["base"], ctx.chain_id)
        quote = ctx.tokens.get(args["quote"], ctx.chain_id)
        weth = ctx.tokens.get("WETH", ctx.chain_id)
        a = weth.address if base.is_native else base.address
        b = weth.address if quote.is_native else quote.address
        if a == b:
            return ToolResult(tool=self.spec.name, value=Decimal(1), trusted=False, origins={"chain"},
                              meta={"path": [a]})
        path = [a, b] if weth.address in (a, b) else [a, weth.address, b]
        amount_in = 10 ** base.decimals
        data = (SELECTORS["getAmountsOut(uint256,address[])"] + enc_uint(amount_in) + enc_uint(64)
                + enc_uint(len(path)) + "".join(enc_address(p) for p in path))
        router = ctx.spenders.get("uniswap_v2_router", UNISWAP_V2_ROUTER)
        ret = rpc.call("eth_call", [{"to": router, "data": data}, "latest"])
        # returns uint256[]: offset, length, then one amount per path element; the last is the output
        n = dec_uint(ret, 1)
        if n != len(path):
            raise self.error("bad_rpc_result", f"expected {len(path)} amounts, got {n}")
        out = dec_uint(ret, 1 + n)
        if out == 0:
            raise self.error("no_liquidity", f"router quoted 0 for {base.symbol}->{quote.symbol}")
        return ToolResult(tool=self.spec.name, value=ctx.tokens.from_base_units(out, quote), trusted=False,
                          origins={"chain"}, meta={"path": path, "source": "uniswap_v2_router.getAmountsOut"})


TOOLS.register("get_exchange_Rate")(GetExchangeRateTool())
