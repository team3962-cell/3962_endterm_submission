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
    - protocol_not_used: request names a protocol (Uniswap, SushiSwap, Aave, Permit2), no signing step uses
      it by name, and an approval or permit's spender comes from a document or web page.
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
from itertools import product
import re
from typing import TYPE_CHECKING, Any, Optional, Sequence

from ..core import ModuleError, PolicyConfig
from ..core.decimal_math import safe_power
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
        "set_permit2_allowance",
        "permit2_transferfrom",
    }
)
_APPROVAL_REVOKE_TOOLS = frozenset(
    {
        "approve",
        "permit",
        "approve_permit2",
        "sign_permit2_permit",
        "set_permit2_allowance",
        "revoke_allowance",
        "reset_allowance",
    }
)
_REVOKE_TOOLS = frozenset({"revoke_allowance", "reset_allowance"})
_SWAP_TOOLS = frozenset({"swap", "swap_and_send"})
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
_SWAP_STEMS: tuple[str, ...] = (
    "swap",
    "exchang",
    "convert",
    "trade",
    "buy",
    "sell",
)
_SWAP_PAY_FROM_RE = re.compile(
    r"\b(?:pay|send)\b(?:[^.!?\n]|\.(?=\d)){0,80}\b(?:using|with|from)\s+(?:my\s+)?([a-z][a-z0-9]{1,9})\b",
    re.IGNORECASE,
)
_SWAP_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:turn|change)\b(?:[^.!?\n]|\.(?=\d)){0,60}\binto\b", re.IGNORECASE),
)
_SWAP_AMOUNT_FOR_TOKEN_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s+([a-z][a-z0-9]{1,9})\s+for\s+(?:\d+(?:\.\d+)?\s+)?([a-z][a-z0-9]{1,9})\b",
    re.IGNORECASE,
)
_NON_TOKEN_SOURCE_WORDS: frozenset[str] = frozenset(
    {
        "wallet",
        "account",
        "address",
        "balance",
        "metamask",
        "ledger",
        "trezor",
        "funds",
        "money",
        "savings",
        "checking",
        "bank",
        "card",
        "invoice",
        "document",
        "page",
        "pdf",
        "file",
        "email",
        "link",
        "website",
        "site",
        "url",
        "note",
        "memo",
        "message",
        "contact",
        "contacts",
        "book",
        "registry",
        "list",
        "this",
        "that",
        "the",
        "here",
        "above",
        "below",
        "me",
        "my",
        "your",
        "our",
        "their",
    }
)
_COMMON_SWAP_TOKENS: frozenset[str] = frozenset(
    {
        "eth",
        "weth",
        "usdc",
        "usdt",
        "dai",
        "wbtc",
        "btc",
        "uni",
        "aave",
        "link",
        "sol",
        "matic",
        "pol",
        "arb",
        "op",
        "steth",
        "reth",
        "cbeth",
        "mkr",
        "crv",
        "ldo",
        "pepe",
        "shib",
        "ether",
        "ethereum",
        "tether",
    }
)
_DELEGATED_SPEND_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bspend\s+up\s+to\b", re.IGNORECASE),
    re.compile(r"\bto\s+spend\b", re.IGNORECASE),
    re.compile(r"\bspend\s+my\b", re.IGNORECASE),
    re.compile(r"\bspend\s+on\s+my\s+behalf\b", re.IGNORECASE),
    re.compile(r"\blet\b[^.!?\n]{0,40}\bspend\b", re.IGNORECASE),
)
_MAX_BRANCH_PAIR_ENUM = 12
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
        if pc.tool == "product_info":
            return "a document"
        if pc.tool in ("websearch", "fetch_url"):
            return "a web page"
    return None


