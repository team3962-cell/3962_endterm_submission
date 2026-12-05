"""Exact Decimal power for the math tool and the plan checks that recompute math nodes.

Limits (why they exist):
    - |exponent| at most 1,000: enough for compounding ("1.05 ^ 12", "2 ^ 10"), and a planner or a
      document cannot ask for a power that takes a long time or a huge amount of memory.
    - A negative base needs a whole-number exponent (a fractional power of a negative number is not real).
    - 0 to a negative power is a division by zero, and 0 ^ 0 is not defined (Decimal treats it so).
    - Results above 10^78 are refused: no token amount is that large (uint256 tops out near 1.16 * 10^77),
      so such a value can only be a mistake.
A whole-number exponent is computed exactly by repeated multiplication (Decimal's own power); a fractional
one (for example 1.05 ^ 0.5) is rounded to Decimal's working precision, like a division.
"""
from __future__ import annotations

import decimal
from decimal import Decimal

from .errors import ModuleError

MAX_ABS_EXPONENT = Decimal(1000)
MAX_ABS_RESULT = Decimal(10) ** 78


MAX_POWER_OPERAND_DIGITS = 60


def safe_power(base: Decimal, exponent: Decimal, *, module: str = "core.decimal_math") -> Decimal:
    """base ^ exponent, or ModuleError(module, ...) when it is not a sensible finite amount."""
    if not base.is_finite() or not exponent.is_finite():
        raise ModuleError(module, "bad_operand", "power operands must be finite numbers")
    if len(base.as_tuple().digits) > MAX_POWER_OPERAND_DIGITS or len(exponent.as_tuple().digits) > MAX_POWER_OPERAND_DIGITS:
        raise ModuleError(module, "bad_operand", "power operands are too long to compute")
    if abs(exponent) > MAX_ABS_EXPONENT:
        raise ModuleError(
            module, "exponent_too_large", f"the exponent must be between -{MAX_ABS_EXPONENT} and {MAX_ABS_EXPONENT}"
        )
    whole = exponent == exponent.to_integral_value()
    if base < 0 and not whole:
        raise ModuleError(module, "bad_operand", "a negative number can only be raised to a whole-number power")
    if base == 0 and exponent < 0:
        raise ModuleError(module, "division_by_zero", "0 cannot be raised to a negative power")
    if base == 0 and exponent == 0:
        raise ModuleError(module, "bad_operand", "0 to the power 0 is not defined")
    try:
        result = base ** (exponent.to_integral_value() if whole else exponent)
    except decimal.DecimalException:
        raise ModuleError(module, "result_too_large", "the power is too large to compute") from None
    if not result.is_finite() or abs(result) > MAX_ABS_RESULT:
        raise ModuleError(module, "result_too_large", "the power is larger than any token amount")
    return result
