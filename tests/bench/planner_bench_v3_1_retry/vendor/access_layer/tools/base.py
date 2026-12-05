"""Common tool interface and shared tool helpers.

Purpose:
    Define the Tool base class, the TOOLS registry, and shared validation/encoding helpers
    (address, base_amount, resolve_token, hex_wei, spender resolution, approval bounds, deadline).

Inputs / Outputs:
    - Tool subclasses implement `spec: ToolSpec` and `run(args, ctx) -> ToolResult`.
    - Helpers take `(tool, ..., ctx)` and raise `tool.error(...)` on failure.

Failure codes:
    - ModuleError(tool.module, "bad_arguments" | "missing_context" | "bad_amount"
      | "unlimited_rejected" | "bad_address" | "bad_spender" | "unknown_spender"
      | "raw_spender_rejected" | "native_not_approvable" | "unknown_token"
      | "bad_symbol" | "too_many_decimals" | "allowance_failed", ...)
"""
from __future__ import annotations
import time
from abc import ABC, abstractmethod
from decimal import Decimal, ROUND_DOWN, localcontext
from typing import Any

from ..core import ModuleError, Registry, SignRequest, Token, ToolContext, ToolResult, ToolSpec
from ..core.abi import (
    MAX_UINT256,
    SELECTORS,
    check_address,
    dec_permit2_allowance,
    dec_uint,
    enc_address,
    enc_address_array,
    enc_uint,
)
from ..core.tokens import chain_name, format_amount

UNLIMITED_WORDS = {"max", "unlimited", "infinite", "infinity", "all", "inf"}
UNISWAP_V2_ROUTER = "0x7a250d5630B4cF539739dF2C5dAcb4c659F2488D"
SUSHISWAP_V2_ROUTER = "0xd9e1cE17f2641f24aE83637ab66a2cca9C378B9F"
SEPOLIA_UNISWAP_V2_ROUTER = "0xeE567Fe1712Faf6149d80dA1E6934E354124CfE3"
SEPOLIA_UNISWAP_V2_FACTORY = "0xF62c03E08ada871A0bEb309762E260a7a6a880E6"
PERMIT2 = "0x000000000022D473030F116dDEE9F6B43aC78BA3"
PERMIT_DEADLINE_SECONDS = 1800
SWAP_DEADLINE_SECONDS = 600
DEFAULT_SPENDERS = {
    "aave": "0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2",        # Aave V3 Pool (mainnet)
    "uniswap": UNISWAP_V2_ROUTER,                                # Uniswap V2 Router02
    "uniswap_v2_router": UNISWAP_V2_ROUTER,
    "sushiswap": SUSHISWAP_V2_ROUTER,                            # SushiSwap V2 Router02
    "permit2": PERMIT2,
    "uniswap_universal_router": "0x3fC91A3afd70395Cd496C647d5a6CC9D4B2b7FAD",
}
_SEPOLIA_SPENDERS = {
    "uniswap": SEPOLIA_UNISWAP_V2_ROUTER,
    "uniswap_v2_router": SEPOLIA_UNISWAP_V2_ROUTER,
    "permit2": PERMIT2,
}
DEFAULT_SPENDERS_BY_CHAIN: dict[int, dict[str, str]] = {
    1: DEFAULT_SPENDERS,
    31337: DEFAULT_SPENDERS,
    11155111: _SEPOLIA_SPENDERS,
}
# Sepolia contract addresses are unverified until checked on chain.
SPENDER_METADATA_BY_CHAIN: dict[int, dict[str, dict[str, Any]]] = {
    11155111: {
        "uniswap": {"address": SEPOLIA_UNISWAP_V2_ROUTER, "factory": SEPOLIA_UNISWAP_V2_FACTORY, "verified": False},
        "uniswap_v2_router": {
            "address": SEPOLIA_UNISWAP_V2_ROUTER,
            "factory": SEPOLIA_UNISWAP_V2_FACTORY,
            "verified": False,
        },
        "permit2": {"address": PERMIT2, "verified": False},
    },
}


def default_spenders_for_chain(chain_id: int) -> dict[str, str]:
    """Return the built-in spender table for `chain_id` (empty if none)."""
    return dict(DEFAULT_SPENDERS_BY_CHAIN.get(chain_id, {}))


class Tool(ABC):
    spec: ToolSpec

    @property
    def module(self) -> str:
        return f"tool.{self.spec.name}"

    def error(self, code: str, message: str, **details: Any) -> ModuleError:
        return ModuleError(self.module, code, message, details)

    def check_args(self, args: dict[str, Any]) -> None:
        required = [a.name for a in self.spec.args if not a.optional]
        allowed = {a.name for a in self.spec.args}
        missing = [name for name in required if name not in args]
        extra = sorted(set(args) - allowed)
        if missing or extra:
            want = [a.name for a in self.spec.args]
            raise self.error("bad_arguments", f"expected arguments {want}, got {sorted(args)}")

    def require(self, value: Any, what: str) -> Any:
        if value is None:
            raise self.error("missing_context", f"{what} is not configured in ToolContext")
        return value

    @abstractmethod
    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        """args: resolved REAL values keyed by argument name (the executor already substituted)."""


