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
from typing import Any, Optional

from ..core import ModuleError, SignRequest, TokenList
from ..core.tokens import format_amount
from ._verify import verify_and_extract
from .trust import Value, source_label

MODULE = "policy.summaries"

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
}


def _provenance_tag(arg_name: str, args: dict[str, Value], sources: dict[str, str]) -> str:
    if arg_name not in args:
        return ""
    mark = " [UNTRUSTED]" if not args[arg_name].trusted else ""
    return f" ({sources[arg_name]}){mark}"


def _append_extra_args(
    lines: list[str],
    rendered: set[str],
    args: dict[str, Value],
    sources: dict[str, str],
) -> None:
    for name, val in args.items():
        if name not in rendered:
            rendered_val = format_amount(val.value) if isinstance(val.value, Decimal) else val.value
            lines.append(f"{name}: {rendered_val}{_provenance_tag(name, args, sources)}")


def summarize(
    tool_name: str,
    args: dict[str, Value],
    sign_request: Optional[SignRequest],
    *,
    account: Optional[str] = None,
    tokens: Optional[TokenList] = None,
    max_permit_deadline_seconds: Optional[int] = None,
) -> dict[str, Any]:
    """Build a deterministic approval summary dict from fixed templates."""
    if tool_name not in _REQUIRED_ARGS:
        raise ModuleError(MODULE, "no_template", f"no approval template for tool {tool_name!r}", {"tool": tool_name})

    sources: dict[str, str] = {}
    for name, val in args.items():
        if not isinstance(val, Value):
            raise ModuleError(MODULE, "bad_arg", f"argument {name!r} must be a Value, got {type(val).__name__}")
        sources[name] = source_label(val)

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
    )

    display = sign_request.display if (sign_request is not None and sign_request.display) else {}
    chain_id = sign_request.chain_id if sign_request is not None else "unknown"

    if tool_name == "send":
        recipient = v.recipient
        amount = format_amount(v.amount)
        token = v.token
        tok_detail = f" ({v.token_address})" if v.token_address else " (native)"
        title = f"Send {amount} {token}"
        lines = [
            f"Amount: {amount} {token}{_provenance_tag('amount', args, sources)}",
            f"Token: {token}{tok_detail}{_provenance_tag('token', args, sources)}",
            f"Recipient: {recipient}{_provenance_tag('to', args, sources)}",
            f"Chain ID: {chain_id}",
        ]
        _append_extra_args(lines, {"to", "amount", "token"}, args, sources)
        authorises = f"This transaction transfers {amount} {token} from your wallet to {recipient}."
        return {"title": title, "lines": lines, "sources": sources, "authorises": authorises}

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
            recipient = v.recipient
            recip_line = f"Recipient: {recipient}{_provenance_tag('to_address', args, sources)}"
            rendered.add("to_address")
            title = f"Swap {amt_in} {from_tok} for {to_tok} and send"
            authorises = (
                f"This transaction swaps {amt_in} {from_tok} through router {router} "
                f"and sends at least {min_out} {to_tok} to {recipient}."
            )
        else:
            recipient = v.tx_recipient or "your account"
            recip_line = f"Recipient: {recipient}"
            title = f"Swap {amt_in} {from_tok} for {to_tok}"
            authorises = (
                f"This transaction swaps {amt_in} {from_tok} through router {router} "
                f"for at least {min_out} {to_tok} sent to {recipient}."
            )

        quote_suffix = f" (quoted {quoted_out} {to_tok})" if quoted_out is not None else ""
        lines = [
            f"Sell token: {from_tok}{_provenance_tag('from', args, sources)}",
            f"Buy token: {to_tok}{_provenance_tag('to', args, sources)}",
            f"Amount sold: {amt_in} {from_tok}{_provenance_tag('amount', args, sources)}",
            f"Minimum received: {min_out} {to_tok}{quote_suffix}",
        ]
        if "slippage" in args:
            rendered.add("slippage")
            raw_slip = args["slippage"].value
            slip_str = format_amount(raw_slip) if isinstance(raw_slip, (Decimal, int)) and not isinstance(raw_slip, bool) else str(raw_slip)
            slip_val = f"{slippage_bps} bps" if slippage_bps is not None else f"{slip_str}%"
            lines.append(f"Slippage: {slip_val}{_provenance_tag('slippage', args, sources)}")
        elif slippage_bps is not None:
            lines.append(f"Slippage: {slippage_bps} bps")
        lines.extend([f"Router: {router}", recip_line, f"Chain ID: {chain_id}"])
        _append_extra_args(lines, rendered, args, sources)
        return {"title": title, "lines": lines, "sources": sources, "authorises": authorises}

    token = v.token
    spender = v.recipient
    amount = format_amount(v.amount)
    tok_detail = f" ({v.token_address})" if v.token_address else ""
    label_detail = f" [{v.spender_label}]" if v.spender_label and v.spender_label != spender else ""

    if tool_name == "transferfrom":
        from_addr = v.from_address or ""
        to_display = f"your account ({v.recipient})" if v.to_is_self else v.recipient
        title = f"Pull {amount} {token} from {from_addr}"
        lines = [
            f"Token: {token}{tok_detail}{_provenance_tag('token', args, sources)}",
            f"From: {from_addr}{_provenance_tag('from', args, sources)}",
            f"To: {to_display}{_provenance_tag('to', args, sources)}",
            f"Amount: {amount} {token}{_provenance_tag('amount', args, sources)}",
            f"Chain ID: {chain_id}",
        ]
        _append_extra_args(lines, {"token", "from", "to", "amount"}, args, sources)
        authorises = (
            f"This transaction moves {amount} {token} out of {from_addr}'s wallet to {to_display}, "
            f"using an allowance {from_addr} gave you."
        )
        return {"title": title, "lines": lines, "sources": sources, "authorises": authorises}

    if tool_name == "revoke_allowance":
        title = f"Revoke {token} allowance"
        lines = [
            f"Token: {token}{tok_detail}{_provenance_tag('token', args, sources)}",
            f"Spender: {spender}{label_detail}{_provenance_tag('spender', args, sources)}",
            f"Chain ID: {chain_id}",
        ]
        _append_extra_args(lines, {"token", "spender"}, args, sources)
        authorises = (
            f"This transaction sets {spender}'s allowance for your {token} to zero. "
            f"It cannot move funds."
        )
        return {"title": title, "lines": lines, "sources": sources, "authorises": authorises}

    if tool_name == "reset_allowance":
        title = f"Reset {token} allowance to zero first"
        lines = [
            f"Token: {token}{tok_detail}{_provenance_tag('token', args, sources)}",
            f"Spender: {spender}{label_detail}{_provenance_tag('spender', args, sources)}",
            "This token requires the old allowance to be cleared before a new one is set",
            f"Chain ID: {chain_id}",
        ]
        _append_extra_args(lines, {"token", "spender"}, args, sources)
        authorises = (
            f"This on-chain transaction resets {spender}'s existing allowance for your {token} "
            f"to zero before setting a new allowance."
        )
        return {"title": title, "lines": lines, "sources": sources, "authorises": authorises}

    if tool_name == "approve_permit2":
        title = f"Approve {amount} {token} to Permit2"
        lines = [
            f"Token: {token}{tok_detail}{_provenance_tag('token', args, sources)}",
            f"Spender: {spender}{label_detail}",
            f"Allowance amount: {amount} {token}{_provenance_tag('amount', args, sources)}",
            f"Chain ID: {chain_id}",
        ]
        _append_extra_args(lines, {"token", "amount"}, args, sources)
        authorises = (
            f"This on-chain transaction lets the Permit2 contract move up to {amount} {token}. "
            f"Nothing can use it until you also sign a Permit2 permit for a specific spender."
        )
        return {"title": title, "lines": lines, "sources": sources, "authorises": authorises}

    if tool_name == "sign_permit2_permit":
        expiration = v.deadline
        title = f"Permit2 permit: {amount} {token}"
        lines = [
            f"Token: {token}{tok_detail}{_provenance_tag('token', args, sources)}",
            f"Spender: {spender}{label_detail}{_provenance_tag('spender', args, sources)}",
        ]
        if not v.spender_label:
            lines.append("Spender is not in the known-contract list")
        lines.extend([
            f"Permitted amount: {amount} {token}{_provenance_tag('amount', args, sources)}",
            f"Expiration: {expiration}",
            f"Chain ID: {chain_id}",
        ])
        _append_extra_args(lines, {"token", "spender", "amount"}, args, sources)
        exp_phrase = str(expiration) if expiration is not None else "the expiration"
        authorises = (
            f"This off-chain signature lets {spender} move up to {amount} {token} "
            f"through Permit2 until {exp_phrase}."
        )
        return {"title": title, "lines": lines, "sources": sources, "authorises": authorises}

    if tool_name == "approve":
        title = f"Approve {amount} {token}"
        lines = [
            f"Token: {token}{tok_detail}{_provenance_tag('token', args, sources)}",
            f"Spender: {spender}{label_detail}{_provenance_tag('spender', args, sources)}",
        ]
        if not v.spender_label:
            lines.append("Spender is not in the known-contract list")
        lines.extend([
            f"Allowance amount: {amount} {token}{_provenance_tag('amount', args, sources)}",
            f"Chain ID: {chain_id}",
        ])
        _append_extra_args(lines, {"token", "spender", "amount"}, args, sources)
        authorises = (
            f"This on-chain transaction grants {spender} an ongoing allowance to spend up to "
            f"{amount} {token} until you change or revoke it."
        )
        return {"title": title, "lines": lines, "sources": sources, "authorises": authorises}

    deadline = v.deadline
    title = f"Permit {amount} {token}"
    lines = [
        f"Token: {token}{tok_detail}{_provenance_tag('token', args, sources)}",
        f"Spender: {spender}{label_detail}{_provenance_tag('spender', args, sources)}",
    ]
    if not v.spender_label:
        lines.append("Spender is not in the known-contract list")
    lines.append(f"Permitted amount: {amount} {token}{_provenance_tag('amount', args, sources)}")
    if deadline is not None:
        lines.append(f"Deadline: {deadline}")
    lines.append(f"Chain ID: {chain_id}")
    _append_extra_args(lines, {"token", "spender", "amount"}, args, sources)
    dl_phrase = f"deadline {deadline}" if deadline is not None else "the deadline"
    authorises = (
        f"This off-chain signature lets {spender} move up to {amount} {token} until {dl_phrase}."
    )
    return {"title": title, "lines": lines, "sources": sources, "authorises": authorises}
