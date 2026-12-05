"""Provenance and trust tracking for resolved DAG values.

Purpose:
    Represent resolved argument values alongside their origin sets and trust flags,
    propagate trust across tool outputs, and format human-readable source labels.

Inputs / Outputs:
    - Value(value, origins, trusted, meta={}): immutable resolved value with provenance and optional metadata.
    - from_dict_entry(entry) -> Value
    - from_literal(x) -> Value   (origins {"planner"}; "planner" never changes the label of a mixed value)
    - from_tool_result(result, spec, inputs) -> Value
    - source_label(v) -> str

Failure codes:
    - ModuleError("policy.trust", "bad_origin", ...): unknown, empty, or malformed origins.
    - ModuleError("policy.trust", "bad_entry", ...): invalid Dict entry object.
    - ModuleError("policy.trust", "bad_result", ...): invalid ToolResult object.
    - ModuleError("policy.trust", "bad_spec", ...): invalid ToolSpec object.
    - ModuleError("policy.trust", "bad_input", ...): non-Value item in inputs.
    - ModuleError("policy.trust", "bad_value", ...): non-Value passed to source_label.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from ..core import ALLOWED_ORIGINS, ModuleError, ToolSpec
from ..tools.base import CalculatedDecimal, is_calculated_amount

MODULE = "policy.trust"
_TRUSTED_ORIGINS = frozenset({"user", "paste", "address_book"})
PLANNER = "planner"
_ORIGIN_ORDER = ("user", "paste", "address_book", "doc", "web", "ens", "chain")
_ORIGIN_LABELS = {
    "user": "typed by you",
    "paste": "pasted by you",
    "address_book": "from your address book",
    "doc": "from document",
    "web": "from a web page",
    "ens": "from an ENS lookup",
    "chain": "read from the chain",
}


@dataclass(frozen=True)
class Value:
    """A resolved argument value with its provenance and optional metadata."""

    value: Any
    origins: frozenset[str]
    trusted: bool
    meta: dict[str, Any] = field(default_factory=dict)


def _validate_origins(raw: Any) -> frozenset[str]:
    if isinstance(raw, (str, bytes)) or not isinstance(raw, (set, frozenset, list, tuple)):
        raise ModuleError(MODULE, "bad_origin", f"origins must be a collection of strings, got {raw!r}")
    out: set[str] = set()
    for item in raw:
        if not isinstance(item, str) or item not in ALLOWED_ORIGINS:
            raise ModuleError(
                MODULE,
                "bad_origin",
                f"unknown origin {item!r}",
                {"origin": item, "allowed": sorted(ALLOWED_ORIGINS)},
            )
        out.add(item)
    return frozenset(out)


def from_dict_entry(entry: Any) -> Value:
    """Build a Value from a Dict entry; trusted iff origins contain 'user' or 'address_book'."""
    if isinstance(entry, dict) and "value" in entry and "origins" in entry:
        val = entry["value"]
        raw_origins = entry["origins"]
        raw_meta = entry.get("meta")
    elif hasattr(entry, "value") and hasattr(entry, "origins"):
        val = entry.value
        raw_origins = entry.origins
        raw_meta = getattr(entry, "meta", None)
    else:
        raise ModuleError(MODULE, "bad_entry", f"expected Dict entry with value and origins, got {entry!r}")

    origins = _validate_origins(raw_origins)
    if not origins:
        raise ModuleError(MODULE, "bad_origin", "Dict entry origins must not be empty")
    if PLANNER in origins:
        raise ModuleError(MODULE, "bad_origin", "a Dict entry cannot have the origin 'planner'")
    meta = dict(raw_meta) if isinstance(raw_meta, dict) else {}
    return Value(value=val, origins=origins, trusted=bool(origins & _TRUSTED_ORIGINS), meta=meta)


def from_literal(x: Any) -> Value:
    """Build a Value from an inline literal written by the planner: origin {'planner'}, trusted flag True."""
    return Value(value=x, origins=frozenset({PLANNER}), trusted=True)


def from_tool_result(result: Any, spec: ToolSpec, inputs: list[Value]) -> Value:
    """Propagate origins and trust from a tool result, its spec, and its input Values."""
    if not hasattr(result, "value") or not hasattr(result, "origins"):
        raise ModuleError(MODULE, "bad_result", f"expected ToolResult with value and origins, got {result!r}")
    if not hasattr(spec, "output_trusted"):
        raise ModuleError(MODULE, "bad_spec", f"expected ToolSpec with output_trusted, got {spec!r}")
    for i, inp in enumerate(inputs):
        if not isinstance(inp, Value):
            raise ModuleError(MODULE, "bad_input", f"input[{i}] must be a Value, got {type(inp).__name__}")

    result_origins = _validate_origins(result.origins)
    origins = result_origins.union(*(inp.origins for inp in inputs))
    trusted = bool(spec.output_trusted) and all(inp.trusted for inp in inputs)
    raw_meta = getattr(result, "meta", None)
    meta = dict(raw_meta) if isinstance(raw_meta, dict) else {}
    if any(inp.meta.get("read_from_image") for inp in inputs):
        meta["read_from_image"] = True
    val = result.value
    if getattr(spec, "name", None) == "math" and not isinstance(val, bool) and isinstance(val, Decimal):
        if not is_calculated_amount(val):
            val = CalculatedDecimal(val)
        meta["calculated"] = True
    return Value(value=val, origins=origins, trusted=trusted, meta=meta)


def source_label(v: Value) -> str:
    """Format a Value's origins as a fixed-order phrase for the approval UI."""
    if not isinstance(v, Value):
        raise ModuleError(MODULE, "bad_value", f"expected Value, got {type(v).__name__}")
    origins = _validate_origins(v.origins) - {PLANNER}
    if not origins:
        if v.trusted:
            # Written by the app itself, e.g. a known contract name like 'uniswap' (FL-069).
            return "built into the app"
        raise ModuleError(MODULE, "bad_origin", "untrusted value has no origin")
    parts = [_ORIGIN_LABELS[o] for o in _ORIGIN_ORDER if o in origins]
    if v.meta.get("read_from_image"):
        parts.append("read from an image by OCR: check it against the document")
    return ", ".join(parts)
