"""sign_permit2_permit(token, spender, amount): build an UNSIGNED Permit2 PermitSingle typed-data request.

Purpose:
    Read the current Permit2 nonce for (owner, token, spender) and build an unsigned EIP-712
    PermitSingle SignRequest for an exact amount below 2**160 - 1. Python never signs.

    Spender accepts a spender table name (`string`) or a trusted `crypto_address` (`user`,
    `paste`, or `address_book` origin, including pre-resolved ENS names, enforced by
    `dag.static_checks` and `policy._verify`).

Inputs / Outputs:
    - args: {"token": str, "spender": table name or 0x address, "amount": human amount}
    - returns: ToolResult(sign_request=SignRequest(kind="typed_data", ...))

Failure codes:
    - ModuleError("tool.sign_permit2_permit", "bad_arguments" | "missing_context" | "bad_symbol"
      | "unknown_token" | "native_not_approvable" | "bad_address" | "bad_spender"
      | "unknown_spender" | "bad_amount" | "unlimited_rejected" | "too_many_decimals"
      | "nonce_failed", ...)
"""
from __future__ import annotations
from typing import Any

from ..core import ArgSpec, SignRequest, ToolContext, ToolResult, ToolSpec
from .base import (
    PERMIT2,
    TOOLS,
    Tool,
    address,
    permit2_deadline,
    exact_approval_amount,
    format_amount,
    read_permit2_allowance,
    resolve_spender,
    resolve_token,
)

PERMIT2_DOMAIN_TYPE = [
    {"name": "name", "type": "string"},
    {"name": "chainId", "type": "uint256"},
    {"name": "verifyingContract", "type": "address"},
]
PERMIT_DETAILS_TYPE = [
    {"name": "token", "type": "address"},
    {"name": "amount", "type": "uint160"},
    {"name": "expiration", "type": "uint48"},
    {"name": "nonce", "type": "uint48"},
]
PERMIT_SINGLE_TYPE = [
    {"name": "details", "type": "PermitDetails"},
    {"name": "spender", "type": "address"},
    {"name": "sigDeadline", "type": "uint256"},
]


class SignPermit2PermitTool(Tool):
    spec = ToolSpec(
        name="sign_permit2_permit",
        description="Build an unsigned Permit2 AllowanceTransfer PermitSingle typed-data request.",
        exec_class="sign",
        args=[
            ArgSpec(name="token", accepted=["currency", "output:doc_search:currency"], description="ERC-20 token symbol"),
            ArgSpec(
                name="spender",
                accepted=["string", "crypto_address", "output:websearch:address", "output:doc_search:address", "output:check_registry"],
                description="protocol name from the spender table or 0x address",
            ),
            ArgSpec(
                name="amount",
                accepted=["amount", "number", "output:math", "output:websearch:amount", "output:doc_search:amount", "output:get_bal"],
                description="exact human-unit amount below 2**160 - 1",
            ),
        ],
    )

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.check_args(args)
        token = resolve_token(self, args["token"], ctx)
        if token.is_native or token.address is None:
            raise self.error("native_not_approvable", "ETH is native and cannot be permitted via Permit2")
        owner = address(self, self.require(ctx.account, "account"), "owner")
        spender, label = resolve_spender(self, args["spender"], ctx, allow_raw=True)
        raw = exact_approval_amount(self, token, args["amount"], ctx)
        if raw >= 2**160 - 1:
            raise self.error("unlimited_rejected", "Permit2 amount must be below 2**160 - 1")
        _amt, _exp, nonce = read_permit2_allowance(
            self, ctx, token.address, owner, spender, error_code="nonce_failed"
        )
        dl = permit2_deadline(ctx)
        human = format_amount(ctx.tokens.from_base_units(raw, token))
        typed = {
            "domain": {
                "name": "Permit2",
                "chainId": ctx.chain_id,
                "verifyingContract": PERMIT2,
            },
            "types": {
                "EIP712Domain": PERMIT2_DOMAIN_TYPE,
                "PermitDetails": PERMIT_DETAILS_TYPE,
                "PermitSingle": PERMIT_SINGLE_TYPE,
            },
            "primaryType": "PermitSingle",
            "message": {
                "details": {
                    "token": token.address,
                    "amount": str(raw),
                    "expiration": str(dl),
                    "nonce": str(nonce),
                },
                "spender": spender,
                "sigDeadline": str(dl),
            },
        }
        display = {
            "action": "sign_permit2_permit",
            "token": token.symbol,
            "token_address": token.address,
            "owner": owner,
            "spender": spender,
            "spender_label": label,
            "amount": human,
            "expiration": dl,
            "nonce": nonce,
        }
        return ToolResult(
            tool=self.spec.name,
            value={"token": token.symbol, "spender": spender, "amount": human, "expiration": dl},
            sign_request=SignRequest(
                kind="typed_data",
                chain_id=ctx.chain_id,
                summary=f"Sign a Permit2 permit letting {label} ({spender}) spend up to {human} {token.symbol}",
                typed_data=typed,
                display=display,
            ),
        )


TOOLS.register("sign_permit2_permit")(SignPermit2PermitTool())
