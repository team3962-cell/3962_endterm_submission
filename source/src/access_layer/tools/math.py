"""math(expression): one operator, two operands (or one operand alone). Addendum 6.4.

A real parser, never eval. Two modes:
  type: math -> + - * / ^      returns Decimal (^ is power; "**" is accepted and read as ^)
  type: cond -> > >= < <= == != returns bool

parse_expression() gives the raw operand tokens so the executor can substitute each operand on its own
(7.2); run() then receives real values: {"left": v, "op": op | None, "right": v | None}.
"""
from __future__ import annotations
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

from pydantic import BaseModel

from ..core import ArgSpec, ModuleError, ToolContext, ToolResult, ToolSpec
from ..core.decimal_math import safe_power
from .base import TOOLS, Tool

MODULE = "tool.math"
MATH_OPS = ("+", "-", "*", "/", "^")
COND_OPS = (">=", "<=", "==", "!=", ">", "<")
COMPLEMENT = {">": "<=", "<=": ">", ">=": "<", "<": ">=", "==": "!=", "!=": "=="}

_OPERAND = r"(<[a-z_]+_[0-9]+>|[0-9]+(?:\.[0-9]+)?|'[A-Za-z0-9 _-]*')"
_OP = r"(>=|<=|==|!=|>|<|\*\*|\^|\+|-|\*|/)"
_EXPR = re.compile(rf"^\s*{_OPERAND}\s*(?:{_OP}\s*{_OPERAND}\s*)?$")


class MathExpr(BaseModel):
    left: str
    op: Optional[str] = None
    right: Optional[str] = None


def parse_expression(expr: str) -> MathExpr:
    """Strict grammar: operand [op operand]. Operand = <placeholder_i> | <output_k> | number | 'string'."""
    if not isinstance(expr, str):
        raise ModuleError(MODULE, "parse_error", f"expression must be a string, got {type(expr).__name__}")
    m = _EXPR.match(expr)
    if not m:
        raise ModuleError(MODULE, "parse_error", f"not `operand [op operand]`: {expr!r}")
    op = "^" if m.group(2) == "**" else m.group(2)
    return MathExpr(left=m.group(1), op=op, right=m.group(3))


def _num(v: Any, side: str) -> Decimal:
    if isinstance(v, bool) or v is None:
        raise ModuleError(MODULE, "bad_operand", f"{side} operand is not a number: {v!r}")
    try:
        d = Decimal(str(v).strip())
    except (InvalidOperation, ValueError):
        raise ModuleError(MODULE, "bad_operand", f"{side} operand is not a number: {v!r}")
    if not d.is_finite():
        raise ModuleError(MODULE, "bad_operand", f"{side} operand is not finite: {v!r}")
    return d


def _unquote(v: Any) -> Any:
    if isinstance(v, str) and len(v) >= 2 and v[0] == v[-1] == "'":
        return v[1:-1]
    return v


def evaluate(left: Any, op: Optional[str], right: Any = None) -> Any:
    left, right = _unquote(left), _unquote(right)
    if op is None:
        if right is not None:
            raise ModuleError(MODULE, "bad_arguments", "right operand given without an operator")
        return _num(left, "left")
    if op in MATH_OPS:
        a, b = _num(left, "left"), _num(right, "right")
        if op == "+":
            return a + b
        if op == "-":
            return a - b
        if op == "*":
            return a * b
        if op == "^":
            # Bounded exact power (core/decimal_math.py): no huge exponents or impossible amounts.
            return safe_power(a, b, module=MODULE)
        if b == 0:
            raise ModuleError(MODULE, "division_by_zero", "division by zero")
        return a / b
    if op in COND_OPS:
        try:
            a, b = _num(left, "left"), _num(right, "right")
        except ModuleError:
            # strings ('yes' / 'no') compare for equality only
            if op not in ("==", "!=") or not isinstance(left, str) or not isinstance(right, str):
                raise
            a, b = left.strip().lower(), right.strip().lower()
        return {">": a > b, ">=": a >= b, "<": a < b, "<=": a <= b, "==": a == b, "!=": a != b}[op] \
            if not isinstance(a, str) else {"==": a == b, "!=": a != b}[op]
    raise ModuleError(MODULE, "unknown_operator", f"operator {op!r} is not in the grammar")


class MathTool(Tool):
    spec = ToolSpec(
        name="math", exec_class="compute", output_trusted=True,  # executor lowers trust to the least trusted operand
        description="One arithmetic (+ - * / ^) or comparison operation.",
        args=[ArgSpec(name="expression",
                      accepted=["amount", "number", "literal", "output:get_bal", "output:get_exchange_Rate",
                                "output:math", "output:ask_user", "output:websearch:yes_no",
                                "output:websearch:amount", "output:doc_search:amount", "output:doc_search:yes_no",
                                "output:allowance", "output:get_permit2_allowance", "output:get_permit2_expiry_time"])],
    )

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        if "expression" in args and len(args) == 1:  # literal-only expression, nothing to substitute
            e = parse_expression(args["expression"])
            if e.left.startswith("<") or (e.right or "").startswith("<"):
                raise self.error("unresolved_operand", "expression still contains placeholders; substitute first")
            args = {"left": e.left, "op": e.op, "right": e.right}
        if not set(args) <= {"left", "op", "right"} or "left" not in args:
            raise self.error("bad_arguments", f"expected left/op/right, got {sorted(args)}")
        op = args.get("op")
        value = evaluate(args["left"], op, args.get("right"))
        return ToolResult(tool="math", value=value, trusted=True,
                          meta={"mode": "cond" if op in COND_OPS else "math"})


TOOLS.register("math")(MathTool())
