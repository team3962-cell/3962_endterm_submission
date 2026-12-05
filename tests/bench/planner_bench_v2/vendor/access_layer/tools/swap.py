"""swap(from, to, amount, slippage?): builds an UNSIGNED Uniswap V2 Router02 swap. Python never signs."""
from __future__ import annotations
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

from ..core import ArgSpec, ModuleError, SignRequest, ToolContext, ToolResult, ToolSpec
from ..core.abi import SELECTORS, dec_uint, enc_address, enc_address_array, enc_uint
from .base import (
    SWAP_DEADLINE_SECONDS,
    UNISWAP_V2_ROUTER,
    TOOLS,
    Tool,
    address,
    base_amount,
    deadline,
    format_amount,
    hex_wei,
    resolve_token,
)


def router_address(tool: Tool, ctx: ToolContext) -> str:
    return address(tool, ctx.spenders.get("uniswap_v2_router", UNISWAP_V2_ROUTER), "uniswap_v2_router")


def _fmt_pct(bps: int) -> str:
    return format_amount(Decimal(bps) / Decimal(100))


def _resolve_slippage(tool: Tool, args: dict[str, Any], ctx: ToolContext) -> tuple[int, Optional[int], bool, str]:
    """Return (used_bps, requested_bps, clamped, source) from prompt slippage or policy settings."""
    if "slippage" not in args:
        return ctx.policy.slippage_default_bps, None, False, "settings"
    raw = args["slippage"]
    if isinstance(raw, bool) or raw is None or not isinstance(raw, (int, float, str, Decimal)):
        raise tool.error("bad_slippage", f"slippage must be a positive number (percent), got {raw!r}")
    try:
        pct = raw if isinstance(raw, Decimal) else Decimal(str(raw).strip())
    except (InvalidOperation, ValueError):
        raise tool.error("bad_slippage", f"slippage is not a valid number: {raw!r}")
    if not pct.is_finite() or pct <= 0:
        raise tool.error("bad_slippage", f"slippage must be > 0, got {raw!r}")
    bps_dec = pct * Decimal(100)
    if bps_dec != bps_dec.to_integral_value():
        raise tool.error("bad_slippage", f"slippage has more than two decimal places of percent: {raw!r}")
    requested_bps = int(bps_dec)
    max_bps = ctx.policy.slippage_max_bps
    if requested_bps > max_bps:
        return max_bps, requested_bps, True, "prompt"
    return requested_bps, requested_bps, False, "prompt"


def _path(tool: Tool, src, dst, ctx: ToolContext) -> list[str]:
    weth = resolve_token(tool, "WETH", ctx)
    a = weth.address if src.is_native else src.address
    b = weth.address if dst.is_native else dst.address
    if a.lower() == b.lower():
        raise tool.error("unsupported_pair", f"cannot swap {src.symbol} to {dst.symbol}")
    if src.is_native or dst.is_native or weth.address.lower() in (a.lower(), b.lower()):
        return [a, b]
    return [a, weth.address, b]


def _quote(tool: Tool, ctx: ToolContext, router: str, amount_in: int, path: list[str]) -> int:
    rpc = tool.require(ctx.rpc, "rpc")
    data = SELECTORS["getAmountsOut(uint256,address[])"] + enc_uint(amount_in) + enc_uint(0x40) \
        + enc_address_array(path)
    try:
        res = rpc.call("eth_call", [{"to": router, "data": data}, "latest"])
        n = dec_uint(res, 1)
        if n != len(path):
            raise tool.error("bad_quote", f"router returned {n} amounts for a {len(path)}-hop path")
        out = dec_uint(res, 2 + n - 1)
    except ModuleError as e:
        if e.module == tool.module:
            raise
        raise tool.error("quote_failed", e.message, **e.details)
    if out <= 0:
        raise tool.error("bad_quote", "router quoted zero output")
    return out


