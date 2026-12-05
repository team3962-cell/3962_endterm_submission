"""JSON-RPC client contract and wallet-block sync barrier. Read tools use this; the default target is Anvil."""
from __future__ import annotations
import contextlib
import json
import time
import urllib.request
from typing import Any, Callable, Optional, Protocol

from .errors import ModuleError
from ..net import transport

MODULE = "core.rpc"
DEFAULT_RPC_URL = "http://127.0.0.1:8545"
RPC_SYNC_TIMEOUT_SECONDS = 60.0
RPC_SYNC_POLL_INTERVAL_SECONDS = 1.0
_RPC_SYNC_SLEEP_SLICE_SECONDS = 0.2
_UNBARRIERED_METHODS = frozenset({"eth_blockNumber", "eth_chainId", "eth_syncing"})


def _parse_nonneg_int(val: Any) -> Optional[int]:
    """Parse a non-negative integer from an int, 0x-hex string, or decimal string."""
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val if val >= 0 else None
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            n = int(s, 16) if s.startswith(("0x", "0X")) else int(s, 10)
        except ValueError:
            return None
        return n if n >= 0 else None
    return None


def _sleep_cancellable(
    seconds: float,
    deadline: float,
    check_cancelled: Optional[Callable[[], None]],
) -> None:
    """Sleep up to ``seconds`` (capped at ``deadline``) in cancel-checked slices."""
    total = max(0.0, seconds)
    slept = 0.0
    while slept < total:
        remaining_until_deadline = deadline - time.monotonic()
        if remaining_until_deadline <= 0:
            break
        slice_s = min(_RPC_SYNC_SLEEP_SLICE_SECONDS, total - slept, remaining_until_deadline)
        if slice_s <= 0:
            break
        time.sleep(slice_s)
        slept += slice_s
        if callable(check_cancelled):
            check_cancelled()


def wait_for_block(
    rpc: RpcClient,
    min_block: Optional[int],
    *,
    timeout: float = RPC_SYNC_TIMEOUT_SECONDS,
    interval: float = RPC_SYNC_POLL_INTERVAL_SECONDS,
    check_cancelled: Optional[Callable[[], None]] = None,
) -> Optional[int]:
    """Wait until ``rpc`` reports ``eth_blockNumber >= min_block``.

    When ``min_block`` is ``None``, returns immediately without querying the node.
    Raises ``ModuleError("core.rpc", "rpc_behind_wallet", ...)`` if the node does
    not catch up within ``timeout`` seconds.
    """
    if min_block is None:
        return None
    if isinstance(min_block, bool) or not isinstance(min_block, int) or min_block < 0:
        raise ModuleError(MODULE, "bad_block_number", f"min_block must be a non-negative int, got {min_block!r}")
    wait_timeout = max(0.0, float(timeout))
    wait_interval = max(0.0, float(interval))
    deadline = time.monotonic() + wait_timeout
    last_node_block: Optional[int] = None

    while True:
        if callable(check_cancelled):
            check_cancelled()
        raw_block = rpc.call("eth_blockNumber", [])
        node_block = _parse_nonneg_int(raw_block)
        if node_block is not None:
            last_node_block = node_block
            if node_block >= min_block:
                return node_block
        if time.monotonic() >= deadline:
            node_desc = str(last_node_block) if last_node_block is not None else "unknown"
            raise ModuleError(
                MODULE,
                "rpc_behind_wallet",
                (
                    f"The app's RPC node is behind your wallet (RPC node is at block {node_desc}, "
                    f"wallet reported block {min_block}) and did not catch up within {wait_timeout:g}s. "
                    "Choose another RPC node in Settings or use the same RPC node that your wallet uses."
                ),
                {
                    "rpc_block": last_node_block,
                    "wallet_block": min_block,
                    "timeout_seconds": wait_timeout,
                },
            )
        if wait_interval > 0:
            _sleep_cancellable(wait_interval, deadline, check_cancelled)


def next_tx_nonce(
    rpc: RpcClient,
    account: str,
    *,
    last_wallet_nonce: Optional[int] = None,
) -> int:
    """Return the next transaction nonce: max(app node pending nonce, last_wallet_nonce + 1)."""
    raw = rpc.call("eth_getTransactionCount", [account, "pending"])
    node_nonce = _parse_nonneg_int(raw)
    if node_nonce is None:
        raise ModuleError(
            MODULE,
            "bad_rpc_result",
            f"eth_getTransactionCount returned {raw!r}",
            {"account": account},
        )
    if (
        last_wallet_nonce is not None
        and not isinstance(last_wallet_nonce, bool)
        and isinstance(last_wallet_nonce, int)
        and last_wallet_nonce >= 0
    ):
        return max(node_nonce, last_wallet_nonce + 1)
    return node_nonce


