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
from .trust import Value

MODULE = "policy.auto_approve"
_ADDRESS_BOOK_ONLY = frozenset({"address_book"})


def _parse_positive_decimal(amount: Any) -> Decimal | None:
    if isinstance(amount, (bool, float)) or amount is None or not isinstance(amount, (Decimal, int, str)):
        return None
    try:
        d = amount if isinstance(amount, Decimal) else Decimal(str(amount))
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite() or d <= 0:
        return None
    return d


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
        if tool_name != "send":
            return False, "rule 1 failed: only 'send' is eligible for auto-approval"

        to_val = args.get("to")
        if not isinstance(to_val, Value):
            return False, "rule 2 failed: recipient 'to' must be a Value from address_book"
        if to_val.origins != _ADDRESS_BOOK_ONLY or not to_val.trusted:
            return False, "rule 2 failed: recipient must originate strictly from address_book"

        for arg_name, val in args.items():
            if not isinstance(val, Value) or not val.trusted:
                return False, f"rule 3 failed: argument {arg_name!r} is untrusted"

        if not isinstance(symbol, str) or not symbol.strip():
            return False, "rule 4 failed: invalid token symbol"
        sym = symbol.strip().upper()
        limit = self._policy.auto_approve_limit.get(sym)
        if limit is None:
            return False, f"rule 4 failed: no auto-approve limit set for {sym}"

        amt = _parse_positive_decimal(amount)
        if amt is None:
            return False, "rule 5 failed: amount must be a finite positive Decimal"
        new_total = self._session_totals.get(sym, Decimal(0)) + amt
        if new_total > limit:
            return False, (
                f"rule 5 failed: session total {new_total} exceeds auto-approve limit {limit} for {sym}"
            )

        return True, ""

    def commit(self, symbol: str, amount: Decimal) -> None:
        """Record an auto-approved send in the session total."""
        if not isinstance(symbol, str) or not symbol.strip():
            raise ModuleError(MODULE, "no_limit_set", f"invalid token symbol {symbol!r}")
        sym = symbol.strip().upper()
        limit = self._policy.auto_approve_limit.get(sym)
        if limit is None:
            raise ModuleError(MODULE, "no_limit_set", f"no auto-approve limit set for {sym}", {"token": sym})

        amt = _parse_positive_decimal(amount)
        if amt is None:
            raise ModuleError(MODULE, "bad_amount", f"amount must be finite and > 0, got {amount!r}")

        new_total = self._session_totals.get(sym, Decimal(0)) + amt
        if new_total > limit:
            raise ModuleError(
                MODULE,
                "over_auto_approve_limit",
                f"session total {new_total} exceeds auto-approve limit {limit} for {sym}",
                {"token": sym, "total": str(new_total), "limit": str(limit)},
            )
        self._session_totals[sym] = new_total