def build_swap(tool: Tool, args: dict[str, Any], ctx: ToolContext, recipient: str) -> ToolResult:
    """Public builder shared by swap and swap_and_send. Returns the unsigned router call."""
    recipient = address(tool, recipient, "recipient")
    src = resolve_token(tool, args["from"], ctx)
    dst = resolve_token(tool, args["to"], ctx)
    amount_in = base_amount(tool, args["amount"], src, ctx)
    router = router_address(tool, ctx)
    path = _path(tool, src, dst, ctx)
    if ctx.rpc is None:
        raise tool.error("missing_context", "rpc is required to quote amountOutMin (never 0 silently)")
    quoted = _quote(tool, ctx, router, amount_in, path)
    bps, requested_bps, clamped, slippage_source = _resolve_slippage(tool, args, ctx)
    min_out = quoted * (10000 - bps) // 10000
    if min_out <= 0:
        raise tool.error("bad_quote", "amountOutMin would be zero")
    dl = deadline(ctx, SWAP_DEADLINE_SECONDS)
    arr = enc_address_array(path)
    if src.is_native:
        data = (SELECTORS["swapExactETHForTokens(uint256,address[],address,uint256)"] + enc_uint(min_out)
                + enc_uint(0x80) + enc_address(recipient) + enc_uint(dl) + arr)
        value = hex_wei(amount_in)
    else:
        sig = ("swapExactTokensForETH(uint256,uint256,address[],address,uint256)" if dst.is_native
               else "swapExactTokensForTokens(uint256,uint256,address[],address,uint256)")
        data = (SELECTORS[sig] + enc_uint(amount_in) + enc_uint(min_out) + enc_uint(0xa0)
                + enc_address(recipient) + enc_uint(dl) + arr)
        value = "0x0"
    h_in = format_amount(ctx.tokens.from_base_units(amount_in, src))
    h_out = format_amount(ctx.tokens.from_base_units(min_out, dst))
    h_quote = format_amount(ctx.tokens.from_base_units(quoted, dst))
    meta: dict[str, Any] = {
        "router": router,
        "path": path,
        "quoted_out": str(quoted),
        "slippage_bps": bps,
        "slippage_used_bps": bps,
        "slippage_source": slippage_source,
        "slippage_clamped": clamped,
        "deadline": dl,
    }
    if requested_bps is not None:
        meta["slippage_requested_bps"] = requested_bps
    if not src.is_native:
        meta["needs_allowance"] = {"token": src.symbol, "token_address": src.address, "spender": router,
                                   "amount": str(amount_in)}
    to_self = ctx.account is not None and recipient.lower() == ctx.account.lower()
    if slippage_source == "settings":
        slip_note = f" (max slippage {_fmt_pct(bps)}% [{bps} bps] from settings)"
    elif clamped:
        slip_note = (f" (max slippage {_fmt_pct(bps)}% [{bps} bps] from prompt, "
                     f"reduced from requested {_fmt_pct(requested_bps)}% [{requested_bps} bps])")
    else:
        slip_note = f" (max slippage {_fmt_pct(bps)}% [{bps} bps] from prompt)"
    summary = (f"Swap {h_in} {src.symbol} for at least {h_out} {dst.symbol} on Uniswap V2"
               + ("" if to_self else f", sent to {recipient}") + slip_note)
    display: dict[str, Any] = {
        "action": tool.spec.name,
        "from_token": src.symbol,
        "to_token": dst.symbol,
        "amount_in": h_in,
        "min_amount_out": h_out,
        "quoted_amount_out": h_quote,
        "recipient": recipient,
        "router": router,
        "slippage_bps": bps,
        "slippage_used_bps": bps,
        "slippage_source": slippage_source,
        "slippage_clamped": clamped,
        "deadline": dl,
    }
    if requested_bps is not None:
        display["slippage_requested_bps"] = requested_bps
    return ToolResult(
        tool=tool.spec.name,
        value={"from": src.symbol, "to": dst.symbol, "amount_in": h_in, "min_amount_out": h_out,
               "recipient": recipient},
        sign_request=SignRequest(kind="transaction", chain_id=ctx.chain_id, summary=summary,
                                 tx={"to": router, "value": value, "data": data}, display=display),
        meta=meta,
    )


class SwapTool(Tool):
    spec = ToolSpec(
        name="swap",
        description="Build an unsigned Uniswap V2 swap of one token for another; output goes to the user's account.",
        exec_class="sign",
        args=[
            ArgSpec(name="from", accepted=["currency", "output:doc_search:currency"], description="token sold"),
            ArgSpec(name="to", accepted=["currency", "output:doc_search:currency"], description="token bought"),
            ArgSpec(name="amount",
                    accepted=["amount", "output:math", "output:get_bal", "output:websearch:amount", "output:doc_search:amount"],
                    description="human-unit amount sold"),
            ArgSpec(name="slippage", accepted=["number"], optional=True,
                    description="max slippage in percent (e.g. 0.5 = 0.5%)"),
        ],
    )

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.check_args(args)
        account = self.require(ctx.account, "account")
        return build_swap(self, args, ctx, account)


TOOLS.register("swap")(SwapTool())
