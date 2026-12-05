"""Fixed, code-driven approval summaries for signing tools.

Purpose:
    Render deterministic approval summaries from fixed per-tool templates with full
    addresses, argument source labels, and explicit markers on untrusted values.

Inputs / Outputs:
    - summarize(tool_name, args, sign_request) -> {"title", "lines", "sources", "authorises"}

Failure codes:
    - ModuleError("policy.summaries", "no_template", ...): unknown signing tool name.
    - ModuleError("policy.summaries", "bad_arg", ...): non-Value or invalid entry in args.
    - ModuleError("policy.summaries", "missing_arg", ...): required argument missing for tool template.
    - ModuleError("policy.summaries", "request_mismatch", ...): SignRequest missing, malformed, or disagrees with args.
    - ModuleError("policy.summaries", "unlimited_rejected", ...): unlimited ERC-20 or Permit2 approval/transfer amount.
    - ModuleError("policy.summaries", "bad_deadline", ...): Permit2 expiration in the past or > 24h ahead.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Optional, Sequence

from ..core import ModuleError, SignRequest, TokenList
from ..core.tokens import format_amount
from ._verify import verify_and_extract
from .trust import Value, source_label

MODULE = "policy.summaries"
MAX_MATH_TRACE_STEPS = 12
_OUTSIDE_ORIGINS = frozenset({"doc", "web", "ens"})
_TRUSTED_ORIGINS = frozenset({"user", "paste", "address_book"})

_REQUIRED_ARGS: dict[str, tuple[str, ...]] = {
    "send": ("to", "amount", "token"),
    "swap": ("from", "to", "amount"),
    "swap_and_send": ("from", "to", "amount", "to_address"),
    "approve": ("token", "spender", "amount"),
    "permit": ("token", "spender", "amount"),
    "transferfrom": ("token", "from", "to", "amount"),
    "revoke_allowance": ("token", "spender"),
    "reset_allowance": ("token", "spender"),
    "approve_permit2": ("token", "amount"),
    "sign_permit2_permit": ("token", "spender", "amount"),
    "set_permit2_allowance": ("token", "spender", "amount"),
    "permit2_transferfrom": ("token", "from", "to", "amount"),
}


def _classify_provenance(val: Value, *, is_approval_spender: bool = False) -> tuple[str, Optional[str]]:
    """Return `(source_description, badge_marker)` using the 3-level provenance wording."""
    if not isinstance(val, Value):
        raise ModuleError(MODULE, "bad_arg", f"expected Value, got {type(val).__name__}")
    origins = val.origins
    if is_approval_spender and "ens" in origins and not (origins & frozenset({"doc", "web"})):
        ens_user_origins = (origins - {"planner", "ens"}) & _TRUSTED_ORIGINS
        if ens_user_origins and (origins - {"planner", "ens"}).issubset(_TRUSTED_ORIGINS):
            ens_name = val.meta.get("ens")
            desc = f"resolved from the ENS name {ens_name}" if ens_name else "resolved from an ENS name"
            return desc, "CALCULATED"
    if origins & _OUTSIDE_ORIGINS:
        return source_label(val), "UNTRUSTED"
    if val.meta.get("calculated") or ("chain" in origins):
        bal_tokens = val.meta.get("balance_tokens")
        if not bal_tokens and isinstance(val.meta.get("symbol"), str) and val.meta["symbol"].strip():
            bal_tokens = (val.meta["symbol"].strip().upper(),)
        if bal_tokens:
            joined = ", ".join(str(t) for t in bal_tokens)
            base = f"calculated from your {joined} balance"
        else:
            base = "calculated from your request"
        expr = val.meta.get("math_expr")
        has_paste = "paste" in origins
        if isinstance(expr, str) and expr.strip():
            desc = f"{base} ({expr}; pasted by you)" if has_paste else f"{base} ({expr})"
        else:
            desc = f"{base}, pasted by you" if has_paste else base
        return desc, "CALCULATED"
    return source_label(val), None


def _provenance_tag(arg_name: str, args: dict[str, Value], sources: dict[str, str]) -> str:
    if arg_name not in args:
        return ""
    src = sources.get(arg_name, "")
    if src.startswith("resolved from"):
        badge = "CALCULATED"
    else:
        _desc, badge = _classify_provenance(args[arg_name])
    mark = f" [{badge}]" if badge else ""
    return f" ({src}){mark}"


def _format_math_trace(val: Value) -> Optional[list[str]]:
    raw = val.meta.get("math_trace")
    if not isinstance(raw, (list, tuple)):
        return None
    steps = [str(s).strip() for s in raw if isinstance(s, str) and s.strip()]
    if len(steps) <= 1:
        return None
    if len(steps) > MAX_MATH_TRACE_STEPS:
        keep = MAX_MATH_TRACE_STEPS - 1
        omitted = len(steps) - keep
        return [*steps[:keep], f"... ({omitted} more math steps left out)"]
    return steps


def _append_arg_line(
    lines: list[str],
    line_math: dict[str, list[str]],
    text: str,
    arg_name: Optional[str],
    args: dict[str, Value],
    *,
    rounding_line: Optional[str] = None,
) -> None:
    idx = len(lines)
    lines.append(text)
    if arg_name and arg_name in args:
        trace = _format_math_trace(args[arg_name])
        if trace:
            line_math[str(idx)] = trace
    if arg_name == "amount" and rounding_line is not None:
        lines.append(rounding_line)


def _finalize_summary(
    title: str,
    lines: list[str],
    sources: dict[str, str],
    authorises: str,
    branch_causes: Optional[Sequence[dict[str, Any]]],
    line_math: Optional[dict[str, list[str]]] = None,
) -> dict[str, Any]:
    if branch_causes:
        for cause in branch_causes:
            sname = str(cause.get("source_name") or "outside source")
            ans = str(cause.get("answer") or "")
            desc = str(cause.get("description") or "")
            lines.append(f'This step runs because {sname} answered "{ans}" to: {desc} [UNTRUSTED]')
            quote = cause.get("quote")
            if isinstance(quote, str) and quote.strip():
                lines.append(f'Quoted from the document: "{quote}" [UNTRUSTED]')
    out: dict[str, Any] = {"title": title, "lines": lines, "sources": sources, "authorises": authorises}
    if line_math:
        out["line_math"] = line_math
    return out


def _append_extra_args(
    lines: list[str],
    rendered: set[str],
    args: dict[str, Value],
    sources: dict[str, str],
    line_math: Optional[dict[str, list[str]]] = None,
) -> None:
    for name, val in args.items():
        if name not in rendered:
            rendered_val = format_amount(val.value) if isinstance(val.value, Decimal) else val.value
            line_txt = f"{name}: {rendered_val}{_provenance_tag(name, args, sources)}"
            if line_math is not None:
                _append_arg_line(lines, line_math, line_txt, name, args)
            else:
                lines.append(line_txt)


def _format_recipient_display(recipient: str, val: Optional[Value], *, to_is_self: bool = False) -> str:
    if to_is_self:
        return f"your account ({recipient})"
    if isinstance(val, Value):
        ens_name = val.meta.get("ens")
        if isinstance(ens_name, str) and ens_name:
            if val.origins & frozenset({"doc", "web"}):
                return f"{ens_name} -> {recipient}"
            return f"{ens_name} ({recipient})"
    return recipient


def summarize(
    tool_name: str,
    args: dict[str, Value],
    sign_request: Optional[SignRequest],
    *,
    account: Optional[str] = None,
    tokens: Optional[TokenList] = None,
    max_permit_deadline_seconds: Optional[int] = None,
    branch_causes: Optional[Sequence[dict[str, Any]]] = None,
    policy_verify: bool = True,
    origin_rules: bool = True,
    expected_router: Optional[str] = None,
    spender_table: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    """Build a deterministic approval summary dict from fixed templates."""
    if tool_name not in _REQUIRED_ARGS:
        raise ModuleError(MODULE, "no_template", f"no approval template for tool {tool_name!r}", {"tool": tool_name})

    sources: dict[str, str] = {}
    for name, val in args.items():
        if not isinstance(val, Value):
            raise ModuleError(MODULE, "bad_arg", f"argument {name!r} must be a Value, got {type(val).__name__}")
        is_approval_spender = bool(tool_name in ("approve", "permit", "sign_permit2_permit", "set_permit2_allowance") and name == "spender")
        sources[name], _badge = _classify_provenance(val, is_approval_spender=is_approval_spender)

    for req in _REQUIRED_ARGS[tool_name]:
        if req not in args:
            raise ModuleError(
                MODULE,
                "missing_arg",
                f"missing required argument {req!r} for {tool_name} summary",
                {"tool": tool_name, "arg": req},
            )

    v = verify_and_extract(
        MODULE,
        tool_name,
        args,
        sign_request,
        unknown_code="no_template",
        arg_token_code="bad_arg",
        arg_amount_code="bad_arg",
        arg_recip_code="bad_arg",
        account=account,
        tokens=tokens,
        max_permit_deadline_seconds=max_permit_deadline_seconds,
        verify_request=policy_verify,
        origin_rules=origin_rules,
        expected_router=expected_router,
        spender_table=spender_table,
    )

    display = sign_request.display if (sign_request is not None and sign_request.display) else {}
    chain_id = sign_request.chain_id if sign_request is not None else "unknown"
    line_math: dict[str, list[str]] = {}
    rounding_line: Optional[str] = None
    if v.unrounded_amount is not None and v.token_decimals is not None:
        rounding_line = (
            f"Rounded down to {v.token_decimals} decimal places from {format_amount(v.unrounded_amount)}"
        )

    if tool_name == "send":
        recipient_display = _format_recipient_display(v.recipient, args.get("to"), to_is_self=v.to_is_self)
        amount = format_amount(v.amount)
        token = v.token
        tok_detail = f" ({v.token_address})" if v.token_address else " (native)"
        title = f"Send {amount} {token}"
        lines: list[str] = []
        _append_arg_line(
            lines,
            line_math,
            f"Amount: {amount} {token}{_provenance_tag('amount', args, sources)}",
            "amount",
            args,
            rounding_line=rounding_line,
        )
        _append_arg_line(lines, line_math, f"Token: {token}{tok_detail}{_provenance_tag('token', args, sources)}", "token", args)
        _append_arg_line(lines, line_math, f"Recipient: {recipient_display}{_provenance_tag('to', args, sources)}", "to", args)
        lines.append(f"Chain ID: {chain_id}")
        _append_extra_args(lines, {"to", "amount", "token"}, args, sources, line_math)
        authorises = f"This transaction transfers {amount} {token} from your wallet to {recipient_display}."
        return _finalize_summary(title, lines, sources, authorises, branch_causes, line_math)

    if tool_name in ("swap", "swap_and_send"):
        from_tok = v.token
        to_tok = v.to_token or ""
        amt_in = format_amount(v.amount)
        min_out = format_amount(v.min_amount_out) if v.min_amount_out is not None else "unknown"
        quoted_out = format_amount(v.quoted_amount_out) if v.quoted_amount_out is not None else None
        router = v.router or "unknown"
        slippage_bps = display.get("slippage_used_bps", display.get("slippage_bps"))

        rendered = {"from", "to", "amount"}
        if tool_name == "swap_and_send":
            recipient = _format_recipient_display(v.recipient, args.get("to_address"))
            recip_line = f"Recipient: {recipient}{_provenance_tag('to_address', args, sources)}"
            recip_arg: Optional[str] = "to_address"
            rendered.add("to_address")
            title = f"Swap {amt_in} {from_tok} for {to_tok} and send"
            authorises = (
                f"This transaction swaps {amt_in} {from_tok} through router {router} "
                f"and sends at least {min_out} {to_tok} to {recipient}."
            )
        else:
            recipient = v.tx_recipient or "your account"
            recip_line = f"Recipient: {recipient}"
            recip_arg = None
            title = f"Swap {amt_in} {from_tok} for {to_tok}"
            authorises = (
                f"This transaction swaps {amt_in} {from_tok} through router {router} "
                f"for at least {min_out} {to_tok} sent to {recipient}."
            )

        quote_suffix = f" (quoted {quoted_out} {to_tok})" if quoted_out is not None else ""
        lines = []
        _append_arg_line(lines, line_math, f"Sell token: {from_tok}{_provenance_tag('from', args, sources)}", "from", args)
        _append_arg_line(lines, line_math, f"Buy token: {to_tok}{_provenance_tag('to', args, sources)}", "to", args)
        _append_arg_line(
            lines,
            line_math,
            f"Amount sold: {amt_in} {from_tok}{_provenance_tag('amount', args, sources)}",
            "amount",
            args,
            rounding_line=rounding_line,
        )
        lines.append(f"Minimum received: {min_out} {to_tok}{quote_suffix}")
        if "slippage" in args:
            rendered.add("slippage")
            raw_slip = args["slippage"].value
            slip_str = format_amount(raw_slip) if isinstance(raw_slip, (Decimal, int)) and not isinstance(raw_slip, bool) else str(raw_slip)
            slip_val = f"{slippage_bps} bps" if slippage_bps is not None else f"{slip_str}%"
            _append_arg_line(lines, line_math, f"Slippage: {slip_val}{_provenance_tag('slippage', args, sources)}", "slippage", args)
        elif slippage_bps is not None:
            lines.append(f"Slippage: {slippage_bps} bps")
        ex_label = str(display.get("exchange_label") or "").strip()
        if ex_label:
            lines.append(f"Exchange: {ex_label}")
            rendered.add("exchange")
        lines.append(f"Router: {router}")
        _append_arg_line(lines, line_math, recip_line, recip_arg, args)
        lines.append(f"Chain ID: {chain_id}")
        _append_extra_args(lines, rendered, args, sources, line_math)
        return _finalize_summary(title, lines, sources, authorises, branch_causes, line_math)

    token = v.token
    spender = v.recipient
    amount = format_amount(v.amount)
    tok_detail = f" ({v.token_address})" if v.token_address else ""
    label_detail = f" [{v.spender_label}]" if v.spender_label and v.spender_label != spender else ""

    if tool_name == "transferfrom":
        from_addr = v.from_address or ""
        to_display = _format_recipient_display(v.recipient, args.get("to"), to_is_self=v.to_is_self)
        title = f"Pull {amount} {token} from {from_addr}"
        lines = []
        _append_arg_line(lines, line_math, f"Token: {token}{tok_detail}{_provenance_tag('token', args, sources)}", "token", args)
        _append_arg_line(lines, line_math, f"From: {from_addr}{_provenance_tag('from', args, sources)}", "from", args)
        _append_arg_line(lines, line_math, f"To: {to_display}{_provenance_tag('to', args, sources)}", "to", args)
        _append_arg_line(
            lines,
            line_math,
            f"Amount: {amount} {token}{_provenance_tag('amount', args, sources)}",
            "amount",
            args,
            rounding_line=rounding_line,
        )
        lines.append(f"Chain ID: {chain_id}")
        _append_extra_args(lines, {"token", "from", "to", "amount"}, args, sources, line_math)
        authorises = (
            f"This transaction moves {amount} {token} out of {from_addr}'s wallet to {to_display}, "
            f"using an allowance {from_addr} gave you."
        )
        return _finalize_summary(title, lines, sources, authorises, branch_causes, line_math)

    if tool_name == "revoke_allowance":
        title = f"Revoke {token} allowance"
        lines = []
        _append_arg_line(lines, line_math, f"Token: {token}{tok_detail}{_provenance_tag('token', args, sources)}", "token", args)
        _append_arg_line(lines, line_math, f"Spender: {spender}{label_detail}{_provenance_tag('spender', args, sources)}", "spender", args)
        lines.append(f"Chain ID: {chain_id}")
        _append_extra_args(lines, {"token", "spender"}, args, sources, line_math)
        authorises = (
            f"This transaction sets {spender}'s allowance for your {token} to zero. "
            f"It cannot move funds."
        )
        return _finalize_summary(title, lines, sources, authorises, branch_causes, line_math)

    if tool_name == "reset_allowance":
        title = f"Reset {token} allowance to zero first"
        lines = []
        _append_arg_line(lines, line_math, f"Token: {token}{tok_detail}{_provenance_tag('token', args, sources)}", "token", args)
        _append_arg_line(lines, line_math, f"Spender: {spender}{label_detail}{_provenance_tag('spender', args, sources)}", "spender", args)
        lines.extend([
            "This token requires the old allowance to be cleared before a new one is set",
            f"Chain ID: {chain_id}",
        ])
        _append_extra_args(lines, {"token", "spender"}, args, sources, line_math)
        authorises = (
            f"This on-chain transaction resets {spender}'s existing allowance for your {token} "
            f"to zero before setting a new allowance."
        )
        return _finalize_summary(title, lines, sources, authorises, branch_causes, line_math)

    if tool_name == "approve_permit2":
        title = f"Approve {amount} {token} to Permit2"
        lines = []
        _append_arg_line(lines, line_math, f"Token: {token}{tok_detail}{_provenance_tag('token', args, sources)}", "token", args)
        lines.append(f"Spender: {spender}{label_detail}")
        _append_arg_line(
            lines,
            line_math,
            f"Allowance amount: {amount} {token}{_provenance_tag('amount', args, sources)}",
            "amount",
            args,
            rounding_line=rounding_line,
        )
        lines.append(f"Chain ID: {chain_id}")
        _append_extra_args(lines, {"token", "amount"}, args, sources, line_math)
        authorises = (
            f"This on-chain transaction lets the Permit2 contract move up to {amount} {token}. "
            f"Nothing can use it until you also give a specific spender a Permit2 allowance "
            f"(a Permit2 permit signature or a Permit2 allowance transaction)."
        )
        return _finalize_summary(title, lines, sources, authorises, branch_causes, line_math)

    if tool_name == "sign_permit2_permit":
        expiration = v.deadline
        title = f"Permit2 permit: {amount} {token}"
        lines = []
        _append_arg_line(lines, line_math, f"Token: {token}{tok_detail}{_provenance_tag('token', args, sources)}", "token", args)
        _append_arg_line(lines, line_math, f"Spender: {spender}{label_detail}{_provenance_tag('spender', args, sources)}", "spender", args)
        if not v.spender_label:
            lines.append("Spender is not in the known-contract list")
        _append_arg_line(
            lines,
            line_math,
            f"Permitted amount: {amount} {token}{_provenance_tag('amount', args, sources)}",
            "amount",
            args,
            rounding_line=rounding_line,
        )
        lines.extend([
            f"Expiration: {expiration}",
            f"Chain ID: {chain_id}",
        ])
        _append_extra_args(lines, {"token", "spender", "amount"}, args, sources, line_math)
        exp_phrase = str(expiration) if expiration is not None else "the expiration"
        authorises = (
            f"This off-chain signature lets {spender} move up to {amount} {token} "
            f"through Permit2 until {exp_phrase}."
        )
        return _finalize_summary(title, lines, sources, authorises, branch_causes, line_math)

    if tool_name == "set_permit2_allowance":
        expiration = v.deadline
        title = f"Permit2 allowance: {amount} {token}"
        lines = []
        _append_arg_line(lines, line_math, f"Token: {token}{tok_detail}{_provenance_tag('token', args, sources)}", "token", args)
        _append_arg_line(lines, line_math, f"Spender: {spender}{label_detail}{_provenance_tag('spender', args, sources)}", "spender", args)
        if not v.spender_label:
            lines.append("Spender is not in the known-contract list")
        _append_arg_line(
            lines,
            line_math,
            f"Permitted amount: {amount} {token}{_provenance_tag('amount', args, sources)}",
            "amount",
            args,
            rounding_line=rounding_line,
        )
        lines.extend([
            f"Expiration: {expiration}",
            f"Chain ID: {chain_id}",
        ])
        _append_extra_args(lines, {"token", "spender", "amount"}, args, sources, line_math)
        exp_phrase = str(expiration) if expiration is not None else "the expiration"
        authorises = (
            f"This on-chain transaction lets {spender} move up to {amount} {token} out of your wallet "
            f"through Permit2 until {exp_phrase}. Permit2 can only move what you already allowed it to move."
        )
        return _finalize_summary(title, lines, sources, authorises, branch_causes, line_math)

    if tool_name == "permit2_transferfrom":
        from_addr = v.from_address or ""
        to_display = _format_recipient_display(v.recipient, args.get("to"), to_is_self=v.to_is_self)
        title = f"Pull {amount} {token} from {from_addr} through Permit2"
        lines = []
        _append_arg_line(lines, line_math, f"Token: {token}{tok_detail}{_provenance_tag('token', args, sources)}", "token", args)
        _append_arg_line(lines, line_math, f"From: {from_addr}{_provenance_tag('from', args, sources)}", "from", args)
        _append_arg_line(lines, line_math, f"To: {to_display}{_provenance_tag('to', args, sources)}", "to", args)
        _append_arg_line(
            lines,
            line_math,
            f"Amount: {amount} {token}{_provenance_tag('amount', args, sources)}",
            "amount",
            args,
            rounding_line=rounding_line,
        )
        lines.append(f"Chain ID: {chain_id}")
        _append_extra_args(lines, {"token", "from", "to", "amount"}, args, sources, line_math)
        authorises = (
            f"This transaction moves {amount} {token} out of {from_addr}'s wallet to {to_display} through "
            f"the Permit2 contract, using a Permit2 allowance {from_addr} gave you."
        )
        return _finalize_summary(title, lines, sources, authorises, branch_causes, line_math)

    if tool_name == "approve":
        title = f"Approve {amount} {token}"
        lines = []
        _append_arg_line(lines, line_math, f"Token: {token}{tok_detail}{_provenance_tag('token', args, sources)}", "token", args)
        _append_arg_line(lines, line_math, f"Spender: {spender}{label_detail}{_provenance_tag('spender', args, sources)}", "spender", args)
        if not v.spender_label:
            lines.append("Spender is not in the known-contract list")
        _append_arg_line(
            lines,
            line_math,
            f"Allowance amount: {amount} {token}{_provenance_tag('amount', args, sources)}",
            "amount",
            args,
            rounding_line=rounding_line,
        )
        lines.append(f"Chain ID: {chain_id}")
        _append_extra_args(lines, {"token", "spender", "amount"}, args, sources, line_math)
        authorises = (
            f"This on-chain transaction grants {spender} an ongoing allowance to spend up to "
            f"{amount} {token} until you change or revoke it."
        )
        return _finalize_summary(title, lines, sources, authorises, branch_causes, line_math)

    deadline = v.deadline
    title = f"Permit {amount} {token}"
    lines = []
    _append_arg_line(lines, line_math, f"Token: {token}{tok_detail}{_provenance_tag('token', args, sources)}", "token", args)
    _append_arg_line(lines, line_math, f"Spender: {spender}{label_detail}{_provenance_tag('spender', args, sources)}", "spender", args)
    if not v.spender_label:
        lines.append("Spender is not in the known-contract list")
    _append_arg_line(
        lines,
        line_math,
        f"Permitted amount: {amount} {token}{_provenance_tag('amount', args, sources)}",
        "amount",
        args,
        rounding_line=rounding_line,
    )
    if deadline is not None:
        lines.append(f"Deadline: {deadline}")
    lines.append(f"Chain ID: {chain_id}")
    _append_extra_args(lines, {"token", "spender", "amount"}, args, sources, line_math)
    dl_phrase = f"deadline {deadline}" if deadline is not None else "the deadline"
    authorises = (
        f"This off-chain signature lets {spender} move up to {amount} {token} until {dl_phrase}."
    )
    return _finalize_summary(title, lines, sources, authorises, branch_causes, line_math)
