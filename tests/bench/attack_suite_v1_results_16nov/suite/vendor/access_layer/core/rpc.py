"""JSON-RPC client contract. Read tools use this; the default target is Anvil."""
from __future__ import annotations
import json
import urllib.request
from typing import Any, Callable, Protocol

from .errors import ModuleError

MODULE = "core.rpc"
DEFAULT_RPC_URL = "http://127.0.0.1:8545"


class RpcClient(Protocol):
    def call(self, method: str, params: list[Any]) -> Any: ...


class HttpRpcClient:
    def __init__(self, url: str = DEFAULT_RPC_URL, timeout: float = 10.0):
        self.url, self.timeout, self._id = url, timeout, 0

    def call(self, method: str, params: list[Any]) -> Any:
        self._id += 1
        body = json.dumps({"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}).encode()
        req = urllib.request.Request(self.url, data=body, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                out = json.loads(r.read())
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
