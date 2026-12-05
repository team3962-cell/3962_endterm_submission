"""Fixed local token list (addendum 7.5). An unknown symbol is an error, never a guess.

Purpose:
    Define Token, TokenList, default_token_list, exact base-unit conversions without rounding,
    and plain-decimal human amount formatting without scientific notation.

Inputs / Outputs:
    - TokenList.get(symbol, chain_id) -> Token
    - TokenList.to_base_units(amount, token) -> int
    - TokenList.from_base_units(raw, token) -> Decimal
    - format_amount(amount) -> str

Failure codes:
    - ModuleError("core.tokens", "bad_symbol" | "unknown_token" | "bad_amount" | "too_many_decimals", ...)
"""
from __future__ import annotations
from decimal import Decimal, InvalidOperation
from typing import Optional

from pydantic import BaseModel

from .errors import ModuleError

MODULE = "core.tokens"

CHAIN_NAMES: dict[int, str] = {
    1: "Mainnet",
    31337: "Anvil",
    11155111: "Sepolia",
    17000: "Holesky",
}


def chain_name(chain_id: int) -> str:
    """Return a human-readable network name for `chain_id`."""
    return CHAIN_NAMES.get(chain_id, f"Chain {chain_id}")


def format_amount(amount: Decimal | int | str) -> str:
    """Format a finite human-unit amount as plain decimal with no exponent or superfluous trailing zeros."""
    if isinstance(amount, bool) or amount is None or not isinstance(amount, (Decimal, int, str)):
        raise ModuleError(MODULE, "bad_amount", f"amount {amount!r} is not a number")
    try:
        d = amount if isinstance(amount, Decimal) else Decimal(str(amount).strip())
    except (InvalidOperation, ValueError):
        raise ModuleError(MODULE, "bad_amount", f"amount {amount!r} is not a number")
    if not d.is_finite():
        raise ModuleError(MODULE, "bad_amount", f"amount must be finite, got {amount!r}")
    if d == 0:
        return "0"
    s = format(d, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


class Token(BaseModel):
    symbol: str
    chain_id: int
    address: Optional[str] = None  # None = native ETH
    decimals: int
    supports_permit: bool = False  # EIP-2612
    permit_name: str = ""
    permit_version: str = "1"
    approve_zero_first: bool = False  # reset non-zero ERC-20 allowance to 0 before setting a new value
    verified: bool = True

    @property
    def is_native(self) -> bool:
        return self.address is None


class TokenList:
    def __init__(self, tokens: list[Token]):
        self._by_key = {(t.symbol.upper(), t.chain_id): t for t in tokens}
        self._by_symbol: dict[str, str] = {}
        for t in tokens:
            self._by_symbol.setdefault(t.symbol.upper(), t.symbol)

    def all(self) -> list[Token]:
        """Return all configured Token entries."""
        return list(self._by_key.values())

    def find_symbol(self, symbol: str) -> Optional[str]:
        """Return canonical symbol on any chain (case-insensitive), or None if not found."""
        if not isinstance(symbol, str):
            return None
        return self._by_symbol.get(symbol.strip().upper())

    def get(self, symbol: str, chain_id: int) -> Token:
        if not isinstance(symbol, str):
            raise ModuleError(MODULE, "bad_symbol", f"symbol must be a string, got {type(symbol).__name__}")
        key = symbol.strip().upper()
        t = self._by_key.get((key, chain_id))
        if t is None:
            if key in self._by_symbol:
                canonical = self._by_symbol[key]
                raise ModuleError(
                    MODULE,
                    "token_not_on_chain",
                    f"token {canonical} is not available on {chain_name(chain_id)} (chain {chain_id})",
                    {"symbol": canonical, "chain_id": chain_id},
                )
            raise ModuleError(MODULE, "unknown_token",
                              f"token {symbol!r} is not in the local list for chain {chain_id}")
        return t

    def to_base_units(self, amount, token: Token) -> int:
        if isinstance(amount, bool) or amount is None:
            raise ModuleError(MODULE, "bad_amount", f"amount {amount!r} is not a number")
        try:
            d = amount if isinstance(amount, Decimal) else Decimal(str(amount).strip())
        except (InvalidOperation, ValueError):
            raise ModuleError(MODULE, "bad_amount", f"amount {amount!r} is not a number")
        if not d.is_finite() or d <= 0:
            raise ModuleError(MODULE, "bad_amount", f"amount must be positive and finite, got {amount!r}")
        _sign, digits, exp = d.as_tuple()
        if not isinstance(exp, int):
            raise ModuleError(MODULE, "bad_amount", f"amount must be positive and finite, got {amount!r}")
        shift = exp + token.decimals
        if shift >= 0:
            int_val = int("".join(str(x) for x in digits)) if digits else 0
            return int_val * (10 ** shift)
        k = -shift
        if k >= len(digits) or any(x != 0 for x in digits[-k:]):
            raise ModuleError(MODULE, "too_many_decimals",
                              f"{amount} has more than {token.decimals} decimals for {token.symbol}")
        return int("".join(str(x) for x in digits[:-k]))

    @staticmethod
    def from_base_units(raw: int, token: Token) -> Decimal:
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise ModuleError(MODULE, "bad_amount", f"base units must be an int, got {raw!r}")
        if token.decimals == 0:
            return Decimal(raw)
        s = str(abs(raw))
        if len(s) <= token.decimals:
            s = s.rjust(token.decimals + 1, "0")
        int_part = s[:-token.decimals]
        frac_part = s[-token.decimals:].rstrip("0")
        sign = "-" if raw < 0 else ""
        return Decimal(f"{sign}{int_part}.{frac_part}" if frac_part else f"{sign}{int_part}")


# Mainnet addresses. Chain 31337 = Anvil forking mainnet, so the same addresses apply.
_MAINNET = [
    dict(symbol="ETH", address=None, decimals=18),
    dict(symbol="WETH", address="0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2", decimals=18),
    dict(symbol="USDC", address="0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48", decimals=6,
         supports_permit=True, permit_name="USD Coin", permit_version="2"),
    dict(symbol="USDT", address="0xdAC17F958D2ee523a2206206994597C13D831ec7", decimals=6,
         approve_zero_first=True),
    dict(symbol="DAI", address="0x6B175474E89094C44Da98b954EedeAC495271d0F", decimals=18),
]


# Sepolia (chain 11155111) addresses: unverified until checked on chain.
_SEPOLIA = [
    dict(symbol="ETH", address=None, decimals=18, verified=True),
    dict(symbol="WETH", address="0xfFf9976782d46CC05630D1f6eBAb18b2324d6B14", decimals=18, verified=False),
    dict(symbol="USDC", address="0x1c7D4B196Cb0C7B01d743Fbc6116a902379C7238", decimals=6, verified=False),
]


def default_token_list() -> TokenList:
    return TokenList(
        [Token(chain_id=c, **t) for c in (1, 31337) for t in _MAINNET]
        + [Token(chain_id=11155111, **t) for t in _SEPOLIA]
    )
