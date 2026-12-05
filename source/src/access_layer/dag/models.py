"""DAG data models (addendum 6.1, 7.2).

Purpose:
    Pydantic data models for DAG nodes, parsed call arguments, and Dict entries with provenance.

Inputs / Outputs:
    - Node, Arg, ParsedCall, DictEntry, node_num.

Failure codes:
    - ModuleError("dag.models", "bad_origin", ...): unknown, empty, or conflicting origin values in DictEntry.
"""
from __future__ import annotations
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, StrictBool, field_validator, model_validator

from ..core import ALLOWED_ORIGINS, ModuleError

MOD = "dag.models"
_TRUSTED_ORIGINS = frozenset({"user", "paste", "address_book"})


class Node(BaseModel):
    id: str
    type: Literal["tool", "math", "cond"]
    call: str
    parents: list[str] = Field(default_factory=list)
    show: Optional[StrictBool] = None


class Arg(BaseModel):
    kind: Literal["placeholder", "output", "string", "literal", "expression"]
    raw: str                      # token text; for strings the unquoted content
    ptype: Optional[str] = None   # placeholder type ("currency", ...) or "output"
    index: Optional[int] = None   # placeholder / output index


class ParsedCall(BaseModel):
    tool: str
    args: list[Arg] = Field(default_factory=list)
    op: Optional[str] = None      # math only: operator, None for a single operand


class DictEntry(BaseModel):
    placeholder: str              # e.g. "<currency_1>"
    value: Any
    origins: set[str] = Field(default_factory=lambda: {"user"})
    meta: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _accept_legacy_origin(cls, data: Any) -> Any:
        if isinstance(data, dict) and "origin" in data:
            data = dict(data)
            legacy = data.pop("origin")
            if "origins" in data:
                raise ModuleError(MOD, "bad_origin", "cannot pass both 'origin' and 'origins'")
            if not isinstance(legacy, str):
                raise ModuleError(MOD, "bad_origin", f"origin must be a string, got {legacy!r}")
            data["origins"] = {legacy}
        return data

    @field_validator("origins", mode="before")
    @classmethod
    def _validate_origins(cls, v: Any) -> set[str]:
        if isinstance(v, (str, bytes)) or not isinstance(v, (set, frozenset, list, tuple)):
            raise ModuleError(MOD, "bad_origin", f"origins must be a set of origin names, got {v!r}")
        out: set[str] = set()
        for item in v:
            if not isinstance(item, str) or item not in ALLOWED_ORIGINS:
                raise ModuleError(
                    MOD,
                    "bad_origin",
                    f"unknown origin {item!r}",
                    {"origin": item, "allowed": sorted(ALLOWED_ORIGINS)},
                )
            if item == "planner":
                raise ModuleError(MOD, "bad_origin", "a Dict entry cannot have the origin 'planner'")
            out.add(item)
        if not out:
            raise ModuleError(MOD, "bad_origin", "origins must not be empty")
        return out

    @property
    def trusted(self) -> bool:
        return bool(self.origins & _TRUSTED_ORIGINS)


def node_num(node_id: str) -> int:
    return int(node_id[1:])
