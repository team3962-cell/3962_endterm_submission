"""get_permit2_expiry_time(token, owner, spender, display): time left on a Permit2 allowance.

Purpose:
    Query Permit2 `allowance(owner, token, spender)` on-chain at the latest block and return
    `left = expiration - now` in whole signed seconds (`now` is `ctx.config["now_ts"]` or the wall
    clock). Zero or negative means expired; an allowance never set (expiration 0) gives a large
    negative number, not clamped. `display` is the literal `'no'` or `'yes'`:
    - `'no'`: value is the integer `left`, for `math` and conditions
      (output kind `output:get_permit2_expiry_time`).
    - `'yes'`: value is the marker string `<:days_until:LEFT>` (see `core/markers.py`) that the page
      turns into readable text; only for an `ask_user` question or a final output
      (output kind `output:get_permit2_expiry_time:display`).
    `meta` holds `expiration`, `expired`, `seconds_left` (signed, equal to `left`) and `nonce`.
    Read-only and untrusted (origins={"chain"}).

Inputs / Outputs:
    - args: {"token": str, "owner": 'me' or 0x address, "spender": table name or 0x address,
      "display": 'no' | 'yes'}
    - returns: ToolResult(value=int | str, trusted=False, origins={"chain"}, meta={...})

Failure codes:
    - ModuleError("tool.get_permit2_expiry_time", "bad_arguments" | "missing_context" | "bad_symbol"
      | "unknown_token" | "native_not_approvable" | "bad_address" | "bad_spender"
      | "unknown_spender" | "allowance_failed" | "bad_display" | "expiry_out_of_range", ...)
      `bad_display`: display is not exactly 'no' or 'yes'. `expiry_out_of_range`: display 'yes' and
      `left` has more than 15 digits (the marker format cannot hold it).
"""
from __future__ import annotations
import time
from typing import Any

from ..core import ArgSpec, ModuleError, ToolContext, ToolResult, ToolSpec, build_marker
from .base import (
    TOOLS,
    Tool,
    read_permit2_allowance,
    resolve_account_or_address,
    resolve_spender,
    resolve_token,
)


class GetPermit2ExpiryTimeTool(Tool):
    spec = ToolSpec(
        name="get_permit2_expiry_time",
        description="Read the time left on a Permit2 allowance (signed seconds, or a display marker).",
        exec_class="read",
        output_trusted=False,
        args=[
            ArgSpec(name="token", accepted=["currency", "output:doc_search:currency"], description="ERC-20 token symbol"),
            ArgSpec(
                name="owner",
                accepted=["string", "crypto_address", "output:check_registry", "output:websearch:address", "output:doc_search:address"],
                description="owner address or 'me'",
            ),
            ArgSpec(
                name="spender",
                accepted=["string", "crypto_address", "output:check_registry", "output:websearch:address", "output:doc_search:address"],
                description="spender address or protocol name",
            ),
            ArgSpec(
                name="display",
                accepted=["string"],
                description="'no' for math and conditions (seconds), 'yes' only to show the user",
            ),
        ],
    )

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.check_args(args)
        display = args["display"]
        if display not in ("no", "yes"):
            raise self.error("bad_display", "display must be exactly 'no' or 'yes'")
        token = resolve_token(self, args["token"], ctx)
        if token.is_native or token.address is None:
            raise self.error("native_not_approvable", "ETH is native and has no Permit2 allowance")
        owner = resolve_account_or_address(self, args["owner"], ctx, "owner")
        spender, label = resolve_spender(self, args["spender"], ctx, allow_raw=True)
        _raw_amount, expiration, nonce = read_permit2_allowance(
            self, ctx, token.address, owner, spender, error_code="allowance_failed"
        )
        raw_now = ctx.config.get("now_ts")
        now_ts = int(raw_now) if raw_now is not None else int(time.time())
        left = int(expiration) - now_ts
        value: int | str = left
        if display == "yes":
            try:
                value = build_marker("days_until", left)
            except ModuleError:
                raise self.error("expiry_out_of_range", "time left does not fit the display marker") from None
        return ToolResult(
            tool=self.spec.name,
            value=value,
            trusted=False,
            origins={"chain"},
            meta={
                "expiration": expiration,
                "expired": left <= 0,
                "seconds_left": left,
                "nonce": nonce,
                "owner": owner,
                "spender": spender,
                "spender_label": label,
            },
        )


TOOLS.register("get_permit2_expiry_time")(GetPermit2ExpiryTimeTool())
