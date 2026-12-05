"""transferfrom(token, from, to, amount): build an UNSIGNED ERC-20 transferFrom call. Python never signs.

Purpose:
    Check that `from` is not the connected account and has granted at least `amount` allowance
    to `ctx.account`, then build an unsigned `transferFrom(from, to, amount)` SignRequest.

Inputs / Outputs:
    - args: {"token": str, "from": 0x address, "to": 'me' or 0x address, "amount": human amount}
    - returns: ToolResult(sign_request=SignRequest(kind="transaction", ...))

Failure codes:
    - ModuleError("tool.transferfrom", "bad_arguments" | "missing_context" | "bad_symbol"
      | "unknown_token" | "native_not_approvable" | "bad_address" | "bad_amount"
      | "unlimited_rejected" | "too_many_decimals" | "allowance_failed"
      | "insufficient_allowance", ...)
"""
from __future__ import annotations
from typing import Any

from ..core import ArgSpec, SignRequest, ToolContext, ToolResult, ToolSpec
from ..core.abi import SELECTORS, enc_address, enc_uint
from .base import (
    TOOLS,
    Tool,
    address,
    base_amount,
    format_amount,
    read_erc20_allowance,
    resolve_account_or_address,
    resolve_token,
)


class TransferFromTool(Tool):
    spec = ToolSpec(
        name="transferfrom",
        description="Build an unsigned ERC-20 transferFrom(from, to, amount) using an existing allowance.",
        exec_class="sign",
        args=[
            ArgSpec(name="token", accepted=["currency", "output:doc_search:currency"], description="ERC-20 token symbol"),
            ArgSpec(
                name="from",
                accepted=["crypto_address", "output:check_registry", "output:websearch:address", "output:doc_search:address"],
                description="source address to pull tokens from",
            ),
            ArgSpec(
                name="to",
                accepted=["string", "crypto_address", "output:check_registry", "output:websearch:address", "output:doc_search:address"],
                description="destination address or 'me'",
            ),
            ArgSpec(
                name="amount",
                accepted=["amount", "number", "output:math", "output:allowance", "output:get_bal", "output:websearch:amount", "output:doc_search:amount"],
                description="human-unit amount to pull",
            ),
        ],
    )

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.check_args(args)
        token = resolve_token(self, args["token"], ctx)
        if token.is_native or token.address is None:
            raise self.error("native_not_approvable", "ETH is native and cannot be transferred with transferFrom")
        from_addr = address(self, args["from"], "from")
        account = address(self, self.require(ctx.account, "account"), "account")
        if from_addr.lower() == account.lower():
            raise self.error("bad_arguments", "from address cannot be the connected account; use send instead")
        to_addr = resolve_account_or_address(self, args["to"], ctx, "to")
        if from_addr.lower() == to_addr.lower():
            raise self.error("bad_arguments", "from address cannot equal to address")
        raw = base_amount(self, args["amount"], token, ctx)
        if raw >= 2**255:
            raise self.error("unlimited_rejected", "transferfrom amount must be below 2**255")
        have = read_erc20_allowance(self, ctx, token.address, from_addr, account)
        human = format_amount(ctx.tokens.from_base_units(raw, token))
        if have < raw:
            have_human = format_amount(ctx.tokens.from_base_units(have, token))
            raise self.error(
                "insufficient_allowance",
                "insufficient ERC-20 allowance for transfer",
                allowance=have_human,
                required=human,
            )
        data = (
            SELECTORS["transferFrom(address,address,uint256)"]
            + enc_address(from_addr)
            + enc_address(to_addr)
            + enc_uint(raw)
        )
        display = {
            "action": "transferfrom",
            "token": token.symbol,
            "token_address": token.address,
            "from": from_addr,
            "to": to_addr,
            "amount": human,
            "amount_base_units": str(raw),
        }
        return ToolResult(
            tool=self.spec.name,
            value={"token": token.symbol, "from": from_addr, "to": to_addr, "amount": human},
            sign_request=SignRequest(
                kind="transaction",
                chain_id=ctx.chain_id,
                summary=f"Pull {human} {token.symbol} from {from_addr} to {to_addr}",
                tx={"to": token.address, "value": "0x0", "data": data},
                display=display,
            ),
        )


TOOLS.register("transferfrom")(TransferFromTool())
