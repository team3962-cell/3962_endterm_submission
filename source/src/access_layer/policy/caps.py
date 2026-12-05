"""Per-token spending caps and per-tool spend extraction.

Purpose:
    Enforce per-request and per-recipient human-unit token caps within a single DAG run,
    and map signing tools to their (symbol, Decimal amount, recipient) spend tuple.

Inputs / Outputs:
    - CapLedger(policy): per-run cap tracker with non-mutating check() and mutating commit().
    - spend_of(tool_name, resolved_args, sign_request) -> tuple[str, Decimal, str]

Failure codes:
    - ModuleError("policy.caps", "no_cap_set", ...): token has no cap entry in policy.caps.
    - ModuleError("policy.caps", "over_request_cap", ...): run total + amount > per_request.
    - ModuleError("policy.caps", "over_recipient_cap", ...): recipient total + amount > per_recipient.
    - ModuleError("policy.caps", "unknown_sign_tool", ...): unrecognized signing tool name.
    - ModuleError("policy.caps", "request_mismatch", ...): SignRequest missing, malformed, or disagrees with args.
    - ModuleError("policy.caps", "unlimited_rejected", ...): unlimited ERC-20 or Permit2 approval/transfer amount.
    - ModuleError("policy.caps", "bad_deadline", ...): permit deadline or Permit2 expiration in the past or > max_permit_deadline_seconds ahead.
    - ModuleError("policy.caps", "bad_token" | "bad_amount" | "bad_recipient", ...): invalid inputs.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Optional

from ..core import ModuleError, PolicyConfig, SignRequest, TokenList
from ._verify import norm_nonempty_str, norm_symbol, verify_and_extract

MODULE = "policy.caps"


def _norm_symbol(symbol: Any) -> str:
    return norm_symbol(MODULE, "bad_token", symbol)


def _parse_ledger_amount(amount: Any) -> Decimal:
    """Parse a finite non-negative amount for CapLedger (0 allowed for revokes and self-transferfrom)."""
    if isinstance(amount, (bool, float)) or amount is None or not isinstance(amount, (Decimal, int, str)):
        raise ModuleError(MODULE, "bad_amount", f"amount must be a Decimal, int, or str, got {amount!r}")
    try:
        d = amount if isinstance(amount, Decimal) else Decimal(str(amount).strip())
    except (InvalidOperation, ValueError):
        raise ModuleError(MODULE, "bad_amount", f"invalid decimal amount: {amount!r}")
    if not d.is_finite() or d < 0:
        raise ModuleError(MODULE, "bad_amount", f"amount must be finite and >= 0, got {amount!r}")
    return d


def _norm_recipient(recipient: Any) -> str:
    return norm_nonempty_str(MODULE, "bad_recipient", recipient, "recipient")


class CapLedger:
    """One-per-run ledger enforcing per_request and per_recipient token caps.

    An approval or permit counts when it is signed. A later swap through the same spender (the
    router) for the same token uses that approval up instead of counting again: the approve-then-swap
    pair costs the cap once. An approval for another spender, or the part of a swap above the approved
    amount, still counts.
    """

    def __init__(self, policy: PolicyConfig):
        self._policy = policy
        self._by_token: dict[str, Decimal] = {}
        self._by_recipient: dict[tuple[str, str], Decimal] = {}
        self._approved: dict[tuple[str, str], Decimal] = {}  # (token, spender) -> approved, not yet used

    def _credit(self, sym: str, amt: Decimal, via: Optional[str]) -> tuple[Decimal, Optional[str]]:
        if not via:
            return Decimal(0), None
        via_key = _norm_recipient(via).lower()
        return min(amt, self._approved.get((sym, via_key), Decimal(0))), via_key

    def check(self, token_symbol: str, amount: Decimal, recipient: str, *, via: Optional[str] = None) -> None:
        """Verify caps without mutating state. Zero amount passes even for uncapped tokens.

        via: the spender this step pays through (a swap's router); an approval already counted for
        that spender and token covers the same amount here.
        """
        sym = _norm_symbol(token_symbol)
        amt = _parse_ledger_amount(amount)
        recip_key = _norm_recipient(recipient).lower()
        if amt == 0:
            return

        cap = self._policy.caps.get(sym)
        if cap is None:
            raise ModuleError(MODULE, "no_cap_set", f"no cap set for token {sym!r}", {"token": sym})

        credit, via_key = self._credit(sym, amt, via)
        next_token_total = self._by_token.get(sym, Decimal(0)) + amt - credit
        if next_token_total > cap.per_request:
            raise ModuleError(
                MODULE,
                "over_request_cap",
                f"{sym} run total {next_token_total} exceeds per_request cap {cap.per_request}",
                {"token": sym, "total": str(next_token_total), "per_request": str(cap.per_request)},
            )

        recip_credit = credit if via_key == recip_key else Decimal(0)
        next_recip_total = self._by_recipient.get((sym, recip_key), Decimal(0)) + amt - recip_credit
        if next_recip_total > cap.per_recipient:
            raise ModuleError(
                MODULE,
                "over_recipient_cap",
                f"{sym} total {next_recip_total} to {recip_key} exceeds per_recipient cap {cap.per_recipient}",
                {
                    "token": sym,
                    "recipient": recip_key,
                    "total": str(next_recip_total),
                    "per_recipient": str(cap.per_recipient),
                },
            )

    def commit(self, token_symbol: str, amount: Decimal, recipient: str, *, via: Optional[str] = None) -> None:
        """Record a succeeded signing step against the run's running totals."""
        self.check(token_symbol, amount, recipient, via=via)
        sym = _norm_symbol(token_symbol)
        amt = _parse_ledger_amount(amount)
        if amt == 0:
            return
        recip_key = _norm_recipient(recipient).lower()
        credit, via_key = self._credit(sym, amt, via)
        self._by_token[sym] = self._by_token.get(sym, Decimal(0)) + amt - credit
        self._by_recipient[(sym, recip_key)] = self._by_recipient.get((sym, recip_key), Decimal(0)) + amt
        if credit > 0 and via_key is not None:
            # The approval already counted toward the spender; this step's amount now counts toward
            # its own recipient instead, so take the approval back off the spender's total.
            left = self._by_recipient.get((sym, via_key), Decimal(0)) - credit
            self._by_recipient[(sym, via_key)] = max(left, Decimal(0))
            self._approved[(sym, via_key)] = self._approved[(sym, via_key)] - credit

    def record_approval(self, token_symbol: str, amount: Decimal, spender: str) -> None:
        """Remember a committed approval or permit so a swap through `spender` is not counted twice."""
        sym = _norm_symbol(token_symbol)
        amt = _parse_ledger_amount(amount)
        if amt == 0:
            return
        key = (sym, _norm_recipient(spender).lower())
        self._approved[key] = self._approved.get(key, Decimal(0)) + amt


def spend_of(
    tool_name: str,
    resolved_args: dict[str, Any],
    sign_request: Optional[SignRequest],
    *,
    account: Optional[str] = None,
    tokens: Optional[TokenList] = None,
    max_permit_deadline_seconds: Optional[int] = None,
    policy_verify: bool = True,
    origin_rules: bool = True,
    expected_router: Optional[str] = None,
    spender_table: Optional[dict[str, str]] = None,
) -> tuple[str, Decimal, str]:
    """Return (symbol, Decimal amount, recipient) from resolved_args after verifying sign_request agrees."""
    v = verify_and_extract(
        MODULE,
        tool_name,
        resolved_args,
        sign_request,
        account=account,
        tokens=tokens,
        max_permit_deadline_seconds=max_permit_deadline_seconds,
        verify_request=policy_verify,
        origin_rules=origin_rules,
        expected_router=expected_router,
        spender_table=spender_table,
    )
    return v.token, (Decimal(0) if v.charge_zero else v.amount), v.recipient
