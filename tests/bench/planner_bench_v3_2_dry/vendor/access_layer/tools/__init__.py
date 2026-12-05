"""Tool modules. Every module in this package is imported so it can register itself in TOOLS."""
import importlib
import pkgutil

from .base import (
    PERMIT_DEADLINE_SECONDS,
    TOOLS,
    CalculatedDecimal,
    Tool,
    is_calculated_amount,
    round_down_amount,
)

for _m in pkgutil.iter_modules(__path__):
    if _m.name != "base":
        importlib.import_module(f"{__name__}.{_m.name}")

__all__ = [
    "TOOLS",
    "Tool",
    "PERMIT_DEADLINE_SECONDS",
    "CalculatedDecimal",
    "is_calculated_amount",
    "round_down_amount",
]
