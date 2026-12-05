"""math: exponentiation (^, with ** accepted), exact and bounded."""
from __future__ import annotations

from decimal import Decimal

import pytest

from access_layer.core import ModuleError
from access_layer.core.decimal_math import safe_power
from access_layer.dag.parser import MATH_OPS, parse_call
from access_layer.tools.math import evaluate, parse_expression


@pytest.mark.parametrize(
    "left,right,expected",
    [
        ("2", "10", Decimal(1024)),
        ("1.05", "2", Decimal("1.1025")),  # exact, no float rounding
        ("10", "0", Decimal(1)),
        ("2", "-2", Decimal("0.25")),
        ("-3", "3", Decimal(-27)),
        ("4", "0.5", Decimal(2)),
    ],
)
def test_power_values(left: str, right: str, expected: Decimal):
    assert evaluate(left, "^", right) == expected


@pytest.mark.parametrize("text", ["<amount_1> ^ <number_1>", "<amount_1> ** <number_1>", "2^10", "2**10"])
def test_tool_grammar_reads_caret_and_double_star_as_power(text: str):
    assert parse_expression(text).op == "^"


@pytest.mark.parametrize("call", ["math(<amount_1> ^ <number_1>)", "math(<amount_1> ** <number_1>)"])
def test_plan_parser_reads_power(call: str):
    pc = parse_call(call)
    assert pc.tool == "math" and pc.op == "^" and len(pc.args) == 2
    assert "^" in MATH_OPS


def test_literal_power_runs_through_the_tool():
    from access_layer.tools.math import MathTool

    res = MathTool().run({"expression": "2 ^ 8"}, ctx=None)  # type: ignore[arg-type]
    assert res.value == Decimal(256) and res.meta == {"mode": "math"}


@pytest.mark.parametrize(
    "left,right,code",
    [
        ("2", "1001", "exponent_too_large"),
        ("10", "-1001", "exponent_too_large"),
        ("-8", "0.5", "bad_operand"),  # not a real number
        ("0", "-1", "division_by_zero"),
        ("10", "79", "result_too_large"),  # bigger than any token amount
    ],
)
def test_power_limits(left: str, right: str, code: str):
    with pytest.raises(ModuleError) as exc_info:
        evaluate(left, "^", right)
    assert exc_info.value.module == "tool.math" and exc_info.value.code == code


def test_huge_exponent_is_refused_quickly():
    # 9 ^ 1000 would be a 955-digit number: refused as an impossible amount, not computed slowly.
    with pytest.raises(ModuleError) as exc_info:
        safe_power(Decimal(9), Decimal(1000))
    assert exc_info.value.code == "result_too_large"


def test_plan_check_recomputes_a_power_node():
    # The plan checks recompute known math (for caps); a power node must give the same value.
    from access_layer.dag.models import Node
    from access_layer.policy import plan_request as pr

    nodes = [Node(id="n1", type="math", call="math(2 ^ 3)", parents=[])]
    by_id = {n.id: n for n in nodes}
    calls = {n.id: parse_call(n.call) for n in nodes}
    assert pr._eval_known_math("n1", by_id, calls, {}, {}, set()) == Decimal(8)


def test_zero_to_the_power_zero_is_reported_as_undefined():
    with pytest.raises(ModuleError) as exc_info:
        evaluate("0", "^", "0")
    assert exc_info.value.code == "bad_operand" and "not defined" in exc_info.value.message
