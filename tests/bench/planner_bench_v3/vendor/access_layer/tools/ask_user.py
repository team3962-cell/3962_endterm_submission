"""ask_user(question): ask the human a question through the UI callback in ToolContext.ask_user."""
from __future__ import annotations
from typing import Any

from ..core import ArgSpec, ToolContext, ToolResult, ToolSpec
from .base import TOOLS, Tool


class AskUserTool(Tool):
    spec = ToolSpec(
        name="ask_user", exec_class="read", output_trusted=True,
        description="Ask the user a question and return the answer.",
        args=[ArgSpec(name="question", accepted=["string"])],
    )

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.check_args(args)
        q = args["question"]
        if not isinstance(q, str) or not q.strip():
            raise self.error("bad_question", "question must be a non-empty string")
        ask = self.require(ctx.ask_user, "ask_user callback")
        answer = ask(q)
        if isinstance(answer, bool):
            normalized = "yes" if answer else "no"
        elif isinstance(answer, str):
            normalized = answer.strip().lower()
            if normalized not in ("yes", "no"):
                raise self.error("bad_answer", f"answer must be 'yes' or 'no', got {answer!r}")
        else:
            raise self.error("bad_answer", f"answer must be a bool or 'yes'/'no' string, got {type(answer).__name__}")
        return ToolResult(tool="ask_user", value=normalized, trusted=True, origins={"user"},
                          meta={"question": q})


TOOLS.register("ask_user")(AskUserTool())
