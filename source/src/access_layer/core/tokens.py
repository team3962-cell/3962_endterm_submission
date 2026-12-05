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
import re
import threading
from typing import Any, Optional, Sequence

from pydantic import BaseModel

from .abi import check_address
from .ens import keccak256
from .errors import ModuleError

MODULE = "core.tokens"

MAX_CUSTOM_TOKENS_PER_CHAIN = 50
MAX_TOKEN_NAME_CHARS = 64
MIN_TOKEN_DECIMALS = 0
MAX_TOKEN_DECIMALS = 36
MAINNET_CHAIN_ID = 1
KNOWN_CHAINS: tuple[int, ...] = (MAINNET_CHAIN_ID, 31337, 11155111)
SYMBOL_RE = re.compile(r"^[A-Za-z0-9._+-]{1,11}$")
_HEX_RE = re.compile(r"^[0-9a-fA-F]+$")

BUILTIN_TOKEN_NAMES: dict[str, str] = {
    "ETH": "Ether",
    "WETH": "Wrapped Ether",
    "USDC": "USD Coin",
    "USDT": "Tether USD",
    "DAI": "Dai Stablecoin",
}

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
    name: str = ""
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


# Sepolia (chain 11155111) addresses: checked on chain 17 Nov 2026 (eth_getCode, decimals()).
_SEPOLIA = [
    dict(symbol="ETH", address=None, decimals=18, verified=True),
    dict(symbol="WETH", address="0xfFf9976782d46CC05630D1f6eBAb18b2324d6B14", decimals=18, verified=True),
    dict(symbol="USDC", address="0x1c7D4B196Cb0C7B01d743Fbc6116a902379C7238", decimals=6, verified=True,
         supports_permit=True, permit_name="USDC", permit_version="2"),
    # Aave V3 Sepolia faucet test tokens (bgd-labs aave-address-book AaveV3Sepolia), checked on chain
    # 30 Nov 2026: code present, symbol() and decimals() as listed. Not real Tether / Maker DAI: the test
    # USDT most likely has no "reset to zero first" rule; approve_zero_first stays on so the flow matches mainnet.
    dict(symbol="USDT", address="0xaA8E23Fb1079EA71e0a56F48a2aA51851D8433D0", decimals=6, verified=True,
         approve_zero_first=True),
    dict(symbol="DAI", address="0xFF34B3d4Aee8ddCd6F9AFFFB6Fe49bD371b8a357", decimals=18, verified=True),
]


_CUSTOM_TOKENS_LOCK = threading.RLock()
_CUSTOM_TOKENS: list[Token] = []

# Built-in tokens listed for the user by default (Settings token list, caps). Every other built-in
# (WETH, USDT, DAI) stays known to the app (WETH routes swaps; USDT keeps its reset-to-zero rule)
# but is hidden and has no cap until the user adds it by address (settings "listed_tokens").
DEFAULT_LISTED_SYMBOLS: frozenset[str] = frozenset({"ETH", "USDC"})
_LISTED_BUILTINS: dict[int, frozenset[str]] = {}


def to_checksum_address(addr: Any) -> str:
    """Validate a 20-byte 0x hex address and return its EIP-55 checksummed form."""
    if not isinstance(addr, str):
        raise ModuleError(MODULE, "bad_address", f"address must be a 20-byte hex string, got {addr!r}")
    try:
        cleaned = check_address(addr, "token address")
    except ModuleError as exc:
        raise ModuleError(MODULE, "bad_address", exc.message, exc.details) from exc
    body = cleaned[2:].lower()
    digest = keccak256(body.encode("ascii")).hex()
    return "0x" + "".join(
        ch.upper() if ch in "abcdef" and int(digest[i], 16) >= 8 else ch
        for i, ch in enumerate(body)
    )


def validate_token_symbol(symbol: Any) -> str:
    """Validate an ERC-20 symbol against the strict 1..11 char allowlist (A-Z a-z 0-9 . _ + -)."""
    if not isinstance(symbol, str) or SYMBOL_RE.fullmatch(symbol) is None:
        raise ModuleError(
            MODULE,
            "bad_symbol",
            "token symbol must be 1-11 characters of A-Z, a-z, 0-9, ., _, +, -",
        )
    return symbol


