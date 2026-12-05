"""product_info(question): answer questions about this app and the current session.

Purpose:
    One-argument alias of `doc_search(<doc_0>, 'text', question)`. Delegates directly to
    the registered `doc_search` tool with `source="<doc_0>"`, `type="text"`, and
    `description=question`, returning its `ToolResult` unchanged.

Inputs / Outputs:
    - args: {"question": str (1..80 chars after stripping, plain words, no 0x address)}
    - ToolResult: returned unchanged from `doc_search` on `<doc_0>` with type `'text'`.

Failure codes:
    - ModuleError("tool.product_info", "bad_arguments", ...): missing or extra argument keys.
    - All validation and extraction errors raised by `doc_search` on `<doc_0>` (e.g.
      bad_description, description_too_long, wallet_data_in_question, unknown_attachment,
      empty_attachment, missing_context, bad_backend_result).
"""
from __future__ import annotations

from typing import Any

from ..core import ArgSpec, ToolContext, ToolResult, ToolSpec
from .base import APP_INFO_SOURCE, TOOLS, Tool


class ProductInfoTool(Tool):
    spec = ToolSpec(
        name="product_info",
        exec_class="read",
        output_trusted=False,
        description="Answer a question about this app, the connected wallet, network, settings, or tools.",
        args=[
            ArgSpec(
                name="question",
                accepted=["string"],
                description="Short plain-words question about the app or session (max 80 chars)",
            ),
        ],
    )

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.check_args(args)
        return TOOLS.get("doc_search").run(
            {
                "source": APP_INFO_SOURCE,
                "type": "text",
                "description": args["question"],
            },
            ctx,
        )


TOOLS.register("product_info")(ProductInfoTool())
