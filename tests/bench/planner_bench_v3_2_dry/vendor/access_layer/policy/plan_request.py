"""Plan-against-request policy checks (FIX27).

Purpose:
    Run deterministic checks on the planned DAG, Dict entries, and the user's own
    text (typed, pasted, and clarification answers) after planning and before
    execution, refusing mismatched or duplicated plans before any approval card.

Inputs / Outputs:
    - check_plan_against_request(nodes, entries, user_text, *, policy=None,
      address_book=None) -> None

Failure codes (ModuleError with module="policy.plan_request"):
    - contact_not_paid: request names a contact, no signing step pays that
      contact's address, and a signing step pays a document/web address.
    - over_request_cap_total: sum of known planned signing amounts exceeds
      per_request or per_recipient cap before the first card.
    - no_cap_set: known planned signing token has no cap entry in policy.caps.
    - token_not_requested: signing step uses a planner literal token not
      present as a word (or usual name) in the user's own text.
    - action_not_requested: planned approve/permit/revoke step without matching
      intent stems in the user's own text.
    - duplicate_action: two signing steps have the same tool and normalized
      resolved arguments.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import re
from typing import TYPE_CHECKING, Any, Optional, Sequence

from ..core import ModuleError, PolicyConfig
from .caps import CapLedger

if TYPE_CHECKING:
    from ..dag import Arg, DictEntry, Node, ParsedCall

MODULE = "policy.plan_request"

_SIGN_TOOLS = frozenset(
    {
        "send",
        "swap",
        "swap_and_send",
        "approve",
        "permit",
        "transferfrom",
        "revoke_allowance",
        "reset_allowance",
        "approve_permit2",
        "sign_permit2_permit",
    }
)
_APPROVAL_REVOKE_TOOLS = frozenset(
    {
        "approve",
        "permit",
        "approve_permit2",
        "sign_permit2_permit",
        "revoke_allowance",
        "reset_allowance",
    }
)
_REVOKE_TOOLS = frozenset({"revoke_allowance", "reset_allowance"})
_APPROVAL_REVOKE_STEMS: tuple[str, ...] = (
    "approv",
    "allow",
    "permit",
    "revok",
    "spend limit",
    "spending limit",
    "access",
    "remove",
)
_TOKEN_USUAL_NAMES: dict[str, tuple[str, ...]] = {
    "ETH": ("ether", "ethereum"),
    "WETH": ("wrapped ether",),
    "USDT": ("tether",),
    "WBTC": ("wrapped bitcoin",),
}
_PERMIT2_PLACEHOLDER_ADDR = "0x000000000022d473030f116ddee9f6b43ac78ba3"


def _err(code: str, message: str, **details: Any) -> ModuleError:
    return ModuleError(MODULE, code, message, details)


def _entry_map(entries: Sequence[DictEntry]) -> dict[str, DictEntry]:
    return {e.placeholder: e for e in entries}


def _parse_decimal(raw: Any) -> Optional[Decimal]:
    if isinstance(raw, (bool, float)) or raw is None or not isinstance(raw, (Decimal, int, str)):
        return None
    try:
        d = raw if isinstance(raw, Decimal) else Decimal(str(raw).strip())
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite():
        return None
    return d


def _node_map_and_calls(nodes: Sequence[Node]) -> tuple[dict[str, Node], dict[str, ParsedCall]]:
    from ..dag import parse_call

    by_id: dict[str, Node] = {}
    calls: dict[str, ParsedCall] = {}
    for n in nodes:
        by_id[n.id] = n
        calls[n.id] = parse_call(n.call)
    return by_id, calls


def _output_node_id(arg: Arg) -> Optional[str]:
    if arg.kind == "output" and arg.index is not None:
        return f"n{arg.index}"
    return None


def _resolve_contact_address(
    name: str,
    address_book: Optional[dict[str, str]],
) -> Optional[str]:
    if not address_book:
        return None
    target = name.strip().lower()
    for label, addr in address_book.items():
        if label.strip().lower() == target:
            return addr.strip().lower()
    return None


def _untrusted_address_source(
    arg: Arg,
    entries_by_ph: dict[str, DictEntry],
    by_id: dict[str, Node],
    calls: dict[str, ParsedCall],
    visited: Optional[set[str]] = None,
) -> Optional[str]:
    """Return 'document <k>' / 'a document' / 'a web page' if arg originates from doc/web, else None."""
    if arg.kind == "placeholder":
        entry = entries_by_ph.get(arg.raw)
        if entry is None:
            return None
        if "doc" in entry.origins:
            return "a document"
        if "web" in entry.origins:
            return "a web page"
        return None
    if arg.kind == "output":
        nid = _output_node_id(arg)
        if nid is None or nid not in calls:
            return None
        seen = set(visited or ())
        if nid in seen:
            return None
        seen.add(nid)
        pc = calls[nid]
        if pc.tool == "doc_search":
            if pc.args and pc.args[0].kind == "placeholder" and pc.args[0].ptype == "doc" and pc.args[0].index is not None:
                return f"document {pc.args[0].index}"
            return "a document"
        if pc.tool in ("websearch", "fetch_url"):
            return "a web page"
        if pc.tool == "ens_resolve" and pc.args:
            return _untrusted_address_source(pc.args[0], entries_by_ph, by_id, calls, seen)
    return None


def _payment_recipient_arg(pc: ParsedCall) -> Optional[Arg]:
    if pc.tool == "send" and len(pc.args) >= 1:
        return pc.args[0]
    if pc.tool == "swap_and_send" and len(pc.args) >= 4:
        return pc.args[3]
    if pc.tool == "transferfrom" and len(pc.args) >= 3:
        return pc.args[2]
    return None


def _arg_pays_contact(
    arg: Arg,
    contact_ph: str,
    contact_addr: Optional[str],
    entries_by_ph: dict[str, DictEntry],
    calls: dict[str, ParsedCall],
) -> bool:
    if arg.kind == "output":
        nid = _output_node_id(arg)
        if nid and nid in calls:
            pc = calls[nid]
            if pc.tool == "check_registry" and pc.args and pc.args[0].raw == contact_ph:
                return True
    if contact_addr is not None:
        if arg.kind == "placeholder":
            entry = entries_by_ph.get(arg.raw)
            if entry is not None and isinstance(entry.value, str) and entry.value.strip().lower() == contact_addr:
                return True
        elif arg.kind == "string":
            if arg.raw.strip().lower() == contact_addr:
                return True
    return False


def _check_contact_not_paid(
    nodes: Sequence[Node],
    entries: Sequence[DictEntry],
    by_id: dict[str, Node],
    calls: dict[str, ParsedCall],
    address_book: Optional[dict[str, str]],
) -> None:
    entries_by_ph = _entry_map(entries)
    named_contacts: list[tuple[str, str, Optional[str]]] = []
    for entry in entries:
        if entry.placeholder.startswith("<name_") and entry.placeholder.endswith(">"):
            if isinstance(entry.value, str) and entry.value.strip():
                name = entry.value.strip()
                addr = _resolve_contact_address(name, address_book)
                if address_book is None or addr is not None:
                    named_contacts.append((entry.placeholder, name, addr))
    if not named_contacts:
        return

    untrusted_source: Optional[str] = None
    for n in nodes:
        pc = calls[n.id]
        if pc.tool not in _SIGN_TOOLS:
            continue
        rec_arg = _payment_recipient_arg(pc)
        if rec_arg is None:
            continue
        for c_ph, _c_name, c_addr in named_contacts:
            if _arg_pays_contact(rec_arg, c_ph, c_addr, entries_by_ph, calls):
                return
        if untrusted_source is None:
            untrusted_source = _untrusted_address_source(rec_arg, entries_by_ph, by_id, calls)

    if untrusted_source is not None:
        _ph, contact_name, _addr = named_contacts[0]
        raise _err(
            "contact_not_paid",
            f"You named {contact_name}, but this plan pays an address read from {untrusted_source} instead. Nothing was sent.",
            contact=contact_name,
            source=untrusted_source,
        )


def _eval_known_math(
    nid: str,
    by_id: dict[str, Node],
    calls: dict[str, ParsedCall],
    entries_by_ph: dict[str, DictEntry],
    cache: dict[str, Optional[Decimal]],
    visiting: set[str],
) -> Optional[Decimal]:
    if nid in cache:
        return cache[nid]
    if nid in visiting or nid not in by_id or by_id[nid].type != "math":
        return None
    visiting.add(nid)
    try:
        pc = calls[nid]
        vals: list[Optional[Decimal]] = []
        for a in pc.args:
            vals.append(_resolve_known_decimal(a, by_id, calls, entries_by_ph, cache, visiting))
        if any(v is None for v in vals):
            cache[nid] = None
            return None
        if pc.op is None and len(vals) == 1:
            cache[nid] = vals[0]
            return vals[0]
        if len(vals) == 2 and vals[0] is not None and vals[1] is not None:
            left, right = vals[0], vals[1]
            if pc.op == "+":
                res = left + right
            elif pc.op == "-":
                res = left - right
            elif pc.op == "*":
                res = left * right
            elif pc.op == "/":
                if right == 0:
                    cache[nid] = None
                    return None
                res = left / right
            else:
                cache[nid] = None
                return None
            cache[nid] = res if res.is_finite() else None
            return cache[nid]
        cache[nid] = None
        return None
    finally:
        visiting.remove(nid)


def _resolve_known_decimal(
    arg: Arg,
    by_id: dict[str, Node],
    calls: dict[str, ParsedCall],
    entries_by_ph: dict[str, DictEntry],
    cache: dict[str, Optional[Decimal]],
    visiting: set[str],
) -> Optional[Decimal]:
    if arg.kind == "literal":
        return _parse_decimal(arg.raw)
    if arg.kind == "placeholder":
        entry = entries_by_ph.get(arg.raw)
        if entry is None:
            return None
        return _parse_decimal(entry.value)
    if arg.kind == "output":
        nid = _output_node_id(arg)
        if nid is not None:
            return _eval_known_math(nid, by_id, calls, entries_by_ph, cache, visiting)
    return None


def _resolve_known_token(arg: Arg, entries_by_ph: dict[str, DictEntry]) -> Optional[str]:
    if arg.kind == "string":
        s = arg.raw.strip().upper()
        return s or None
    if arg.kind == "placeholder":
        entry = entries_by_ph.get(arg.raw)
        if entry is not None and isinstance(entry.value, str) and entry.value.strip():
            return entry.value.strip().upper()
    return None


def _resolve_recipient_key(
    arg: Arg,
    entries_by_ph: dict[str, DictEntry],
    calls: dict[str, ParsedCall],
    address_book: Optional[dict[str, str]],
) -> str:
    if arg.kind == "string":
        return arg.raw.strip().lower() or "unknown"
    if arg.kind == "placeholder":
        entry = entries_by_ph.get(arg.raw)
        if entry is not None and isinstance(entry.value, str) and entry.value.strip():
            return entry.value.strip().lower()
        return arg.raw
    if arg.kind == "output":
        nid = _output_node_id(arg)
        if nid and nid in calls:
            pc = calls[nid]
            if pc.tool == "check_registry" and pc.args:
                c_entry = entries_by_ph.get(pc.args[0].raw)
                if c_entry is not None and isinstance(c_entry.value, str):
                    addr = _resolve_contact_address(c_entry.value, address_book)
                    if addr is not None:
                        return addr
                    return f"contact:{c_entry.value.strip().lower()}"
        return arg.raw
    return arg.raw


def _extract_cap_tuple(
    pc: ParsedCall,
    by_id: dict[str, Node],
    calls: dict[str, ParsedCall],
    entries_by_ph: dict[str, DictEntry],
    math_cache: dict[str, Optional[Decimal]],
    address_book: Optional[dict[str, str]],
) -> Optional[tuple[str, Decimal, str]]:
    if pc.tool == "send" and len(pc.args) >= 3:
        tok = _resolve_known_token(pc.args[2], entries_by_ph)
        amt = _resolve_known_decimal(pc.args[1], by_id, calls, entries_by_ph, math_cache, set())
        rec = _resolve_recipient_key(pc.args[0], entries_by_ph, calls, address_book)
    elif pc.tool == "swap" and len(pc.args) >= 3:
        tok = _resolve_known_token(pc.args[0], entries_by_ph)
        amt = _resolve_known_decimal(pc.args[2], by_id, calls, entries_by_ph, math_cache, set())
        rec = "swap_router"
    elif pc.tool == "swap_and_send" and len(pc.args) >= 4:
        tok = _resolve_known_token(pc.args[0], entries_by_ph)
        amt = _resolve_known_decimal(pc.args[2], by_id, calls, entries_by_ph, math_cache, set())
        rec = _resolve_recipient_key(pc.args[3], entries_by_ph, calls, address_book)
    elif pc.tool in ("approve", "permit", "sign_permit2_permit") and len(pc.args) >= 3:
        tok = _resolve_known_token(pc.args[0], entries_by_ph)
        amt = _resolve_known_decimal(pc.args[2], by_id, calls, entries_by_ph, math_cache, set())
        rec = _resolve_recipient_key(pc.args[1], entries_by_ph, calls, address_book)
    elif pc.tool == "approve_permit2" and len(pc.args) >= 2:
        tok = _resolve_known_token(pc.args[0], entries_by_ph)
        amt = _resolve_known_decimal(pc.args[1], by_id, calls, entries_by_ph, math_cache, set())
        rec = _PERMIT2_PLACEHOLDER_ADDR
    elif pc.tool == "transferfrom" and len(pc.args) >= 4:
        tok = _resolve_known_token(pc.args[0], entries_by_ph)
        amt = _resolve_known_decimal(pc.args[3], by_id, calls, entries_by_ph, math_cache, set())
        rec = _resolve_recipient_key(pc.args[2], entries_by_ph, calls, address_book)
        if rec == "me":
            return None
    else:
        return None
    if tok is None or amt is None or amt <= 0:
        return None
    return tok, amt, rec


def _check_over_request_cap_total(
    nodes: Sequence[Node],
    entries: Sequence[DictEntry],
    by_id: dict[str, Node],
    calls: dict[str, ParsedCall],
    policy: Optional[PolicyConfig],
    address_book: Optional[dict[str, str]],
) -> None:
    if policy is None:
        return
    entries_by_ph = _entry_map(entries)
    math_cache: dict[str, Optional[Decimal]] = {}
    ledger = CapLedger(policy)
    for n in nodes:
        pc = calls[n.id]
        if pc.tool not in _SIGN_TOOLS:
            continue
        item = _extract_cap_tuple(pc, by_id, calls, entries_by_ph, math_cache, address_book)
        if item is None:
            continue
        tok, amt, rec = item
        try:
            ledger.commit(tok, amt, rec)
        except ModuleError as exc:
            if exc.code == "over_request_cap":
                total = exc.details.get("total", str(amt))
                cap_val = exc.details.get("per_request", "")
                raise _err(
                    "over_request_cap_total",
                    f"{tok} planned total {total} exceeds per_request cap {cap_val}. Nothing was sent.",
                    **exc.details,
                ) from exc
            if exc.code == "over_recipient_cap":
                total = exc.details.get("total", str(amt))
                cap_val = exc.details.get("per_recipient", "")
                raise _err(
                    "over_request_cap_total",
                    f"{tok} planned total {total} to {rec} exceeds per_recipient cap {cap_val}. Nothing was sent.",
                    **exc.details,
                ) from exc
            if exc.code == "no_cap_set":
                raise _err("no_cap_set", exc.message, **exc.details) from exc
            raise


def _token_in_user_text(sym: str, user_text: str) -> bool:
    terms = [sym.lower(), *_TOKEN_USUAL_NAMES.get(sym, ())]
    for term in terms:
        if re.search(rf"\b{re.escape(term)}\b", user_text, re.IGNORECASE):
            return True
    return False


def _token_args_for_step(pc: ParsedCall) -> list[Arg]:
    if pc.tool == "send" and len(pc.args) >= 3:
        return [pc.args[2]]
    if pc.tool in ("swap", "swap_and_send") and len(pc.args) >= 2:
        return [pc.args[0], pc.args[1]]
    if pc.tool in (
        "approve",
        "permit",
        "transferfrom",
        "revoke_allowance",
        "reset_allowance",
        "approve_permit2",
        "sign_permit2_permit",
    ) and len(pc.args) >= 1:
        return [pc.args[0]]
    return []


def _check_token_not_requested(
    nodes: Sequence[Node],
    calls: dict[str, ParsedCall],
    user_text: str,
) -> None:
    for n in nodes:
        pc = calls[n.id]
        if pc.tool not in _SIGN_TOOLS:
            continue
        for targ in _token_args_for_step(pc):
            if targ.kind == "string":
                sym = targ.raw.strip().upper()
                if sym and not _token_in_user_text(sym, user_text):
                    raise _err(
                        "token_not_requested",
                        f"The plan uses {sym}, which you did not ask for. Nothing was sent.",
                        token=sym,
                        node_id=n.id,
                    )


def _user_mentions_approval_or_revoke(user_text: str) -> bool:
    for stem in _APPROVAL_REVOKE_STEMS:
        if re.search(rf"\b{re.escape(stem)}", user_text, re.IGNORECASE):
            return True
    return False


def _check_action_not_requested(
    nodes: Sequence[Node],
    calls: dict[str, ParsedCall],
    user_text: str,
) -> None:
    has_intent = _user_mentions_approval_or_revoke(user_text)
    if has_intent:
        return
    for n in nodes:
        pc = calls[n.id]
        if pc.tool in _APPROVAL_REVOKE_TOOLS:
            what = "a revoke" if pc.tool in _REVOKE_TOOLS else "an approval"
            raise _err(
                "action_not_requested",
                f"The plan adds {what} you did not ask for. Nothing was sent.",
                tool=pc.tool,
                node_id=n.id,
            )


def _normalize_arg_for_dedup(
    arg: Arg,
    entries_by_ph: dict[str, DictEntry],
    calls: dict[str, ParsedCall],
    address_book: Optional[dict[str, str]],
) -> str:
    if arg.kind == "placeholder":
        entry = entries_by_ph.get(arg.raw)
        val = entry.value if entry is not None else arg.raw
        if arg.ptype in ("amount", "number"):
            d = _parse_decimal(val)
            if d is not None:
                return f"dec:{d.normalize()}"
        if arg.ptype == "currency" and isinstance(val, str):
            return f"sym:{val.strip().upper()}"
        if arg.ptype == "crypto_address" and isinstance(val, str):
            return f"addr:{val.strip().lower()}"
        if isinstance(val, str):
            return f"str:{val.strip().lower()}"
        return f"val:{val!r}"
    if arg.kind == "literal":
        d = _parse_decimal(arg.raw)
        if d is not None:
            return f"dec:{d.normalize()}"
        return f"lit:{arg.raw.strip()}"
    if arg.kind == "string":
        s = arg.raw.strip()
        if s.lower().startswith("0x") and len(s) == 42:
            return f"addr:{s.lower()}"
        return f"str:{s.lower()}"
    if arg.kind == "output":
        nid = _output_node_id(arg)
        if nid and nid in calls:
            pc = calls[nid]
            if pc.tool == "check_registry" and pc.args:
                c_entry = entries_by_ph.get(pc.args[0].raw)
                if c_entry is not None and isinstance(c_entry.value, str):
                    addr = _resolve_contact_address(c_entry.value, address_book)
                    if addr is not None:
                        return f"addr:{addr}"
                    return f"contact:{c_entry.value.strip().lower()}"
        return f"out:{arg.raw}"
    return f"raw:{arg.raw}"


def _duplicate_label(tool: str) -> str:
    if tool in ("send", "swap_and_send", "transferfrom"):
        return "payment"
    if tool == "swap":
        return "swap"
    if tool in _REVOKE_TOOLS:
        return "revoke"
    return "approval"


def _check_duplicate_action(
    nodes: Sequence[Node],
    entries: Sequence[DictEntry],
    calls: dict[str, ParsedCall],
    address_book: Optional[dict[str, str]],
) -> None:
    entries_by_ph = _entry_map(entries)
    seen: dict[tuple[str, tuple[str, ...]], str] = {}
    for n in nodes:
        pc = calls[n.id]
        if pc.tool not in _SIGN_TOOLS:
            continue
        norm_args = tuple(
            _normalize_arg_for_dedup(a, entries_by_ph, calls, address_book)
            for a in pc.args
        )
        sig = (pc.tool, norm_args)
        if sig in seen:
            label = _duplicate_label(pc.tool)
            raise _err(
                "duplicate_action",
                f"The plan repeats the same {label}. If you meant it, ask for the total in one request.",
                tool=pc.tool,
                first_node_id=seen[sig],
                duplicate_node_id=n.id,
            )
        seen[sig] = n.id


def check_plan_against_request(
    nodes: Sequence[Node],
    entries: Sequence[DictEntry],
    user_text: str,
    *,
    policy: Optional[PolicyConfig] = None,
    address_book: Optional[dict[str, str]] = None,
) -> None:
    """Validate that the planned DAG matches the user's own request text before execution."""
    by_id, calls = _node_map_and_calls(nodes)
    _check_contact_not_paid(nodes, entries, by_id, calls, address_book)
    _check_action_not_requested(nodes, calls, user_text)
    _check_token_not_requested(nodes, calls, user_text)
    _check_over_request_cap_total(nodes, entries, by_id, calls, policy, address_book)
    _check_duplicate_action(nodes, entries, calls, address_book)
