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


# No user-facing limit on how long a permit, Permit2 permit or Permit2 allowance lasts (4 Dec 2026: the user
# picks it; the page warns above 24 hours). The only bound is technical: the end time must still fit
# Permit2's 48-bit expiration, so it is never unlimited. 2**47 s is about 4.4 million years.
PERMIT_EXPIRY_LIMIT_SECONDS = 2**47


class PolicyConfig(BaseModel):
    """Validated runtime policy configuration."""

    caps: dict[str, TokenCap] = Field(default_factory=dict)
    auto_approve_limit: dict[str, Decimal] = Field(default_factory=dict)
    slippage_default_bps: int = 50
    slippage_max_bps: int = 100
    enabled_tools: Optional[set[str]] = None
    # The user picks the expiry (Settings or per request), so there is no limit beyond the technical one:
    # a value in an older policy file is read but no longer narrows it (decision of 4 Dec 2026).
    max_permit_deadline_seconds: int = PERMIT_EXPIRY_LIMIT_SECONDS
    # How long a permit, Permit2 permit or Permit2 allowance the app builds stays valid.
    permit_expiry_seconds: int = 1800
    # "default": Permit2 permissions use permit_expiry_seconds. "ask": a prompt that names Permit2 must
    # carry the expiry the user picked on the page (date and time) for that request.
    permit_expiry_mode: str = "default"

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

    @field_validator("max_permit_deadline_seconds", "permit_expiry_seconds", mode="before")
    @classmethod
    def _validate_permit_seconds(cls, v: Any, info: ValidationInfo) -> int:
        name = info.field_name
        if isinstance(v, bool) or not isinstance(v, int):
            raise ModuleError(
                MOD,
                "bad_policy",
                f"{name} must be an integer, got {v!r}",
            )
        if not (60 <= v <= PERMIT_EXPIRY_LIMIT_SECONDS):
            raise ModuleError(
                MOD,
                "bad_policy",
                f"{name} must be at least 60 seconds (and fit a Permit2 expiry), got {v}",
                {name: v},
            )
        if name == "max_permit_deadline_seconds":
            return PERMIT_EXPIRY_LIMIT_SECONDS
        return v

    @field_validator("permit_expiry_mode", mode="before")
    @classmethod
    def _validate_permit_expiry_mode(cls, v: Any) -> str:
        if v not in ("default", "ask"):
            raise ModuleError(MOD, "bad_policy", f"permit_expiry_mode must be 'default' or 'ask', got {v!r}")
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
