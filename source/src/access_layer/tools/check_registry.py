"""check_registry(name): look a name up in the user's local address book. Never leaves the machine."""
from __future__ import annotations
from typing import Any

from ..core import ArgSpec, ToolContext, ToolResult, ToolSpec
from ..core.abi import check_address
from .base import TOOLS, Tool


class CheckRegistryTool(Tool):
    spec = ToolSpec(
        name="check_registry", exec_class="read", output_trusted=True,
        description="Address-book lookup: name to address.",
        args=[ArgSpec(name="name", accepted=["name"])],
    )

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.check_args(args)
        name = args["name"]
        if not isinstance(name, str) or not name.strip():
            raise self.error("bad_name", f"name must be a non-empty string, got {name!r}")
        book = {k.strip().lower(): v for k, v in ctx.address_book.items()}
        addr = book.get(name.strip().lower())
        if addr is None:
            raise self.error("not_in_address_book", f"{name!r} is not in the address book")
        return ToolResult(tool="check_registry", value=check_address(addr, f"address book entry for {name!r}"),
                          trusted=True, origins={"address_book"}, meta={"name": name})


TOOLS.register("check_registry")(CheckRegistryTool())
