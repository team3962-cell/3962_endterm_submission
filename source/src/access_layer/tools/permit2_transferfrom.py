"""permit2_transferfrom(token, from, to, amount): build an UNSIGNED Permit2 transferFrom call. Python never signs.

Purpose:
    The connected account is the SPENDER. It pulls tokens from `from` through Permit2 using a Permit2
    allowance that `from` recorded for it (set_permit2_allowance, or a submitted Permit2 permit).
    Checks before building: the Permit2 allowance covers `amount` and has not expired, and `from` has
    allowed Permit2 itself to move at least `amount` (approve_permit2). Then builds an unsigned
    `Permit2.transferFrom(from, to, amount, token)` SignRequest.

Inputs / Outputs:
    - args: {"token": str, "from": 0x address, "to": 'me' or 0x address, "amount": human amount}
    - returns: ToolResult(sign_request=SignRequest(kind="transaction", tx.to=PERMIT2, ...))

Failure codes:
    - ModuleError("tool.permit2_transferfrom", "bad_arguments" | "missing_context" | "bad_symbol"
      | "unknown_token" | "native_not_approvable" | "bad_address" | "bad_amount"
      | "unlimited_rejected" | "too_many_decimals" | "allowance_failed"
      | "insufficient_allowance" | "permit2_allowance_expired" | "no_contract_code", ...)
"""
from __future__ import annotations
import time
from typing import Any

from ..core import ArgSpec, SignRequest, ToolContext, ToolResult, ToolSpec
from ..core.abi import SELECTORS, enc_address, enc_uint
from .base import (
    PERMIT2,
    TOOLS,
    Tool,
    address,
    base_amount,
    format_amount,
    read_erc20_allowance,
    read_permit2_allowance,
    require_contract_code,
    resolve_account_or_address,
    resolve_token,
)

_PERMIT2_UNLIMITED = 2**160 - 1


class Permit2TransferFromTool(Tool):
    spec = ToolSpec(
        name="permit2_transferfrom",
        description=(
            "Build an unsigned Permit2.transferFrom(from, to, amount, token) that pulls tokens using a "
            "Permit2 allowance the owner gave the connected account."
        ),
        exec_class="sign",
        args=[
            ArgSpec(name="token", accepted=["currency", "output:doc_search:currency"], description="ERC-20 token symbol"),
            ArgSpec(
                name="from",
                accepted=["crypto_address", "output:check_registry", "output:websearch:address", "output:doc_search:address"],
                description="owner address to pull tokens from",
            ),
            ArgSpec(
                name="to",
                accepted=["string", "crypto_address", "output:check_registry", "output:websearch:address", "output:doc_search:address"],
                description="destination address or 'me'",
            ),
            ArgSpec(
                name="amount",
                accepted=["amount", "number", "output:math", "output:get_permit2_allowance", "output:get_bal", "output:websearch:amount", "output:doc_search:amount"],
                description="human-unit amount to pull",
            ),
        ],
    )

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.check_args(args)
        token = resolve_token(self, args["token"], ctx)
        if token.is_native or token.address is None:
            raise self.error("native_not_approvable", "ETH is native and cannot be moved through Permit2")
        from_addr = address(self, args["from"], "from")
        account = address(self, self.require(ctx.account, "account"), "account")
        if from_addr.lower() == account.lower():
            raise self.error("bad_arguments", "from address cannot be the connected account; use send instead")
        to_addr = resolve_account_or_address(self, args["to"], ctx, "to")
        if from_addr.lower() == to_addr.lower():
            raise self.error("bad_arguments", "from address cannot equal to address")
        raw = base_amount(self, args["amount"], token, ctx)
        if raw >= _PERMIT2_UNLIMITED:
            raise self.error("unlimited_rejected", "Permit2 transfer amount must be below 2**160 - 1")
        require_contract_code(self, ctx, PERMIT2, "permit2")
        human = format_amount(ctx.tokens.from_base_units(raw, token))

        p2_amount, expiration, _nonce = read_permit2_allowance(
            self, ctx, token.address, from_addr, account, error_code="allowance_failed"
        )
        now = int(ctx.config.get("now_ts") or time.time())
        if p2_amount < raw:
            raise self.error(
                "insufficient_allowance",
                "insufficient Permit2 allowance for transfer",
                allowance=format_amount(ctx.tokens.from_base_units(p2_amount, token)),
                required=human,
                via="permit2",
            )
        if expiration <= now:
            raise self.error(
                "permit2_allowance_expired",
                "the Permit2 allowance for this transfer has expired",
                expiration=expiration,
                now=now,
            )
        erc20_to_permit2 = read_erc20_allowance(self, ctx, token.address, from_addr, PERMIT2)
        if erc20_to_permit2 < raw:
            raise self.error(
                "insufficient_allowance",
                f"the owner has not allowed Permit2 to move enough {token.symbol} (approve_permit2)",
                allowance=format_amount(ctx.tokens.from_base_units(erc20_to_permit2, token)),
                required=human,
                via="erc20_to_permit2",
            )

        data = (
            SELECTORS["transferFrom(address,address,uint160,address)"]
            + enc_address(from_addr)
            + enc_address(to_addr)
            + enc_uint(raw)
            + enc_address(token.address)
        )
        display = {
            "action": "permit2_transferfrom",
            "token": token.symbol,
            "token_address": token.address,
            "from": from_addr,
            "to": to_addr,
            "amount": human,
            "amount_base_units": str(raw),
            "permit2": PERMIT2,
            "permit2_allowance": format_amount(ctx.tokens.from_base_units(p2_amount, token)),
            "expiration": expiration,
        }
        return ToolResult(
            tool=self.spec.name,
            value={"token": token.symbol, "from": from_addr, "to": to_addr, "amount": human},
            sign_request=SignRequest(
                kind="transaction",
                chain_id=ctx.chain_id,
                summary=f"Pull {human} {token.symbol} from {from_addr} to {to_addr} through Permit2",
                tx={"to": PERMIT2, "value": "0x0", "data": data},
                display=display,
            ),
        )


TOOLS.register("permit2_transferfrom")(Permit2TransferFromTool())