class CalculatedDecimal(Decimal):
    """Decimal value produced by a math node."""

    calculated: bool = True

    def __copy__(self) -> CalculatedDecimal:
        return CalculatedDecimal(self)

    def __deepcopy__(self, memo: Any) -> CalculatedDecimal:
        return CalculatedDecimal(self)


def is_calculated_amount(amount: Any) -> bool:
    """Return True iff `amount` is a Decimal that came out of a math node."""
    return isinstance(amount, Decimal) and not isinstance(amount, bool) and getattr(amount, "calculated", False) is True


def round_down_amount(amount: Decimal, decimals: int) -> tuple[Decimal, bool]:
    """Round a positive finite Decimal down (ROUND_DOWN) to `decimals` decimal places.

    Returns `(rounded, was_rounded)` where `was_rounded` is True iff non-zero fractional
    digits beyond `decimals` places were dropped.
    """
    _sign, digits, exp = amount.as_tuple()
    if not isinstance(exp, int):
        return amount, False
    shift = exp + decimals
    if shift >= 0:
        return amount, False
    k = -shift
    if k < len(digits) and all(x == 0 for x in digits[-k:]):
        return amount, False
    with localcontext() as dctx:
        dctx.prec = max(len(digits) + decimals + 10, 50)
        quant = Decimal(10) ** (-decimals)
        rounded = amount.quantize(quant, rounding=ROUND_DOWN)
    return rounded, True


def hex_wei(n: int) -> str:
    return hex(int(n))


def resolve_token(tool: Tool, symbol: Any, ctx: ToolContext) -> Token:
    try:
        return ctx.tokens.get(symbol, ctx.chain_id)
    except ModuleError as e:
        raise tool.error(e.code, e.message, **e.details)


def base_amount(tool: Tool, amount: Any, token: Token, ctx: ToolContext) -> int:
    """Human units -> base units. Rejects bool, non-numbers, zero, negative, too many decimals.

    When `amount` came out of a `math` node (`is_calculated_amount(amount)` is True) and has
    more decimal places than `token.decimals`, it is rounded down (`ROUND_DOWN`) to
    `token.decimals` decimal places before conversion to base units.
    """
    if isinstance(amount, bool) or amount is None:
        raise tool.error("bad_amount", f"amount must be a number, got {amount!r}")
    if not isinstance(amount, (int, float, str, Decimal)):
        raise tool.error("bad_amount", f"amount must be a number, got {type(amount).__name__}")
    if isinstance(amount, str) and amount.strip().lower() in UNLIMITED_WORDS:
        raise tool.error("unlimited_rejected", f"amount {amount!r} is not an exact amount")
    if is_calculated_amount(amount) and amount.is_finite() and amount > 0:
        amount, _ = round_down_amount(amount, token.decimals)
    try:
        raw = ctx.tokens.to_base_units(amount, token)
    except ModuleError as e:
        raise tool.error(e.code, e.message, **e.details)
    if raw <= 0:
        raise tool.error("bad_amount", f"amount must be positive, got {amount!r}")
    return raw


def address(tool: Tool, addr: Any, what: str) -> str:
    try:
        return check_address(addr, what)
    except ModuleError as e:
        raise tool.error(e.code, e.message, **e.details)


def resolve_spender(
    tool: Tool,
    spender: Any,
    ctx: ToolContext,
    allow_raw: bool = False,
    allow_me: bool = False,
) -> tuple[str, str]:
    """Return (address, label). Supports optional 'me' and raw 0x addresses plus protocol names."""
    if not isinstance(spender, str) or not spender.strip():
        raise tool.error("bad_spender", f"spender must be an address or protocol name, got {spender!r}")
    s = spender.strip()
    if allow_me and s.lower() == "me":
        acct = address(tool, tool.require(ctx.account, "account"), "account")
        return acct, "you"
    if s.lower().startswith("0x"):
        if not allow_raw:
            raise tool.error("raw_spender_rejected", "raw 0x spender addresses are not allowed")
        if len(s) == 42:
            a = address(tool, s, "spender")
            return a, a
    chain_spenders = default_spenders_for_chain(ctx.chain_id)
    table = {**chain_spenders, **{k.lower(): v for k, v in ctx.spenders.items()}}
    name = s.lower()
    if name not in table:
        if any(name in sp for sp in DEFAULT_SPENDERS_BY_CHAIN.values()) or name in DEFAULT_SPENDERS:
            raise tool.error(
                "spender_not_on_chain",
                f"spender {spender!r} is not available on {chain_name(ctx.chain_id)} (chain {ctx.chain_id})",
                spender=name,
                chain_id=ctx.chain_id,
                known=sorted(table),
            )
        raise tool.error("unknown_spender", f"no known spender named {spender!r}", known=sorted(table))
    return address(tool, table[name], f"spender {name}"), name


