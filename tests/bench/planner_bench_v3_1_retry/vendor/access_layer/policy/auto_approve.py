"""Session auto-approval eligibility and cumulative limit tracking.

Purpose:
    Decide whether a signing step may skip the in-app approval prompt (wallet prompt
    still appears) and track cumulative auto-approved session totals per token.

Inputs / Outputs:
    - AutoApprover(policy): holds cumulative session totals per token.
    - eligible(tool_name, args, symbol, amount) -> tuple[bool, str]
    - commit(symbol, amount) -> None

Failure codes:
    - ModuleError("policy.auto_approve", "no_limit_set", ...): commit called for unconfigured token.
    - ModuleError("policy.auto_approve", "bad_amount", ...): invalid/non-positive amount on commit.
    - ModuleError("policy.auto_approve", "over_auto_approve_limit", ...): commit would exceed limit.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from ..core import ModuleError, PolicyConfig
from ..core.tokens import format_amount
from .trust import Value

MODULE = "policy.auto_approve"
_ALLOWED_ORIGINS = frozenset({"user", "paste", "address_book", "chain"})
_UNTRUSTED_ORIGINS = frozenset({"doc", "web", "ens"})
_AUTO_APPROVE_TOOLS = frozenset(
    {
        "send",
        "swap",
        "swap_and_send",
        "approve",
        "revoke_allowance",
        "reset_allowance",
        "transferfrom",
        "permit",
        "approve_permit2",
        "sign_permit2_permit",
    }
)
_CHECKED_TRUST_ARGS: dict[str, tuple[str, ...]] = {
    "send": ("to", "amount"),
    "swap": ("amount",),
    "swap_and_send": ("to_address", "amount"),
    "approve": ("spender", "amount"),
    "revoke_allowance": ("spender",),
    "reset_allowance": ("spender",),
    "transferfrom": ("from", "to", "amount"),
    "permit": ("spender", "amount"),
    "approve_permit2": ("amount",),
    "sign_permit2_permit": ("spender", "amount"),
}


def _parse_non_negative_decimal(amount: Any) -> Decimal | None:
    if isinstance(amount, (bool, float)) or amount is None or not isinstance(amount, (Decimal, int, str)):
        return None
    try:
        d = amount if isinstance(amount, Decimal) else Decimal(str(amount))
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite() or d < 0:
        return None
    return d


def _check_arg_origins(arg_name: str, val: Any, *, strict: bool) -> str | None:
    if not isinstance(val, Value):
        return f"argument {arg_name!r} is not a Value"
    origins = val.origins
    if "ens" in origins:
        return f"{arg_name} has an ENS-resolved address"
    doc_web = sorted(origins & frozenset({"doc", "web"}))
    if doc_web:
        return f"{arg_name} has an untrusted origin ({', '.join(doc_web)})"
    if not strict:
        return None
    non_planner = origins - {"planner"}
    if not non_planner:
        return f"{arg_name} has a planner-only origin"
    if not non_planner.issubset(_ALLOWED_ORIGINS):
        bad = sorted(non_planner - _ALLOWED_ORIGINS)
        return f"{arg_name} has an unallowed origin ({', '.join(bad)})"
    return None


class AutoApprover:
    """Tracks cumulative session auto-approved amounts per token and checks eligibility."""

    def __init__(self, policy: PolicyConfig):
        self._policy = policy
        self._session_totals: dict[str, Decimal] = {}

    def eligible(
        self,
        tool_name: str,
        args: dict[str, Value],
        symbol: str,
        amount: Decimal,
        *,
        branch_causes: Any = None,
    ) -> tuple[bool, str]:
        """Return (True, '') iff all auto-approval rules hold; else (False, failed_rule)."""
        if branch_causes:
            return (
                False,
                "rule 6 failed: step runs inside a branch conditioned on document or web output",
            )
        if tool_name not in _AUTO_APPROVE_TOOLS:
            return False, f"rule 1 failed: tool {tool_name!r} is not eligible for no-click signing"

        strict_args = set(_CHECKED_TRUST_ARGS[tool_name])
        for arg_name, val in args.items():
            err = _check_arg_origins(arg_name, val, strict=(arg_name in strict_args))
            if err is not None:
                return False, err

        if not isinstance(symbol, str) or not symbol.strip():
            return False, "rule 4 failed: invalid token symbol"
        sym = symbol.strip().upper()
        limit = self._policy.auto_approve_limit.get(sym)
        if limit is None:
            return False, f"no no-click limit set for {sym}"

        amt = _parse_non_negative_decimal(amount)
        if amt is None:
            return False, "rule 5 failed: amount must be a finite non-negative Decimal"
        sent_so_far = self._session_totals.get(sym, Decimal(0))
        new_total = sent_so_far + amt
        if new_total > limit:
            over_by = new_total - limit
            return False, (
                f"Over your no-click limit: limit {format_amount(limit)} {sym}, "
                f"already sent this session {format_amount(sent_so_far)}, "
                f"this step {format_amount(amt)}, over by {format_amount(over_by)}."
            )

        return True, ""

    def commit(self, symbol: str, amount: Decimal) -> None:
        """Record an auto-approved step in the session total."""
        if not isinstance(symbol, str) or not symbol.strip():
            raise ModuleError(MODULE, "no_limit_set", f"invalid token symbol {symbol!r}")
        sym = symbol.strip().upper()
        limit = self._policy.auto_approve_limit.get(sym)
        if limit is None:
            raise ModuleError(MODULE, "no_limit_set", f"no auto-approve limit set for {sym}", {"token": sym})

        amt = _parse_non_negative_decimal(amount)
        if amt is None:
            raise ModuleError(MODULE, "bad_amount", f"amount must be finite and >= 0, got {amount!r}")

        new_total = self._session_totals.get(sym, Decimal(0)) + amt
        if new_total > limit:
            raise ModuleError(
                MODULE,
                "over_auto_approve_limit",
                f"session total {new_total} exceeds auto-approve limit {limit} for {sym}",
                {"token": sym, "total": str(new_total), "limit": str(limit)},
            )
        self._session_totals[sym] = new_total
