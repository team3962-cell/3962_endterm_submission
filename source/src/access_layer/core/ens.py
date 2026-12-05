"""Shared ASCII-only ENS forward resolution helper.

Purpose:
    Resolve ENS names through the on-chain ENS registry (`resolver(bytes32)` ->
    `addr(bytes32)`) for pre-resolution before planning and document/web address
    extraction, keeping all safety checks (ASCII-only labels, zero-address checks)
    in one place.

Failure codes (ModuleError with module="core.ens"):
    - bad_ens: name is not a string or contains non-ASCII / invalid labels.
    - missing_context: RPC client is None.
    - no_resolver: ENS registry returned zero resolver (or the registry call reverted).
    - no_address: ENS resolver returned zero address, or its addr() call reverted.
    - core.abi.bad_address: malformed address returned from resolver.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

from .abi import check_address
from .errors import ModuleError

MODULE = "core.ens"
ENS_REGISTRY = "0x00000000000C2E074eC69A0dFb2997BA6C7d2e1e"
SEL_RESOLVER = "0x0178b8bf"  # resolver(bytes32)
SEL_ADDR = "0x3b3b57de"      # addr(bytes32)
_LABEL = re.compile(r"^[a-z0-9-]+$")  # ASCII only: no homoglyph names until UTS-46 normalisation is added
ENS_RE = re.compile(
    r"(?<![\w-])(?:[A-Za-z0-9-]+\.)+eth(?![\w-]|\.[A-Za-z0-9_-])",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class EnsResolution:
    """Result of a forward ENS lookup."""

    name: str
    address: str
    resolver: str


def keccak256(data: bytes) -> bytes:
    """Compute Keccak-256 digest."""
    from Crypto.Hash import keccak  # pycryptodome

    return keccak.new(digest_bits=256, data=data).digest()


def namehash(name: str) -> bytes:
    """Compute EIP-137 namehash for an ASCII ENS name."""
    node = b"\x00" * 32
    for label in reversed(name.split(".")):
        node = keccak256(node + keccak256(label.encode("ascii")))
    return node


def validate_ascii_ens_name(name: Any) -> str:
    """Validate and normalize an ASCII ENS name; raises ModuleError('core.ens', 'bad_ens') on failure."""
    if not isinstance(name, str):
        raise ModuleError(MODULE, "bad_ens", f"ens name must be a string, got {name!r}")
    norm = name.strip().lower()
    labels = norm.split(".")
    if len(labels) < 2 or not all(_LABEL.match(x) for x in labels):
        raise ModuleError(
            MODULE,
            "bad_ens",
            f"{norm!r} is not an ASCII ENS name (non-ASCII names are rejected)",
            {"ens": norm},
        )
    return norm


def _ens_call(rpc: Any, to: str, data: str, norm: str, revert_code: str, revert_msg: str) -> str:
    """eth_call for ENS lookups; a contract revert becomes `revert_code`, other RPC faults propagate."""
    try:
        out = rpc.call("eth_call", [{"to": to, "data": data}, "latest"])
    except ModuleError as exc:
        if exc.code == "rpc_error" and "revert" in (exc.message or "").lower():
            raise ModuleError(MODULE, revert_code, revert_msg, {"ens": norm}) from exc
        raise
    return (out or "0x")[2:]


def resolve_ens(
    name: Any,
    rpc: Any,
    *,
    ens_registry: str = ENS_REGISTRY,
) -> EnsResolution:
    """Forward-resolve an ASCII ENS name through the on-chain registry."""
    norm = validate_ascii_ens_name(name)
    if rpc is None:
        raise ModuleError(MODULE, "missing_context", "rpc is not configured for ENS resolution")
    node = namehash(norm).hex()
    registry = ens_registry or ENS_REGISTRY
    resolver_word = _ens_call(rpc, registry, SEL_RESOLVER + node, norm, "no_resolver", f"{norm} has no resolver")
    if len(resolver_word) < 64 or int(resolver_word[:64], 16) == 0:
        raise ModuleError(MODULE, "no_resolver", f"{norm} has no resolver", {"ens": norm})
    resolver = "0x" + resolver_word[24:64]
    # A resolver without addr(bytes32) reverts (e.g. alice.eth on Sepolia): that means no address, not an RPC fault.
    addr_word = _ens_call(rpc, resolver, SEL_ADDR + node, norm, "no_address", f"{norm} does not resolve to an address")
    if len(addr_word) < 64 or int(addr_word[24:64], 16) == 0:
        raise ModuleError(MODULE, "no_address", f"{norm} does not resolve to an address", {"ens": norm})
    addr = check_address("0x" + addr_word[24:64], f"ENS address for {norm}")
    return EnsResolution(name=norm, address=addr, resolver=resolver)