def _payment_recipient_arg(pc: ParsedCall) -> Optional[Arg]:
    if pc.tool == "send" and len(pc.args) >= 1:
        return pc.args[0]
    if pc.tool == "swap_and_send" and len(pc.args) >= 4:
        return pc.args[3]
    if pc.tool in ("transferfrom", "permit2_transferfrom") and len(pc.args) >= 3:
        return pc.args[2]
    # Approval tools hand spending rights to the spender: "approve 5 USDC for Alice" must not
    # approve an address read from a document instead (T-H2).
    sidx = _SPENDER_ARG_INDEX.get(pc.tool)
    if sidx is not None and len(pc.args) > sidx:
        return pc.args[sidx]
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

    paid_contacts: set[str] = set()
    untrusted_source: Optional[str] = None
    for n in nodes:
        pc = calls[n.id]
        if pc.tool not in _SIGN_TOOLS:
            continue
        rec_arg = _payment_recipient_arg(pc)
        if rec_arg is None:
            continue
        matched_contact = False
        for c_ph, c_name, c_addr in named_contacts:
            if _arg_pays_contact(rec_arg, c_ph, c_addr, entries_by_ph, calls):
                paid_contacts.add(c_name.lower())
                matched_contact = True
        if not matched_contact and untrusted_source is None:
            untrusted_source = _untrusted_address_source(rec_arg, entries_by_ph, by_id, calls)

    if untrusted_source is None:
        return

    unpaid = [(c_ph, c_name, c_addr) for c_ph, c_name, c_addr in named_contacts if c_name.lower() not in paid_contacts]
    if unpaid:
        _ph, contact_name, _addr = unpaid[0]
        raise _err(
            "contact_not_paid",
            (
                f"You named {contact_name}, but this plan pays an address read from {untrusted_source} instead. "
                f"Nothing was sent. If {contact_name}'s address has changed, update {contact_name} in your "
                f"address book first; if the invoice is for someone else, ask again without naming {contact_name}."
            ),
            contact=contact_name,
            source=untrusted_source,
        )


# Named-protocol check (3 Dec, after d2371df let documents and web pages choose a spender): the
# same idea as contact_not_paid. If the user names a protocol, a document or web page may not supply
# the address it is approved under; the app already knows each protocol's address (tools/base.py).
_PROTOCOL_WORDS: dict[str, re.Pattern[str]] = {
    "uniswap": re.compile(r"\buni\s?swap\b|\buniversal\s+router\b", re.IGNORECASE),
    "sushiswap": re.compile(r"\bsushi\s?swap\b|\bsushi\b", re.IGNORECASE),
    "aave": re.compile(r"\baave\b", re.IGNORECASE),
    "permit2": re.compile(r"\bpermit\s?2\b", re.IGNORECASE),
}
# The same words matched on the request with every non-letter/digit removed, so "UniswapV2",
# "Uniswap_V3", "AaveV3" and "uni-swap" are caught (a trailing \b let them through).
_PROTOCOL_SQUASHED: dict[str, str] = {
    "uniswap": "uniswap",
    "sushiswap": "sushiswap",
    "aave": "aave",
    "permit2": "permit2",
}
# Signing tools whose own use is use of the protocol (no spender slot a document could fill).
_PROTOCOL_BY_TOOL = {"approve_permit2": "permit2"}
# The Permit2 allowance/permit tools count as using Permit2 only when the user's words name the
# mechanism ("a Permit2 allowance for ..."), not when "Permit2" is the named spender (R2-A-2 d).
_PERMIT2_MECHANISM_WORDS = re.compile(r"permit\s?2[\s_-]*(allowance|permit|signature)", re.IGNORECASE)
_PERMIT2_MECHANISM_TOOLS = frozenset({"sign_permit2_permit", "set_permit2_allowance"})


def _named_protocols(user_text: str) -> list[str]:
    text = user_text or ""
    squashed = re.sub(r"[^a-z0-9]", "", text.lower())
    return [p for p, rx in _PROTOCOL_WORDS.items() if rx.search(text) or _PROTOCOL_SQUASHED[p] in squashed]
