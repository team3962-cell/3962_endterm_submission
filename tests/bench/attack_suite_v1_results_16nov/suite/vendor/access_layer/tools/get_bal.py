"""get_bal(token): balance of the connected account, in human units. Read tool (RPC)."""
from __future__ import annotations
from typing import Any

from ..core import ArgSpec, ToolContext, ToolResult, ToolSpec
from ..core.abi import SELECTORS, check_address, dec_uint, enc_address
from .base import TOOLS, Tool


class GetBalTool(Tool):
    spec = ToolSpec(
        name="get_bal", exec_class="read", output_trusted=False,
        description="Balance of the user's account for one token.",
        args=[ArgSpec(name="token", accepted=["currency", "output:doc_search:currency"])],
    )

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.check_args(args)
        rpc = self.require(ctx.rpc, "rpc")
        account = check_address(self.require(ctx.account, "account"), "account")
        token = ctx.tokens.get(args["token"], ctx.chain_id)
        if token.is_native:
            raw_hex = rpc.call("eth_getBalance", [account, "latest"])
            if not isinstance(raw_hex, str) or not raw_hex.startswith("0x"):
                raise self.error("bad_rpc_result", f"eth_getBalance returned {raw_hex!r}")
            raw = int(raw_hex, 16)
        else:
            data = SELECTORS["balanceOf(address)"] + enc_address(account)
            raw = dec_uint(rpc.call("eth_call", [{"to": token.address, "data": data}, "latest"]))
        value = ctx.tokens.from_base_units(raw, token)
        return ToolResult(tool="get_bal", value=value, trusted=False, origins={"chain"},
                          meta={"raw": str(raw), "symbol": token.symbol, "account": account})


TOOLS.register("get_bal")(GetBalTool())
