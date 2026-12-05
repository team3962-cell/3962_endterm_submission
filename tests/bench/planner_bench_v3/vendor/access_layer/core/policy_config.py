"""Policy configuration models.

Purpose:
    Typed configuration for token caps, session auto-approve limits, slippage bounds,
    enabled tool allow-lists, and permit deadline upper bound. No policy enforcement logic lives here.

Inputs / Outputs:
    - TokenCap(per_request, per_recipient): positive finite Decimal limits per token.
    - PolicyConfig(...): validated policy configuration with upper-cased token symbols.

Failure codes:
    - ModuleError("core.policy_config", "bad_policy", ...): invalid symbols, non-finite
      or non-positive Decimals, invalid slippage or permit deadline bounds/types, or malformed containers.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Optional

from pydantic import BaseModel, Field, ValidationError, ValidationInfo, field_validator, model_validator

from .errors import ModuleError

MOD = "core.policy_config"


def _check_positive_decimal(v: Any, field_name: str) -> Decimal:
    if isinstance(v, bool) or v is None or not isinstance(v, (int, float, str, Decimal)):
        raise ModuleError(MOD, "bad_policy", f"{field_name} must be a finite positive decimal, got {v!r}")
    try:
        d = v if isinstance(v, Decimal) else Decimal(str(v))
    except (InvalidOperation, ValueError):
        raise ModuleError(MOD, "bad_policy", f"{field_name} is not a valid decimal: {v!r}")
    if not d.is_finite() or d <= 0:
        raise ModuleError(MOD, "bad_policy", f"{field_name} must be finite and > 0, got {v!r}")
    return d


def _norm_symbol(sym: Any) -> str:
    if not isinstance(sym, str) or not sym.strip():
        raise ModuleError(MOD, "bad_policy", f"token symbol must be a non-empty string, got {sym!r}")
    return sym.strip().upper()


class TokenCap(BaseModel):
    """Per-request and per-recipient human-unit token caps."""

    per_request: Decimal
    per_recipient: Decimal

    @field_validator("per_request", "per_recipient", mode="before")
    @classmethod
    def _validate_positive_decimal(cls, v: Any, info: ValidationInfo) -> Decimal:
        return _check_positive_decimal(v, info.field_name or "cap")


class PolicyConfig(BaseModel):
    """Validated runtime policy configuration."""

    caps: dict[str, TokenCap] = Field(default_factory=dict)
    auto_approve_limit: dict[str, Decimal] = Field(default_factory=dict)
    slippage_default_bps: int = 50
    slippage_max_bps: int = 100
    enabled_tools: Optional[set[str]] = None
    max_permit_deadline_seconds: int = 86400

    @field_validator("caps", mode="before")
    @classmethod
    def _validate_caps(cls, v: Any) -> dict[str, TokenCap]:
        if not isinstance(v, dict):
            raise ModuleError(MOD, "bad_policy", f"caps must be a dict, got {type(v).__name__}")
        out: dict[str, TokenCap] = {}
        for k, val in v.items():
            sym = _norm_symbol(k)
            if sym in out:
                raise ModuleError(MOD, "bad_policy", f"duplicate token symbol in caps: {sym!r}")
            if isinstance(val, TokenCap):
                out[sym] = val
            elif isinstance(val, dict):
                try:
                    out[sym] = TokenCap.model_validate(val)
                except ValidationError as e:
                    raise ModuleError(MOD, "bad_policy", f"invalid TokenCap for {sym!r}: {e}") from e
            else:
                raise ModuleError(
                    MOD,
                    "bad_policy",
                    f"caps[{sym!r}] must be a TokenCap or dict, got {type(val).__name__}",
                )
        return out

    @field_validator("auto_approve_limit", mode="before")
    @classmethod
    def _validate_auto_approve_limit(cls, v: Any) -> dict[str, Decimal]:
        if not isinstance(v, dict):
            raise ModuleError(MOD, "bad_policy", f"auto_approve_limit must be a dict, got {type(v).__name__}")
        out: dict[str, Decimal] = {}
        for k, val in v.items():
            sym = _norm_symbol(k)
            if sym in out:
                raise ModuleError(MOD, "bad_policy", f"duplicate token symbol in auto_approve_limit: {sym!r}")
            out[sym] = _check_positive_decimal(val, f"auto_approve_limit[{sym!r}]")
        return out

    @field_validator("slippage_default_bps", "slippage_max_bps", mode="before")
    @classmethod
    def _validate_bps_int(cls, v: Any, info: ValidationInfo) -> int:
        if isinstance(v, bool) or not isinstance(v, int):
            raise ModuleError(MOD, "bad_policy", f"{info.field_name} must be an integer, got {v!r}")
        return v

    @field_validator("max_permit_deadline_seconds", mode="before")
    @classmethod
    def _validate_max_permit_deadline_seconds(cls, v: Any) -> int:
        if isinstance(v, bool) or not isinstance(v, int):
            raise ModuleError(
                MOD,
                "bad_policy",
                f"max_permit_deadline_seconds must be an integer, got {v!r}",
            )
        if not (60 <= v <= 31536000):
            raise ModuleError(
                MOD,
                "bad_policy",
                f"max_permit_deadline_seconds must be between 60 and 31536000, got {v}",
                {"max_permit_deadline_seconds": v},
            )
        return v

    @field_validator("enabled_tools", mode="before")
    @classmethod
    def _validate_enabled_tools(cls, v: Any) -> Optional[set[str]]:
        if v is None:
            return None
        if isinstance(v, (str, bytes)) or not isinstance(v, (set, frozenset, list, tuple)):
            raise ModuleError(
                MOD,
                "bad_policy",
                f"enabled_tools must be a set of tool names or None, got {type(v).__name__}",
            )
        out: set[str] = set()
        for item in v:
            if not isinstance(item, str) or not item.strip():
                raise ModuleError(
                    MOD,
                    "bad_policy",
                    f"enabled_tools entries must be non-empty strings, got {item!r}",
                )
            out.add(item)
        return out

    @model_validator(mode="after")
    def _validate_slippage_bounds(self) -> PolicyConfig:
        if not (0 <= self.slippage_default_bps <= self.slippage_max_bps < 10000):
            raise ModuleError(
                MOD,
                "bad_policy",
                "slippage must satisfy 0 <= slippage_default_bps <= slippage_max_bps < 10000",
                {
                    "slippage_default_bps": self.slippage_default_bps,
                    "slippage_max_bps": self.slippage_max_bps,
                },
            )
        return self
