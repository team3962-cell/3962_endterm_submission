"""swap_and_send(from, to, amount, to_address, slippage?): Uniswap V2 swap to another address. Unsigned."""
from __future__ import annotations
from typing import Any

from ..core import ArgSpec, ToolContext, ToolResult, ToolSpec
from .base import TOOLS, Tool
from .swap import build_swap


class SwapAndSendTool(Tool):
    spec = ToolSpec(
        name="swap_and_send",
        description="Build an unsigned Uniswap V2 swap whose output is delivered to a recipient address.",
        exec_class="sign",
        args=[
            ArgSpec(name="from", accepted=["currency", "output:doc_search:currency"], description="token sold"),
            ArgSpec(name="to", accepted=["currency", "output:doc_search:currency"], description="token bought"),
            ArgSpec(name="amount",
                    accepted=["amount", "output:math", "output:get_bal", "output:websearch:amount", "output:doc_search:amount"],
                    description="human-unit amount sold"),
            ArgSpec(name="to_address",
                    accepted=["crypto_address", "output:check_registry", "output:ens_resolve",
                              "output:websearch:address", "output:doc_search:address"],
                    description="recipient of the bought token"),
            ArgSpec(name="slippage", accepted=["number"], optional=True,
                    description="max slippage in percent (e.g. 0.5 = 0.5%)"),
        ],
    )

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.check_args(args)
        self.require(ctx.account, "account")
        return build_swap(self, args, ctx, args["to_address"])


TOOLS.register("swap_and_send")(SwapAndSendTool())