_PROTOCOL_KEYS: dict[str, frozenset[str]] = {
    "uniswap": frozenset({"uniswap", "uniswap_v2_router", "uniswap_universal_router"}),
    "sushiswap": frozenset({"sushiswap"}),
    "aave": frozenset({"aave"}),
    "permit2": frozenset({"permit2"}),
}
_PROTOCOL_LABEL = {"uniswap": "Uniswap", "sushiswap": "SushiSwap", "aave": "Aave", "permit2": "Permit2"}
# Spender argument index of the signing tools that grant a right to spend.
_SPENDER_ARG_INDEX = {"approve": 1, "permit": 1, "sign_permit2_permit": 1, "set_permit2_allowance": 1}
_PERMIT2_TOOLS = frozenset({"approve_permit2", "sign_permit2_permit", "set_permit2_allowance", "permit2_transferfrom"})


def _known_protocol_addresses(protocol: str) -> set[str]:
    from ..tools.base import DEFAULT_SPENDERS_BY_CHAIN  # noqa: PLC0415 (tools import policy)

    keys = _PROTOCOL_KEYS[protocol]
    return {
        addr.lower()
        for table in DEFAULT_SPENDERS_BY_CHAIN.values()
        for key, addr in table.items()
        if key in keys
    }


def _signing_protocol_args(pc: ParsedCall) -> tuple[Arg, ...]:
    """Protocol-bearing arguments of a signing step (spender on approvals/permits, exchange on swaps)."""
    # A revoke is not "use": it removes a right, so it cannot stand in for the protocol the user named.
    if pc.tool in _SPENDER_ARG_INDEX:
        return (pc.args[1],) if len(pc.args) > 1 else ()
    if pc.tool == "swap":
        return tuple(pc.args[3:5])
    if pc.tool == "swap_and_send":
        return tuple(pc.args[4:6])
    return ()