class RpcClient(Protocol):
    def call(self, method: str, params: list[Any]) -> Any: ...


class SyncedRpcClient:
    """Per-run RPC wrapper that ensures reads never lag behind wallet-reported blocks.

    Once ``note_wallet_block(n)`` records a mined transaction block, every subsequent
    state or receipt RPC call waits until ``eth_blockNumber >= min_block`` before
    reading. When no minimum block has been recorded, calls pass straight through.
    """

    def __init__(
        self,
        inner: RpcClient,
        *,
        timeout: float = RPC_SYNC_TIMEOUT_SECONDS,
        interval: float = RPC_SYNC_POLL_INTERVAL_SECONDS,
        check_cancelled: Optional[Callable[[], None]] = None,
    ) -> None:
        self._inner = inner
        self.url = getattr(inner, "url", None)
        self.timeout = max(0.0, float(timeout))
        self.interval = max(0.0, float(interval))
        self.check_cancelled = check_cancelled
        self.min_block: Optional[int] = None
        self._synced_block: Optional[int] = None
        self.last_wallet_nonce: Optional[int] = None

    def note_wallet_block(self, block_number: Optional[int]) -> None:
        """Raise the per-run minimum block barrier if ``block_number`` is higher."""
        if isinstance(block_number, bool) or not isinstance(block_number, int) or block_number < 0:
            return
        if self.min_block is None or block_number > self.min_block:
            self.min_block = block_number

    def note_wallet_nonce(self, nonce: Optional[int]) -> None:
        """Record the highest transaction nonce reported by the wallet in this run."""
        if isinstance(nonce, bool) or not isinstance(nonce, int) or nonce < 0:
            return
        if self.last_wallet_nonce is None or nonce > self.last_wallet_nonce:
            self.last_wallet_nonce = nonce

    @contextlib.contextmanager
    def uncancellable(self):
        """Ignore the run's Stop while watching a transaction that is already broadcast."""
        saved = self.check_cancelled
        self.check_cancelled = None
        try:
            yield
        finally:
            self.check_cancelled = saved

    def invalidate_sync(self) -> None:
        """Force the next read to re-check ``eth_blockNumber`` against ``min_block``."""
        self._synced_block = None

    def wait_until_synced(
        self,
        *,
        force: bool = False,
        timeout: Optional[float] = None,
        interval: Optional[float] = None,
        check_cancelled: Optional[Callable[[], None]] = None,
    ) -> Optional[int]:
        """Wait until the underlying node reaches ``min_block`` (no-op if none set)."""
        if self.min_block is None:
            return None
        if not force and self._synced_block is not None and self._synced_block >= self.min_block:
            return self._synced_block
        reached = wait_for_block(
            self._inner,
            self.min_block,
            timeout=self.timeout if timeout is None else timeout,
            interval=self.interval if interval is None else interval,
            check_cancelled=check_cancelled if check_cancelled is not None else self.check_cancelled,
        )
        if reached is not None:
            self._synced_block = reached
        return reached

    def call(self, method: str, params: list[Any]) -> Any:
        if method not in _UNBARRIERED_METHODS and self.min_block is not None:
            self.wait_until_synced()
        return self._inner.call(method, params)

    def next_tx_nonce(self, account: str) -> int:
        """Return max(app node pending nonce, last_wallet_nonce + 1) after syncing."""
        return next_tx_nonce(self, account, last_wallet_nonce=self.last_wallet_nonce)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class HttpRpcClient:
    def __init__(self, url: str = DEFAULT_RPC_URL, timeout: float = 10.0):
        self.url, self.timeout = url, timeout

    def call(self, method: str, params: list[Any]) -> Any:
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
        req = urllib.request.Request(self.url, data=body, headers={"Content-Type": "application/json"})
        try:
            with transport.urlopen(req, timeout=self.timeout, purpose="RPC") as r:
                out = json.loads(r.read())
        except ModuleError as e:
            if e.code in ("tor_unavailable", "tor_blocked", "tor_impossible"):
                raise
            raise ModuleError(MODULE, "rpc_unreachable", f"{method} failed: {e}", {"url": self.url})
        except Exception as e:  # network, timeout, bad JSON
            raise ModuleError(MODULE, "rpc_unreachable", f"{method} failed: {e}", {"url": self.url})
        if "error" in out:
            raise ModuleError(MODULE, "rpc_error", str(out["error"].get("message", out["error"])),
                              {"method": method})
        return out.get("result")


class FakeRpc:
    """Test double. handler(method, params) -> result. Records calls."""

    def __init__(self, handler: Callable[[str, list[Any]], Any]):
        self.handler = handler
        self.calls: list[tuple[str, list[Any]]] = []

    def call(self, method: str, params: list[Any]) -> Any:
        self.calls.append((method, params))
        return self.handler(method, params)
