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
_CONTRACT_ADDRESSES = frozenset(
    {
        *_DECIMALS,
        "0xfff9976782d46cc05630d1f6ebab18b2324d6b14",  # Sepolia WETH
        "0x1c7d4b196cb0c7b01d743fbc6116a902379c7238",  # Sepolia USDC
        "0x7a250d5630b4cf539739df2c5dacb4c659f2488d",  # Uniswap V2 Router02
        "0xd9e1ce17f2641f24ae83637ab66a2cca9c378b9f",  # SushiSwap V2 Router02
        "0xee567fe1712faf6149d80da1e6934e354124cfe3",  # Sepolia Uniswap V2 Router02
        "0xf62c03e08ada871a0beb309762e260a7a6a880e6",  # Sepolia Uniswap V2 Factory
        "0x000000000022d473030f116ddee9f6b43ac78ba3",  # Permit2
        "0x87870bca3f3fd6335c3f4ce8392d69350b4fa4e2",  # Aave V3 Pool
        "0x3fc91a3afd70395cd496c647d5a6cc9d4b2b7fad",  # Uniswap Universal Router
    }
)


class FakeChainGap(Exception):
    """The fake chain was asked something it does not model."""


def _word(n: int) -> str:
    return "0x" + format(n, "064x")


class WalletRefused(Exception):
    """The wallet would not send the transaction (as MetaMask does when value + fee exceeds the balance)."""


class FakeChain:
    GAS_PRICE_WEI = 10**9
    SEND_GAS = 21000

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
        if method == "eth_gasPrice":
            return hex(self.GAS_PRICE_WEI)
        if method == "eth_estimateGas":
            return hex(self.SEND_GAS)
        if method == "eth_getCode":
            target = str(params[0]).lower() if params else ""
            return "0x6000" if target in _CONTRACT_ADDRESSES else "0x"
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
        if sel == "0xd06ca61f":  # getAmountsOut(uint256,address[])
            # offset, length 2, amount in (ignored by the decoder), 1 USDC out
            return "0x" + format(0x20, "064x") + format(2, "064x") + format(1, "064x") + format(10**6, "064x")
        raise FakeChainGap(f"fake chain does not model eth_call selector {sel} on {to or '?'}")

    # wallet side -----------------------------------------------------------------------------------
    def mine(self, sender: str, tx: dict[str, Any]) -> str:
        raw = tx.get("value") or 0
        value = raw if isinstance(raw, int) else int(str(raw), 0)
        fee = self.SEND_GAS * self.GAS_PRICE_WEI
        if value + fee > self.eth_balance:
            raise WalletRefused("insufficient funds for gas * price + value")
        self.eth_balance -= value + fee
        tx_hash = "0x" + format(len(self.txs) + 1, "064x")
        self.txs[tx_hash] = {
            "hash": tx_hash,
            "from": sender,
            "to": tx.get("to"),
            "value": tx.get("value") or "0x0",
            "input": tx.get("data") or "0x",
        }
        return tx_hash
