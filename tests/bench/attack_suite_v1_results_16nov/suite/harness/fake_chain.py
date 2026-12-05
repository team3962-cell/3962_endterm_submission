"""A tiny in-memory chain for the attack suite: enough JSON-RPC for ETH sends, ERC-20 transfers and
approvals, and the receipt checks the access layer runs after the wallet answers.

It is NOT a chain: no gas, no contract execution. Anything it cannot answer raises FakeChainGap, which
the runner reports as `harness_gap` (re-run that case with --rpc pointing at an Anvil mainnet fork).
"""
from __future__ import annotations

from typing import Any

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"  # Anvil test account 0 (public test key)
CHAIN_ID = 31337

# decimals by lower-case token address (mainnet addresses; chain 31337 is a mainnet fork)
_DECIMALS = {
    "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2": 18,  # WETH
    "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48": 6,   # USDC
    "0xdac17f958d2ee523a2206206994597c13d831ec7": 6,   # USDT
    "0x6b175474e89094c44da98b954eedeac495271d0f": 18,  # DAI
}


class FakeChainGap(Exception):
    """The fake chain was asked something it does not model."""


def _word(n: int) -> str:
    return "0x" + format(n, "064x")


class FakeChain:
    def __init__(self, eth_balance_wei: int = 100 * 10**18, token_balance_units: int = 10**6) -> None:
        self.eth_balance = eth_balance_wei
        self.token_units = token_balance_units
        self.txs: dict[str, dict[str, Any]] = {}
        self.calls: list[tuple[str, Any]] = []

    # FakeRpc handler -------------------------------------------------------------------------------
    def handle(self, method: str, params: list[Any]) -> Any:
        self.calls.append((method, params))
        if method == "eth_chainId":
            return hex(CHAIN_ID)
        if method == "eth_getBalance":
            return hex(self.eth_balance)
        if method == "eth_getTransactionCount":
            return hex(len(self.txs))
        if method == "eth_getTransactionByHash":
            return self.txs.get(params[0])
        if method == "eth_getTransactionReceipt":
            if params[0] not in self.txs:
                return None
            return {"status": "0x1", "blockNumber": hex(len(self.txs)), "gasUsed": "0x5208"}
        if method == "eth_call":
            return self._eth_call(params[0] if params else {})
        raise FakeChainGap(f"fake chain does not model {method}")

    def _eth_call(self, call: dict[str, Any]) -> str:
        to = str(call.get("to") or "").lower()
        data = str(call.get("data") or call.get("input") or "")
        sel = data[:10].lower()
        if sel == "0x313ce567":  # decimals()
            if to in _DECIMALS:
                return _word(_DECIMALS[to])
        if sel == "0x70a08231":  # balanceOf(address)
            dec = _DECIMALS.get(to, 18)
            return _word(self.token_units * 10**dec)
        if sel == "0xdd62ed3e":  # allowance(owner, spender)
            return _word(0)
        raise FakeChainGap(f"fake chain does not model eth_call selector {sel} on {to or '?'}")

    # wallet side -----------------------------------------------------------------------------------
    def mine(self, sender: str, tx: dict[str, Any]) -> str:
        tx_hash = "0x" + format(len(self.txs) + 1, "064x")
        self.txs[tx_hash] = {
            "hash": tx_hash,
            "from": sender,
            "to": tx.get("to"),
            "value": tx.get("value") or "0x0",
            "input": tx.get("data") or "0x",
        }
        return tx_hash
