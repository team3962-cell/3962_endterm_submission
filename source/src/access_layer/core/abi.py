"""Minimal ABI helpers (static types only). No signing, no keys."""
from __future__ import annotations
import re
from .errors import ModuleError

MODULE = "core.abi"
_ADDR = re.compile(r"^0x[0-9a-fA-F]{40}$")

SELECTORS = {
    "balanceOf(address)": "0x70a08231",
    "transfer(address,uint256)": "0xa9059cbb",
    "approve(address,uint256)": "0x095ea7b3",
    "allowance(address,address)": "0xdd62ed3e",
    "transferFrom(address,address,uint256)": "0x23b872dd",
    "allowance(address,address,address)": "0x927da105",
    "nonces(address)": "0x7ecebe00",
    "approve(address,address,uint160,uint48)": "0x87517c45",
    "transferFrom(address,address,uint160,address)": "0x36c78516",
    "getAmountsOut(uint256,address[])": "0xd06ca61f",
    "swapExactETHForTokens(uint256,address[],address,uint256)": "0x7ff36ab5",
    "swapExactTokensForETH(uint256,uint256,address[],address,uint256)": "0x18cbafe5",
    "swapExactTokensForTokens(uint256,uint256,address[],address,uint256)": "0x38ed1739",
}
MAX_UINT256 = 2**256 - 1
MAX_UINT160 = 2**160 - 1
MAX_UINT48 = 2**48 - 1


def check_address(addr, what: str = "address") -> str:
    if not isinstance(addr, str) or not _ADDR.match(addr):
        raise ModuleError(MODULE, "bad_address", f"{what} is not a 20-byte hex address: {addr!r}")
    return addr


def enc_address(addr: str) -> str:
    return check_address(addr)[2:].lower().rjust(64, "0")


def enc_uint(n: int) -> str:
    if not isinstance(n, int) or isinstance(n, bool) or n < 0 or n > MAX_UINT256:
        raise ModuleError(MODULE, "bad_uint", f"not a uint256: {n!r}")
    return format(n, "064x")


def enc_address_array(addrs: list[str]) -> str:
    """Encodes length + elements (the caller places the head offset)."""
    return enc_uint(len(addrs)) + "".join(enc_address(a) for a in addrs)


def dec_uint(hexstr: str, index: int = 0) -> int:
    h = (hexstr or "0x")[2:]
    word = h[index * 64:(index + 1) * 64]
    if len(word) != 64:
        raise ModuleError(MODULE, "bad_return", f"missing word {index} in return data")
    return int(word, 16)


def dec_permit2_allowance(hexstr: str) -> tuple[int, int, int]:
    """Decode Permit2 allowance(address,address,address) -> (amount, expiration, nonce)."""
    if not isinstance(hexstr, str) or not hexstr.startswith("0x"):
        raise ModuleError(MODULE, "bad_return", f"expected 0x hex return data, got {hexstr!r}")
    try:
        amount = dec_uint(hexstr, 0)
        expiration = dec_uint(hexstr, 1)
        nonce = dec_uint(hexstr, 2)
    except ValueError as exc:
        raise ModuleError(MODULE, "bad_return", f"non-hex Permit2 allowance return data: {hexstr!r}") from exc
    if amount > MAX_UINT160 or expiration > MAX_UINT48 or nonce > MAX_UINT48:
        raise ModuleError(MODULE, "bad_return", "Permit2 allowance word exceeds uint160/uint48 bounds")
    return amount, expiration, nonce
