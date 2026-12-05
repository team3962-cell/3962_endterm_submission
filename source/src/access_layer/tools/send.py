"""send(to, amount, token): builds an UNSIGNED native or ERC-20 transfer. Python never signs."""
from __future__ import annotations
from typing import Any

from ..core import ArgSpec, SignRequest, ToolContext, ToolResult, ToolSpec
from ..core.abi import SELECTORS, enc_address, enc_uint
from .base import TOOLS, Tool, address, base_amount, format_amount, hex_wei, resolve_account_or_address, resolve_token


class SendTool(Tool):
    spec = ToolSpec(
        name="send",
        description="Build an unsigned transfer of ETH or an ERC-20 token to an address.",
        exec_class="sign",
        args=[
            ArgSpec(name="to",
                    accepted=["string", "crypto_address", "output:check_registry",
                              "output:websearch:address", "output:doc_search:address"],
                    description="recipient address or 'me'"),
            ArgSpec(name="amount",
                    accepted=["amount", "number", "output:math", "output:get_bal", "output:websearch:amount", "output:doc_search:amount"],
                    description="human-unit amount"),
            ArgSpec(name="token", accepted=["currency", "output:doc_search:currency"],
                    description="token symbol from the local list"),
        ],
    )

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.check_args(args)
        to = resolve_account_or_address(self, args["to"], ctx, "recipient")
        token = resolve_token(self, args["token"], ctx)
        raw = base_amount(self, args["amount"], token, ctx)
        human = format_amount(ctx.tokens.from_base_units(raw, token))
        if token.is_native:
            tx = {"to": to, "value": hex_wei(raw), "data": "0x"}
        else:
            data = SELECTORS["transfer(address,uint256)"] + enc_address(to) + enc_uint(raw)
            tx = {"to": token.address, "value": "0x0", "data": data}
        display = {"action": "send", "recipient": to, "amount": human, "token": token.symbol,
                   "amount_base_units": str(raw), "token_address": token.address}
        return ToolResult(
            tool=self.spec.name,
            value={"to": to, "amount": human, "token": token.symbol},
            sign_request=SignRequest(kind="transaction", chain_id=ctx.chain_id,
                                     summary=f"Send {human} {token.symbol} to {to}", tx=tx, display=display),
        )


TOOLS.register("send")(SendTool())