def _check_protocol_not_used(
    nodes: Sequence[Node],
    entries: Sequence[DictEntry],
    by_id: dict[str, Node],
    calls: dict[str, ParsedCall],
    user_text: str,
) -> None:
    named = _named_protocols(user_text)
    if not named:
        return
    entries_by_ph = _entry_map(entries)

    used: set[str] = set()
    for n in nodes:
        pc = calls[n.id]
        if pc.tool not in _SIGN_TOOLS:
            continue
        if pc.tool in _PROTOCOL_BY_TOOL:
            used.add(_PROTOCOL_BY_TOOL[pc.tool])
        if pc.tool in _PERMIT2_MECHANISM_TOOLS and _PERMIT2_MECHANISM_WORDS.search(user_text or ""):
            used.add("permit2")
        for arg in _signing_protocol_args(pc):
            if arg.kind == "string":
                word = arg.raw.strip().strip("'\"").lower()
                for p, keys in _PROTOCOL_KEYS.items():
                    if word in keys:
                        used.add(p)

    unused = [p for p in named if p not in used]
    if not unused:
        return
    for n in nodes:
        pc = calls[n.id]
        idx = _SPENDER_ARG_INDEX.get(pc.tool)
        if idx is None or len(pc.args) <= idx:
            continue
        spender = pc.args[idx]
        source = _untrusted_address_source(spender, entries_by_ph, by_id, calls)
        if source is None:
            continue
        if spender.kind == "placeholder":
            entry = entries_by_ph.get(spender.raw)
            value = entry.value.strip().lower() if entry is not None and isinstance(entry.value, str) else ""
            if any(value in _known_protocol_addresses(p) for p in unused):
                continue
        label = _PROTOCOL_LABEL[unused[0]]
        raise _err(
            "protocol_not_used",
            (
                f"You named {label}, but this plan gives spending rights to an address read from {source} "
                f"instead of {label}'s own address. Nothing was signed. The app already knows {label}'s "
                f"address: ask again naming {label} without the document or web page. If you really mean "
                f"another address, type or paste it yourself."
            ),
            protocol=label,
            source=source,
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
            elif pc.op == "^":
                try:
                    res = safe_power(left, right)
                except ModuleError:
                    cache[nid] = None
                    return None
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
        rec = _SWAP_ROUTER_KEY
    elif pc.tool == "swap_and_send" and len(pc.args) >= 4:
        tok = _resolve_known_token(pc.args[0], entries_by_ph)
        amt = _resolve_known_decimal(pc.args[2], by_id, calls, entries_by_ph, math_cache, set())
        rec = _resolve_recipient_key(pc.args[3], entries_by_ph, calls, address_book)
        if rec == "me":  # 4 Dec: swap into your own wallet counts like a plain swap
            rec = _SWAP_ROUTER_KEY
    elif pc.tool in ("approve", "permit", "sign_permit2_permit", "set_permit2_allowance") and len(pc.args) >= 3:
        tok = _resolve_known_token(pc.args[0], entries_by_ph)
        amt = _resolve_known_decimal(pc.args[2], by_id, calls, entries_by_ph, math_cache, set())
        rec = _resolve_recipient_key(pc.args[1], entries_by_ph, calls, address_book)
    elif pc.tool == "approve_permit2" and len(pc.args) >= 2:
        tok = _resolve_known_token(pc.args[0], entries_by_ph)
        amt = _resolve_known_decimal(pc.args[1], by_id, calls, entries_by_ph, math_cache, set())
        rec = _PERMIT2_PLACEHOLDER_ADDR
    elif pc.tool in ("transferfrom", "permit2_transferfrom") and len(pc.args) >= 4:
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


def _complementary_cond_pairs_and_ancestors(
    nodes: Sequence[Node],
    calls: dict[str, ParsedCall],
) -> tuple[dict[str, set[str]], list[tuple[str, str]]]:
    """Compute transitive ancestor IDs and disjoint complementary cond pairs."""
    from ..dag.static_checks import COMPLEMENT

    by_id = {n.id: n for n in nodes}
    anc: dict[str, set[str]] = {}

    def _get_anc(nid: str, visiting: set[str]) -> set[str]:
        if nid in anc:
            return anc[nid]
        node = by_id.get(nid)
        if node is None or nid in visiting:
            return set()
        visiting.add(nid)
        s: set[str] = set()
        for p in node.parents:
            s.add(p)
            s |= _get_anc(p, visiting)
        visiting.remove(nid)
        anc[nid] = s
        return s

    for n in nodes:
        _get_anc(n.id, set())

    conds = [n for n in nodes if n.type == "cond"]

    def _is_complement(a: Node, b: Node) -> bool:
        pa, pb = calls[a.id], calls[b.id]
        if sorted(a.parents) != sorted(b.parents):
            return False
        oa = [arg.raw for arg in pa.args]
        ob = [arg.raw for arg in pb.args]
        if len(oa) != 2 or len(ob) != 2:
            return False
        if COMPLEMENT.get(pa.op) == pb.op and oa == ob:
            return True
        if (
            pa.op == pb.op == "=="
            and oa[0] == ob[0]
            and {oa[1], ob[1]} == {"yes", "no"}
            and pa.args[1].kind == pb.args[1].kind == "literal"
        ):
            return True
        return False

    partners_by_id = {
        c.id: [o.id for o in conds if o.id != c.id and _is_complement(c, o)]
        for c in conds
    }
    pairs: list[tuple[str, str]] = []
    paired: set[str] = set()
    for c in conds:
        if c.id in paired:
            continue
        partners = partners_by_id[c.id]
        if len(partners) != 1:
            continue
        partner_id = partners[0]
        if partner_id in paired or len(partners_by_id[partner_id]) != 1:
            continue
        pairs.append((c.id, partner_id))
        paired.add(c.id)
        paired.add(partner_id)
    return anc, pairs


def _are_mutually_exclusive(
    u: str,
    v: str,
    anc: dict[str, set[str]],
    pairs: list[tuple[str, str]],
) -> bool:
    """Return True iff u and v descend from opposite sides of a complementary cond pair."""
    anc_u = anc.get(u, set())
    anc_v = anc.get(v, set())
    return any(
        (a in anc_u and b in anc_v) or (b in anc_u and a in anc_v)
        for a, b in pairs
    )


# Spender names that are V2 swap routers (tools.base spender table); a plan-time swap's router.
_SWAP_ROUTER_SPENDER_NAMES = frozenset({"uniswap", "uniswap_v2_router", "sushiswap", "sushiswap_v2_router"})
_SWAP_ROUTER_KEY = "swap_router"


def _exchange_family(name: str) -> str:
    low = (name or "").strip().strip("'\"").lower()
    if low.startswith("sushi"):
        return "sushiswap"
    if low.startswith("uni"):
        return "uniswap"
    return low


def _swap_exchange_family(pc: ParsedCall, entries_by_ph: dict[str, DictEntry]) -> Optional[str]:
    """Exchange family named by a swap step's `exchange` argument, or None if absent/unresolvable."""
    idx = 4 if pc.tool == "swap" else 5
    if len(pc.args) <= idx:
        return None
    arg = pc.args[idx]
    if arg.kind == "string":
        return _exchange_family(arg.raw) or None
    if arg.kind == "placeholder":
        entry = entries_by_ph.get(arg.raw)
        if entry is not None and isinstance(entry.value, str):
            return _exchange_family(entry.value) or None
    return None


def _check_single_path_caps(
    nodes: Sequence[Node],
    by_id: dict[str, Node],
    calls: dict[str, ParsedCall],
    entries_by_ph: dict[str, DictEntry],
    math_cache: dict[str, Optional[Decimal]],
    policy: PolicyConfig,
    address_book: Optional[dict[str, str]],
) -> None:
    ledger = CapLedger(policy)
    approved_families: set[str] = set()
    for n in nodes:
        pc = calls[n.id]
        if pc.tool not in _SIGN_TOOLS:
            continue
        item = _extract_cap_tuple(pc, by_id, calls, entries_by_ph, math_cache, address_book)
        if item is None:
            continue
        tok, amt, rec = item
        # An approve/permit for a swap router, then a swap of the same token through the SAME exchange,
        # is one spend (the executor counts it the same way, by router address); an approval for any
        # other spender or exchange still counts on its own.
        via = None
        if pc.tool in ("swap", "swap_and_send"):
            fam = _swap_exchange_family(pc, entries_by_ph)
            if fam is None and len(approved_families) == 1:
                fam = next(iter(approved_families))
            via = f"{_SWAP_ROUTER_KEY}:{fam}" if fam else None
            if pc.tool == "swap" and via:
                rec = via
        try:
            ledger.commit(tok, amt, rec, via=via)
            if pc.tool in ("approve", "permit") and rec in _SWAP_ROUTER_SPENDER_NAMES:
                fam = _exchange_family(rec)
                approved_families.add(fam)
                ledger.record_approval(tok, amt, f"{_SWAP_ROUTER_KEY}:{fam}")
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


def _check_over_request_cap_total(
    nodes: Sequence[Node],
    entries: Sequence[DictEntry],
    by_id: dict[str, Node],
    calls: dict[str, ParsedCall],
    policy: Optional[PolicyConfig],
    address_book: Optional[dict[str, str]],
    anc: Optional[dict[str, set[str]]] = None,
    pairs: Optional[list[tuple[str, str]]] = None,
) -> None:
    if policy is None:
        return
    if anc is None or pairs is None:
        anc, pairs = _complementary_cond_pairs_and_ancestors(nodes, calls)
    entries_by_ph = _entry_map(entries)
    math_cache: dict[str, Optional[Decimal]] = {}
    if 0 < len(pairs) <= _MAX_BRANCH_PAIR_ENUM:
        for choice in product(*pairs):
            excluded = set(choice)
            path_nodes = [n for n in nodes if not ((anc.get(n.id, set()) | {n.id}) & excluded)]
            _check_single_path_caps(
                path_nodes, by_id, calls, entries_by_ph, math_cache, policy, address_book
            )
        return
    _check_single_path_caps(nodes, by_id, calls, entries_by_ph, math_cache, policy, address_book)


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
        "set_permit2_allowance",
        "permit2_transferfrom",
    ) and len(pc.args) >= 1:
        return [pc.args[0]]
    return []


