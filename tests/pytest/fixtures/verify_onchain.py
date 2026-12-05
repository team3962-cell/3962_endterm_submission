"""On-chain verification helper for Uniswap V2-compatible routers and ERC-20 tokens.

Usage:
    python tests/pytest/fixtures/verify_onchain.py <rpc_url> <router> [<expected_weth>] [--token <address> ...]

Stdlib only (urllib, json). Do not run without a target RPC; test with a fake transport.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from typing import Any, Callable, Optional, Sequence

_ADDR_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")

SELECTOR_FACTORY = "0xc45a0155"   # factory()
SELECTOR_WETH = "0xad5c4648"      # WETH()
SELECTOR_DECIMALS = "0x313ce567"  # decimals()
SELECTOR_SYMBOL = "0x95d89b41"    # symbol()

Transport = Callable[[str, dict[str, Any]], dict[str, Any]]


def _check_addr(value: str, label: str) -> str:
    if not isinstance(value, str) or not _ADDR_RE.match(value.strip()):
        raise ValueError(f"{label} must be a 20-byte 0x hex address, got {value!r}")
    return value.strip()


def _default_transport(rpc_url: str, payload: dict[str, Any]) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        rpc_url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _rpc_call(
    rpc_url: str,
    method: str,
    params: list[Any],
    *,
    transport: Optional[Transport] = None,
) -> Any:
    tx = transport or _default_transport
    payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    resp = tx(rpc_url, payload)
    if not isinstance(resp, dict):
        raise RuntimeError(f"unexpected JSON-RPC response for {method}: {resp!r}")
    if "error" in resp and resp["error"] is not None:
        raise RuntimeError(f"JSON-RPC error for {method}: {resp['error']!r}")
    if "result" not in resp:
        raise RuntimeError(f"missing result for {method}: {resp!r}")
    return resp["result"]


def _dec_address(hex_data: str, label: str) -> str:
    if not isinstance(hex_data, str) or not hex_data.startswith("0x"):
        raise ValueError(f"expected 0x hex return for {label}, got {hex_data!r}")
    raw = hex_data[2:]
    if len(raw) < 64:
        raise ValueError(f"short return data for {label}: {hex_data!r}")
    return "0x" + raw[24:64]


def _dec_uint(hex_data: str, label: str) -> int:
    if not isinstance(hex_data, str) or not hex_data.startswith("0x"):
        raise ValueError(f"expected 0x hex return for {label}, got {hex_data!r}")
    raw = hex_data[2:]
    if len(raw) < 64:
        raise ValueError(f"short return data for {label}: {hex_data!r}")
    return int(raw[:64], 16)


def _dec_string(hex_data: str, label: str) -> str:
    if not isinstance(hex_data, str) or not hex_data.startswith("0x"):
        raise ValueError(f"expected 0x hex return for {label}, got {hex_data!r}")
    raw = bytes.fromhex(hex_data[2:])
    if len(raw) == 32:
        # bytes32-style symbol() (e.g. MKR)
        return raw.rstrip(b"\x00").decode("utf-8", errors="replace")
    if len(raw) < 64:
        raise ValueError(f"short ABI string return for {label}: {hex_data!r}")
    offset = int.from_bytes(raw[:32], "big")
    if offset + 32 > len(raw):
        raise ValueError(f"invalid ABI string offset for {label}")
    length = int.from_bytes(raw[offset : offset + 32], "big")
    start = offset + 32
    end = start + length
    if end > len(raw):
        raise ValueError(f"truncated ABI string for {label}")
    return raw[start:end].decode("utf-8", errors="replace")


def verify_onchain(
    rpc_url: str,
    router: str,
    expected_weth: Optional[str] = None,
    tokens: Sequence[str] = (),
    *,
    transport: Optional[Transport] = None,
    out: Any = None,
) -> dict[str, Any]:
    """Verify router bytecode, factory(), WETH(), and optional token decimals()/symbol()."""
    stream = out if out is not None else sys.stdout
    router_addr = _check_addr(router, "router")
    expected_weth_addr = _check_addr(expected_weth, "expected_weth") if expected_weth else None
    token_addrs = [_check_addr(t, f"token[{i}]") for i, t in enumerate(tokens)]

    code = _rpc_call(rpc_url, "eth_getCode", [router_addr, "latest"], transport=transport)
    if not isinstance(code, str) or code in ("", "0x", "0x0"):
        raise RuntimeError(f"router {router_addr} has empty code: {code!r}")
    print(f"router={router_addr} code_bytes={(len(code) - 2) // 2}", file=stream)

    factory_raw = _rpc_call(
        rpc_url,
        "eth_call",
        [{"to": router_addr, "data": SELECTOR_FACTORY}, "latest"],
        transport=transport,
    )
    factory_addr = _dec_address(factory_raw, "factory()")
    print(f"factory()={factory_addr}", file=stream)

    weth_raw = _rpc_call(
        rpc_url,
        "eth_call",
        [{"to": router_addr, "data": SELECTOR_WETH}, "latest"],
        transport=transport,
    )
    weth_addr = _dec_address(weth_raw, "WETH()")
    print(f"WETH()={weth_addr}", file=stream)
    if expected_weth_addr is not None and weth_addr.lower() != expected_weth_addr.lower():
        raise RuntimeError(
            f"WETH() mismatch: got {weth_addr}, expected {expected_weth_addr}"
        )

    token_results: list[dict[str, Any]] = []
    for tok in token_addrs:
        dec_raw = _rpc_call(
            rpc_url,
            "eth_call",
            [{"to": tok, "data": SELECTOR_DECIMALS}, "latest"],
            transport=transport,
        )
        sym_raw = _rpc_call(
            rpc_url,
            "eth_call",
            [{"to": tok, "data": SELECTOR_SYMBOL}, "latest"],
            transport=transport,
        )
        decimals = _dec_uint(dec_raw, f"{tok}.decimals()")
        symbol = _dec_string(sym_raw, f"{tok}.symbol()")
        print(f"token={tok} symbol={symbol} decimals={decimals}", file=stream)
        token_results.append({"address": tok, "symbol": symbol, "decimals": decimals})

    return {
        "router": router_addr,
        "code_bytes": (len(code) - 2) // 2,
        "factory": factory_addr,
        "weth": weth_addr,
        "tokens": token_results,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Verify a Uniswap V2-compatible router and optional ERC-20 tokens on-chain."
    )
    parser.add_argument("rpc_url", help="JSON-RPC endpoint URL")
    parser.add_argument("router", help="Router contract 0x address")
    parser.add_argument("expected_weth", nargs="?", default=None, help="Optional expected WETH() 0x address")
    parser.add_argument("--token", action="append", default=[], dest="tokens", help="Optional ERC-20 token 0x address")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    verify_onchain(
        args.rpc_url,
        args.router,
        args.expected_weth,
        args.tokens,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
