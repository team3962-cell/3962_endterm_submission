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
from ..core.tokens import MAINNET_CHAIN_ID, format_amount
from .trust import Value

MODULE = "policy.auto_approve"
_ALLOWED_ORIGINS = frozenset({"user", "address_book"})
_ADDRESS_ARGS = frozenset({"to", "to_address", "spender", "from"})
_APPROVAL_TOOLS = frozenset(
    {
        "approve",
        "permit",
        "approve_permit2",
        "sign_permit2_permit",
        "set_permit2_allowance",
    }
)
_AUTO_APPROVE_TOOLS = frozenset(
    {
        "send",
        "swap",
        "swap_and_send",
        "revoke_allowance",
        "reset_allowance",
        "transferfrom",
        "permit2_transferfrom",
    }
)
_CHECKED_TRUST_ARGS: dict[str, tuple[str, ...]] = {
    "send": ("to", "amount", "token"),
    "swap": ("from", "to", "amount"),
    "swap_and_send": ("from", "to", "amount", "to_address"),
    "approve": ("token", "spender", "amount"),
    "revoke_allowance": ("token", "spender"),
    "reset_allowance": ("token", "spender"),
    "transferfrom": ("token", "from", "to", "amount"),
    "permit": ("token", "spender", "amount"),
    "approve_permit2": ("token", "amount"),
    "sign_permit2_permit": ("token", "spender", "amount"),
    "set_permit2_allowance": ("token", "spender", "amount"),
    "permit2_transferfrom": ("token", "from", "to", "amount"),
}
_ARG_PLAIN_LABELS: dict[str, str] = {
    "amount": "amount",
    "token": "token",
    "from": "token",
    "to": "token",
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


def _check_arg_origins(arg_name: str, val: Any, *, strict: bool, origin_rules: bool = True) -> str | None:
    if not isinstance(val, Value):
        return f"argument {arg_name!r} is not a Value"
    if not origin_rules:
        return None
    origins = val.origins
    if "ens" in origins:
        return f"{arg_name} has an ENS-resolved address"
    doc_web = sorted(origins & frozenset({"doc", "web"}))
    if doc_web:
        return f"{arg_name} has an untrusted origin ({', '.join(doc_web)})"
    if not strict:
        if val.meta.get("calculated"):
            label = _ARG_PLAIN_LABELS.get(arg_name, arg_name)
            return f"This {label} was calculated, so I'm asking you to confirm."
        return None
    non_planner = origins - {"planner"}
    if not non_planner:
        return f"{arg_name} has a planner-only origin"
    if arg_name in _ADDRESS_ARGS and "paste" in non_planner:
        return f"{arg_name} has a pasted address"
    if "paste" in non_planner:
        label = _ARG_PLAIN_LABELS.get(arg_name, arg_name)
        return f"This {label} was pasted, so I'm asking you to confirm."
    if "chain" in non_planner:
        label = _ARG_PLAIN_LABELS.get(arg_name, arg_name)
        return f"This {label} was calculated from your balance, so I'm asking you to confirm."
    if not non_planner.issubset(_ALLOWED_ORIGINS):
        bad = sorted(non_planner - _ALLOWED_ORIGINS)
        return f"{arg_name} has an unallowed origin ({', '.join(bad)})"
    if val.meta.get("calculated"):
        label = _ARG_PLAIN_LABELS.get(arg_name, arg_name)
        return f"This {label} was calculated, so I'm asking you to confirm."
    return None


class AutoApprover:
    """Tracks cumulative session auto-approved amounts per (account, chain_id) and token."""

    def __init__(self, policy: PolicyConfig):
        self._policy = policy
        self._session_totals: dict[tuple[str, int | None], dict[str, Decimal]] = {}

    @staticmethod
    def _scope_key(account: str | None, chain_id: int | None) -> tuple[str, int | None]:
        acct = account.strip().lower() if isinstance(account, str) and account.strip() else ""
        cid = int(chain_id) if isinstance(chain_id, int) and not isinstance(chain_id, bool) else None
        return (acct, cid)

    def reset(self) -> None:
        """Clear all session totals (only after PIN unlock; never on reconnect or account switch)."""
        self._session_totals.clear()

    def eligible(
        self,
        tool_name: str,
        args: dict[str, Value],
        symbol: str,
        amount: Decimal,
        *,
        branch_causes: Any = None,
        origin_rules: bool = True,
        account: str | None = None,
        chain_id: int | None = None,
    ) -> tuple[bool, str]:
        """Return (True, '') iff all auto-approval rules hold; else (False, failed_rule)."""
        if origin_rules and branch_causes:
            return (
                False,
                "This step depends on an answer from a document or web page, so I'm asking you to confirm.",
            )
        if chain_id == MAINNET_CHAIN_ID:
            # Caps and auto-approve limits are one table for every network and are usually sized for
            # test ETH; on mainnet each signature moves real money, so nothing is signed without a click.
            return False, "On Ethereum mainnet every payment moves real money, so I always ask."
        if tool_name in _APPROVAL_TOOLS:
            return False, "Approvals let someone spend your tokens later, so I always ask."
        if tool_name not in _AUTO_APPROVE_TOOLS:
            return False, f"rule 1 failed: tool {tool_name!r} is not eligible for no-click signing"

        strict_args = set(_CHECKED_TRUST_ARGS[tool_name])
        for arg_name, val in args.items():
            err = _check_arg_origins(arg_name, val, strict=(arg_name in strict_args), origin_rules=origin_rules)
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
        bucket = self._session_totals.get(self._scope_key(account, chain_id), {})
        sent_so_far = bucket.get(sym, Decimal(0))
        new_total = sent_so_far + amt
        if new_total > limit:
            over_by = new_total - limit
            return False, (
                f"Over your no-click limit: limit {format_amount(limit)} {sym}, "
                f"already sent this session {format_amount(sent_so_far)}, "
                f"this step {format_amount(amt)}, over by {format_amount(over_by)}."
            )

        return True, ""

    def commit(
        self,
        symbol: str,
        amount: Decimal,
        *,
        account: str | None = None,
        chain_id: int | None = None,
    ) -> None:
        """Record an auto-approved step in the session total for (account, chain_id)."""
        if not isinstance(symbol, str) or not symbol.strip():
            raise ModuleError(MODULE, "no_limit_set", f"invalid token symbol {symbol!r}")
        sym = symbol.strip().upper()
        limit = self._policy.auto_approve_limit.get(sym)
        if limit is None:
            raise ModuleError(MODULE, "no_limit_set", f"no auto-approve limit set for {sym}", {"token": sym})

        amt = _parse_non_negative_decimal(amount)
        if amt is None:
            raise ModuleError(MODULE, "bad_amount", f"amount must be finite and >= 0, got {amount!r}")

        key = self._scope_key(account, chain_id)
        bucket = self._session_totals.get(key, {})
        new_total = bucket.get(sym, Decimal(0)) + amt
        if new_total > limit:
            raise ModuleError(
                MODULE,
                "over_auto_approve_limit",
                f"session total {new_total} exceeds auto-approve limit {limit} for {sym}",
                {"token": sym, "total": str(new_total), "limit": str(limit)},
            )
        if key not in self._session_totals:
            self._session_totals[key] = {}
        self._session_totals[key][sym] = new_total

    def release(
        self,
        symbol: str,
        amount: Decimal,
        *,
        account: str | None = None,
        chain_id: int | None = None,
    ) -> None:
        """Release a previously reserved auto-approved amount when nothing was broadcast."""
        if not isinstance(symbol, str) or not symbol.strip():
            return
        sym = symbol.strip().upper()
        amt = _parse_non_negative_decimal(amount)
        if amt is None or amt == 0:
            return
        key = self._scope_key(account, chain_id)
        bucket = self._session_totals.get(key)
        if not bucket or sym not in bucket:
            return
        new_total = bucket[sym] - amt
        if new_total <= 0:
            del bucket[sym]
            if not bucket:
                del self._session_totals[key]
        else:
            bucket[sym] = new_total