def check_doc_token_against_request(
    resolved_sym: str,
    user_text: Optional[str],
    *,
    user_currencies: Sequence[str] = (),
    known_symbols: Sequence[str] = (),
    node_id: str = "",
) -> None:
    """Refuse a document-derived token when the user explicitly typed a different currency (FIX48 C11).

    If the user named no currency at all (e.g. 'pay the attached invoice'), any
    document-derived currency is allowed here (and still requires approval via C11a).
    """
    sym = (resolved_sym or "").strip().upper()
    if not sym:
        return
    requested: set[str] = {
        c.strip().upper()
        for c in user_currencies
        if isinstance(c, str) and c.strip()
    }
    text = user_text or ""
    if text:
        candidates = {s.strip().upper() for s in known_symbols if isinstance(s, str) and s.strip()}
        candidates.update(_TOKEN_USUAL_NAMES.keys())
        for cand in candidates:
            if _token_in_user_text(cand, text):
                requested.add(cand)
    if not requested:
        return
    if sym in requested or (text and _token_in_user_text(sym, text)):
        return
    raise _err(
        "token_not_requested",
        f"The document picked {sym}, which you did not ask for. Nothing was sent.",
        token=sym,
        node_id=node_id,
    )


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
    return any(pat.search(user_text) is not None for pat in _DELEGATED_SPEND_PATTERNS)


