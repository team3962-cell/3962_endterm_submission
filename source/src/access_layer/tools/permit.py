"""permit(token, spender, amount): builds an EIP-2612 typed-data request (unsigned). Python never signs.

Spender accepts a spender table name (`string`) or a trusted `crypto_address` (`user`,
`paste`, or `address_book` origin, including pre-resolved ENS names, enforced by
`dag.static_checks` and `policy._verify`).
"""
from __future__ import annotations
from typing import Any

from ..core import ArgSpec, ModuleError, SignRequest, ToolContext, ToolResult, ToolSpec
from ..core.abi import SELECTORS, dec_uint, enc_address
from .base import (
    TOOLS,
    Tool,
    address,
    permit_deadline,
    exact_approval_amount,
    format_amount,
    resolve_spender,
    resolve_token,
)

EIP712_DOMAIN = [
    {"name": "name", "type": "string"},
    {"name": "version", "type": "string"},
    {"name": "chainId", "type": "uint256"},
    {"name": "verifyingContract", "type": "address"},
]
PERMIT_TYPE = [
    {"name": "owner", "type": "address"},
    {"name": "spender", "type": "address"},
    {"name": "value", "type": "uint256"},
    {"name": "nonce", "type": "uint256"},
    {"name": "deadline", "type": "uint256"},
]


class PermitTool(Tool):
    spec = ToolSpec(
        name="permit",
        description="Build an unsigned EIP-2612 permit (typed data) for an exact amount.",
        exec_class="sign",
        args=[
            ArgSpec(name="token", accepted=["currency", "output:doc_search:currency"], description="EIP-2612 token symbol"),
            ArgSpec(name="spender", accepted=["string", "crypto_address", "output:websearch:address", "output:doc_search:address", "output:check_registry"],
                    description="protocol name from the spender table or 0x address"),
            ArgSpec(name="amount",
                    accepted=["amount", "number", "output:math", "output:websearch:amount", "output:doc_search:amount", "output:get_bal"],
                    description="exact human-unit amount"),
        ],
    )

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.check_args(args)
        token = resolve_token(self, args["token"], ctx)
        if token.is_native or not token.supports_permit:
            raise self.error("permit_unsupported", f"{token.symbol} does not support EIP-2612 permit")
        owner = address(self, self.require(ctx.account, "account"), "owner")
        spender, label = resolve_spender(self, args["spender"], ctx, allow_raw=True)
        raw = exact_approval_amount(self, token, args["amount"], ctx)
        rpc = self.require(ctx.rpc, "rpc")
        try:
            nonce = dec_uint(rpc.call("eth_call", [{"to": token.address,
                                                    "data": SELECTORS["nonces(address)"] + enc_address(owner)},
                                                   "latest"]))
        except ModuleError as e:
            if e.code == "rpc_behind_wallet":
                raise
            raise self.error("nonce_failed", e.message, **e.details)
        dl = permit_deadline(ctx)
        human = format_amount(ctx.tokens.from_base_units(raw, token))
        typed = {
            "domain": {"name": token.permit_name, "version": token.permit_version, "chainId": ctx.chain_id,
                       "verifyingContract": token.address},
            "types": {"EIP712Domain": EIP712_DOMAIN, "Permit": PERMIT_TYPE},
            "primaryType": "Permit",
            "message": {"owner": owner, "spender": spender, "value": str(raw), "nonce": str(nonce),
                        "deadline": str(dl)},
        }
        display = {"action": "permit", "token": token.symbol, "token_address": token.address, "owner": owner,
                   "spender": spender, "spender_label": label, "amount": human, "deadline": dl}
        return ToolResult(
            tool=self.spec.name,
            value={"token": token.symbol, "spender": spender, "amount": human, "deadline": dl},
            sign_request=SignRequest(kind="typed_data", chain_id=ctx.chain_id,
                                     summary=f"Sign a permit letting {label} ({spender}) spend up to "
                                             f"{human} {token.symbol}",
                                     typed_data=typed, display=display),
        )


TOOLS.register("permit")(PermitTool())