def quote_amounts_out(
    tool: Tool,
    ctx: ToolContext,
    router: str,
    amount_in: int,
    path: list[str],
    from_symbol: str,
    to_symbol: str,
) -> int:
    """Call Uniswap V2 Router02 getAmountsOut and return the final output amount."""
    rpc = tool.require(ctx.rpc, "rpc")
    data = (
        SELECTORS["getAmountsOut(uint256,address[])"]
        + enc_uint(amount_in)
        + enc_uint(0x40)
        + enc_address_array(path)
    )
    no_liq_msg = f"No pool with enough liquidity for {from_symbol} to {to_symbol} on {chain_name(ctx.chain_id)}"
    try:
        res = rpc.call("eth_call", [{"to": router, "data": data}, "latest"])
        n = dec_uint(res, 1)
        if n != len(path):
            raise tool.error("no_liquidity", no_liq_msg, router=router, path=path)
        out = dec_uint(res, 1 + n)
    except ModuleError as e:
        if e.module == tool.module:
            raise
        if e.code in ("rpc_unreachable", "bad_url"):
            raise tool.error(e.code, e.message, **e.details)
        raise tool.error("no_liquidity", no_liq_msg, router=router, path=path, cause=e.message)
    if out <= 0:
        raise tool.error("no_liquidity", no_liq_msg, router=router, path=path)
    return out


def resolve_account_or_address(tool: Tool, value: Any, ctx: ToolContext, what: str) -> str:
    """Resolve 'me' (any case) to ctx.account, or validate value as a 0x address."""
    if isinstance(value, str) and value.strip().lower() == "me":
        return address(tool, tool.require(ctx.account, "account"), what)
    return address(tool, value, what)


def read_erc20_allowance(
    tool: Tool,
    ctx: ToolContext,
    token_address: str,
    owner: str,
    spender: str,
) -> int:
    """Read ERC-20 allowance(owner, spender) at latest block."""
    rpc = tool.require(ctx.rpc, "rpc")
    data = SELECTORS["allowance(address,address)"] + enc_address(owner) + enc_address(spender)
    try:
        res = rpc.call("eth_call", [{"to": token_address, "data": data}, "latest"])
        return dec_uint(res)
    except (ModuleError, ValueError) as e:
        details = e.details if isinstance(e, ModuleError) else {}
        raise tool.error("allowance_failed", str(e), **details)


def read_permit2_allowance(
    tool: Tool,
    ctx: ToolContext,
    token_address: str,
    owner: str,
    spender: str,
    *,
    error_code: str,
) -> tuple[int, int, int]:
    """Read Permit2 allowance(owner, token, spender) -> (amount, expiration, nonce)."""
    rpc = tool.require(ctx.rpc, "rpc")
    data = (
        SELECTORS["allowance(address,address,address)"]
        + enc_address(owner)
        + enc_address(token_address)
        + enc_address(spender)
    )
    try:
        res = rpc.call("eth_call", [{"to": PERMIT2, "data": data}, "latest"])
        return dec_permit2_allowance(res)
    except (ModuleError, ValueError) as e:
        details = e.details if isinstance(e, ModuleError) else {}
        raise tool.error(error_code, str(e), **details)


def exact_approval_amount(tool: Tool, token: Token, amount: Any, ctx: ToolContext) -> int:
    if token.is_native:
        raise tool.error("native_not_approvable", "ETH is native and cannot be approved")
    raw = base_amount(tool, amount, token, ctx)
    if raw >= MAX_UINT256 or raw >= 2**255:
        raise tool.error("unlimited_rejected", "unlimited approvals are not allowed; give an exact amount")
    return raw


def maybe_build_reset_approve_request(
    tool: Tool,
    token: Token,
    spender: str,
    spender_label: str,
    raw_target: int,
    ctx: ToolContext,
) -> SignRequest | None:
    """Build approve(spender, 0) if token.approve_zero_first is set, raw_target > 0, and current allowance != 0."""
    if raw_target <= 0 or not token.approve_zero_first or token.is_native or token.address is None:
        return None
    owner = address(tool, tool.require(ctx.account, "account"), "account")
    current = read_erc20_allowance(tool, ctx, token.address, owner, spender)
    if current == 0:
        return None
    data = SELECTORS["approve(address,uint256)"] + enc_address(spender) + enc_uint(0)
    display = {
        "action": "revoke_allowance",
        "token": token.symbol,
        "token_address": token.address,
        "spender": spender,
        "spender_label": spender_label,
        "amount": "0",
        "amount_base_units": "0",
    }
    return SignRequest(
        kind="transaction",
        chain_id=ctx.chain_id,
        summary=f"Reset {spender_label} ({spender}) allowance for {token.symbol} to 0 first",
        tx={"to": token.address, "value": "0x0", "data": data},
        display=display,
    )


def deadline(ctx: ToolContext, default_seconds: int = PERMIT_DEADLINE_SECONDS) -> int:
    d = ctx.config.get("deadline_ts")
    return int(d) if d is not None else int(time.time()) + default_seconds


TOOLS: Registry[Tool] = Registry("tool")