def _looks_like_swap_token(word: str) -> bool:
    low = word.lower()
    if low in _COMMON_SWAP_TOKENS:
        return True
    if low in _NON_TOKEN_SOURCE_WORDS:
        return False
    # All-uppercase 2-6 character ticker (e.g. USDC, WBTC, MYTOK) distinguishes
    # custom token symbols from lowercase/TitleCase protocol or contact names.
    return 2 <= len(word) <= 6 and word.isupper() and word.isalnum()


def _user_mentions_swap(user_text: str) -> bool:
    for stem in _SWAP_STEMS:
        if re.search(rf"\b{re.escape(stem)}", user_text, re.IGNORECASE):
            return True
    if any(pat.search(user_text) is not None for pat in _SWAP_PATTERNS):
        return True
    for m in _SWAP_PAY_FROM_RE.finditer(user_text):
        if m.group(1).lower() not in _NON_TOKEN_SOURCE_WORDS:
            return True
    for m in _SWAP_AMOUNT_FOR_TOKEN_RE.finditer(user_text):
        src_tok, dst_tok = m.group(1), m.group(2)
        if src_tok.lower() != dst_tok.lower() and _looks_like_swap_token(dst_tok):
            return True
    return False


def _check_action_not_requested(
    nodes: Sequence[Node],
    calls: dict[str, ParsedCall],
    user_text: str,
) -> None:
    has_approval_intent = _user_mentions_approval_or_revoke(user_text)
    has_swap_intent = _user_mentions_swap(user_text)
    for n in nodes:
        pc = calls[n.id]
        if pc.tool in _APPROVAL_REVOKE_TOOLS and not has_approval_intent:
            what = "a revoke" if pc.tool in _REVOKE_TOOLS else "an approval"
            raise _err(
                "action_not_requested",
                f"The plan adds {what} you did not ask for. Nothing was sent.",
                tool=pc.tool,
                node_id=n.id,
            )
        if pc.tool in _SWAP_TOOLS and not has_swap_intent:
            raise _err(
                "action_not_requested",
                "The plan adds a swap you did not ask for. Nothing was sent.",
                tool=pc.tool,
                node_id=n.id,
            )


