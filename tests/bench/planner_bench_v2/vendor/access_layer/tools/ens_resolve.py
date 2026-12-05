"""ens_resolve(ens): forward-resolve an ENS name through the on-chain registry. Output untrusted (7.4)."""
from __future__ import annotations
import re
from typing import Any

from ..core import ArgSpec, ToolContext, ToolResult, ToolSpec
from .base import TOOLS, Tool

ENS_REGISTRY = "0x00000000000C2E074eC69A0dFb2997BA6C7d2e1e"
SEL_RESOLVER = "0x0178b8bf"  # resolver(bytes32)
SEL_ADDR = "0x3b3b57de"      # addr(bytes32)
_LABEL = re.compile(r"^[a-z0-9-]+$")  # ASCII only: no homoglyph names until UTS-46 normalisation is added


def keccak256(data: bytes) -> bytes:
    from Crypto.Hash import keccak  # pycryptodome
    return keccak.new(digest_bits=256, data=data).digest()


def namehash(name: str) -> bytes:
    node = b"\x00" * 32
    for label in reversed(name.split(".")):
        node = keccak256(node + keccak256(label.encode("ascii")))
    return node


class EnsResolveTool(Tool):
    spec = ToolSpec(
        name="ens_resolve", exec_class="read", output_trusted=False,
        description="Resolve an ENS name to an address.",
        args=[ArgSpec(name="ens", accepted=["ens"])],
    )

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.check_args(args)
        rpc = self.require(ctx.rpc, "rpc")
        name = args["ens"]
        if not isinstance(name, str):
            raise self.error("bad_ens", f"ens name must be a string, got {name!r}")
        name = name.strip().lower()
        labels = name.split(".")
        if len(labels) < 2 or not all(_LABEL.match(x) for x in labels):
            raise self.error("bad_ens", f"{name!r} is not an ASCII ENS name (non-ASCII names are rejected)")
        node = namehash(name).hex()
        registry = ctx.config.get("ens_registry", ENS_REGISTRY)
        resolver_word = (rpc.call("eth_call", [{"to": registry, "data": SEL_RESOLVER + node}, "latest"]) or "0x")[2:]
        if len(resolver_word) < 64 or int(resolver_word[:64], 16) == 0:
            raise self.error("no_resolver", f"{name} has no resolver")
        resolver = "0x" + resolver_word[24:64]
        addr_word = (rpc.call("eth_call", [{"to": resolver, "data": SEL_ADDR + node}, "latest"]) or "0x")[2:]
        if len(addr_word) < 64 or int(addr_word[:64], 16) == 0:
            raise self.error("no_address", f"{name} does not resolve to an address")
        return ToolResult(tool="ens_resolve", value="0x" + addr_word[24:64], trusted=False, origins={"ens"},
                          meta={"ens": name, "resolver": resolver})


TOOLS.register("ens_resolve")(EnsResolveTool())