def validate_token_decimals(decimals: Any) -> int:
    """Validate ERC-20 decimals as an integer in 0..36."""
    if isinstance(decimals, bool) or not isinstance(decimals, int) or not (MIN_TOKEN_DECIMALS <= decimals <= MAX_TOKEN_DECIMALS):
        raise ModuleError(
            MODULE,
            "bad_decimals",
            f"token decimals must be an integer from {MIN_TOKEN_DECIMALS} to {MAX_TOKEN_DECIMALS}, got {decimals!r}",
        )
    return decimals


def clean_token_name(name: Any) -> str:
    """Return a safe single-line printable token display name trimmed to 64 characters."""
    if not isinstance(name, str):
        return ""
    cleaned = "".join(ch if (ch.isprintable() and ord(ch) >= 0x20) else " " for ch in name)
    cleaned = " ".join(cleaned.split())
    return cleaned[:MAX_TOKEN_NAME_CHARS]


def decode_abi_string_or_bytes32(hexdata: Any) -> Optional[str]:
    """Decode an ABI-encoded `string` or fixed `bytes32` return value from eth_call; None if unreadable."""
    if not isinstance(hexdata, str) or not hexdata.startswith(("0x", "0X")):
        return None
    body = hexdata[2:]
    if not body or len(body) % 2 != 0 or _HEX_RE.fullmatch(body) is None:
        return None
    raw = bytes.fromhex(body)
    if len(raw) >= 64:
        offset = int.from_bytes(raw[0:32], "big")
        if offset >= 32 and offset % 32 == 0 and offset + 32 <= len(raw):
            length = int.from_bytes(raw[offset:offset + 32], "big")
            end = offset + 32 + length
            if end <= len(raw):
                try:
                    return raw[offset + 32:end].decode("utf-8")
                except UnicodeDecodeError:
                    return None
        return None
    if len(raw) == 32:
        data = raw.rstrip(b"\x00")
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return None
    return None


def decode_abi_uint8_decimals(hexdata: Any) -> Optional[int]:
    """Decode an ABI-encoded uint word returned by ERC-20 decimals(); None if unreadable."""
    if not isinstance(hexdata, str) or not hexdata.startswith(("0x", "0X")):
        return None
    body = hexdata[2:]
    if len(body) < 64 or len(body) % 64 != 0 or _HEX_RE.fullmatch(body) is None:
        return None
    return int(body[:64], 16)


def builtin_tokens() -> list[Token]:
    """Return a fresh list of all built-in Token entries."""
    return (
        [Token(chain_id=c, **t) for c in (1, 31337) for t in _MAINNET]
        + [Token(chain_id=11155111, **t) for t in _SEPOLIA]
    )


def set_custom_tokens(tokens: Sequence[Token]) -> None:
    """Replace the module-level registry of user-added tokens (thread-safe)."""
    copied = [t.model_copy(deep=True) for t in tokens]
    with _CUSTOM_TOKENS_LOCK:
        _CUSTOM_TOKENS[:] = copied


def custom_tokens() -> list[Token]:
    """Return a snapshot list of all registered user-added tokens (thread-safe)."""
    with _CUSTOM_TOKENS_LOCK:
        return [t.model_copy(deep=True) for t in _CUSTOM_TOKENS]


def set_listed_builtins(listed: dict[int, Any]) -> None:
    """Replace the user-listed built-in symbols per chain (beyond DEFAULT_LISTED_SYMBOLS)."""
    cleaned = {int(cid): frozenset(str(s).upper() for s in syms) for cid, syms in listed.items() if syms}
    with _CUSTOM_TOKENS_LOCK:
        _LISTED_BUILTINS.clear()
        _LISTED_BUILTINS.update(cleaned)


def listed_builtins() -> dict[int, frozenset[str]]:
    """Return the user-listed built-in symbols per chain (thread-safe snapshot)."""
    with _CUSTOM_TOKENS_LOCK:
        return dict(_LISTED_BUILTINS)


def is_builtin_listed(token: Token) -> bool:
    """True when a built-in token is shown to the user: a default one, or one the user added."""
    sym = token.symbol.upper()
    if sym in DEFAULT_LISTED_SYMBOLS:
        return True
    with _CUSTOM_TOKENS_LOCK:
        return sym in _LISTED_BUILTINS.get(token.chain_id, frozenset())


def default_token_list() -> TokenList:
    builtins = builtin_tokens()
    builtin_keys = {(t.symbol.upper(), t.chain_id) for t in builtins}
    added = [t for t in custom_tokens() if (t.symbol.upper(), t.chain_id) not in builtin_keys]
    return TokenList(builtins + added)