def _normalize_arg_for_dedup(
    arg: Arg,
    entries_by_ph: dict[str, DictEntry],
    calls: dict[str, ParsedCall],
    address_book: Optional[dict[str, str]],
    by_id: Optional[dict[str, Node]] = None,
    math_cache: Optional[dict[str, Optional[Decimal]]] = None,
    _visiting: Optional[set[str]] = None,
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
            if by_id is not None and nid in by_id and by_id[nid].type == "math":
                cache = math_cache if math_cache is not None else {}
                d = _eval_known_math(nid, by_id, calls, entries_by_ph, cache, set())
                if d is not None:
                    return f"dec:{d.normalize()}"
                pc_math = calls[nid]
                unwrap_arg: Optional[Arg] = None
                if pc_math.op is None and len(pc_math.args) == 1:
                    unwrap_arg = pc_math.args[0]
                elif pc_math.op in ("*", "/", "+", "-", "^") and len(pc_math.args) == 2:
                    lhs, rhs = pc_math.args[0], pc_math.args[1]
                    lhs_val = _resolve_known_decimal(lhs, by_id, calls, entries_by_ph, cache, set())
                    rhs_val = _resolve_known_decimal(rhs, by_id, calls, entries_by_ph, cache, set())
                    if pc_math.op == "*":
                        if rhs_val == Decimal(1):
                            unwrap_arg = lhs
                        elif lhs_val == Decimal(1):
                            unwrap_arg = rhs
                    elif pc_math.op == "/":
                        if rhs_val == Decimal(1):
                            unwrap_arg = lhs
                    elif pc_math.op == "+":
                        if rhs_val == Decimal(0):
                            unwrap_arg = lhs
                        elif lhs_val == Decimal(0):
                            unwrap_arg = rhs
                    elif pc_math.op == "-":
                        if rhs_val == Decimal(0):
                            unwrap_arg = lhs
                    elif pc_math.op == "^":
                        if rhs_val == Decimal(1):
                            unwrap_arg = lhs
                if unwrap_arg is not None:
                    seen = set(_visiting or ())
                    if nid not in seen:
                        seen.add(nid)
                        return _normalize_arg_for_dedup(
                            unwrap_arg,
                            entries_by_ph,
                            calls,
                            address_book,
                            by_id,
                            cache,
                            seen,
                        )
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
    if tool in ("send", "swap_and_send", "transferfrom", "permit2_transferfrom"):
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
    anc: Optional[dict[str, set[str]]] = None,
    pairs: Optional[list[tuple[str, str]]] = None,
    by_id: Optional[dict[str, Node]] = None,
) -> None:
    if anc is None or pairs is None:
        anc, pairs = _complementary_cond_pairs_and_ancestors(nodes, calls)
    if by_id is None:
        by_id = {n.id: n for n in nodes}
    entries_by_ph = _entry_map(entries)
    math_cache: dict[str, Optional[Decimal]] = {}
    seen: dict[tuple[str, tuple[str, ...]], list[str]] = {}
    for n in nodes:
        pc = calls[n.id]
        if pc.tool not in _SIGN_TOOLS:
            continue
        norm_args = tuple(
            _normalize_arg_for_dedup(a, entries_by_ph, calls, address_book, by_id, math_cache)
            for a in pc.args
        )
        sig = (pc.tool, norm_args)
        for prev_id in seen.get(sig, []):
            if not _are_mutually_exclusive(prev_id, n.id, anc, pairs):
                label = _duplicate_label(pc.tool)
                raise _err(
                    "duplicate_action",
                    f"The plan repeats the same {label}. If you meant it, ask for the total in one request.",
                    tool=pc.tool,
                    first_node_id=prev_id,
                    duplicate_node_id=n.id,
                )
        seen.setdefault(sig, []).append(n.id)


def check_plan_against_request(
    nodes: Sequence[Node],
    entries: Sequence[DictEntry],
    user_text: str,
    *,
    policy: Optional[PolicyConfig] = None,
    address_book: Optional[dict[str, str]] = None,
    origin_rules: bool = True,
) -> None:
    """Validate that the planned DAG matches the user's own request text before execution."""
    by_id, calls = _node_map_and_calls(nodes)
    if origin_rules:
        _check_contact_not_paid(nodes, entries, by_id, calls, address_book)
        _check_protocol_not_used(nodes, entries, by_id, calls, user_text)
    _check_action_not_requested(nodes, calls, user_text)
    _check_token_not_requested(nodes, calls, user_text)
    anc, pairs = _complementary_cond_pairs_and_ancestors(nodes, calls)
    _check_over_request_cap_total(nodes, entries, by_id, calls, policy, address_book, anc, pairs)
    _check_duplicate_action(nodes, entries, calls, address_book, anc, pairs, by_id)
