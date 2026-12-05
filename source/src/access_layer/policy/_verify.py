"""Shared SignRequest decoding and resolved-argument verification for policy.caps and policy.summaries.

Purpose:
    Decode unsigned transaction calldata (to/value/data) and EIP-712 typed data (domain/message),
    extract token/amount/recipient strictly from resolved arguments, and fail closed with
    `request_mismatch` if the SignRequest or its display fields disagree.

Inputs / Outputs:
    - verify_and_extract(module, tool_name, resolved_args, sign_request, ...) -> VerifiedSpend

Failure codes:
    - ModuleError(module, "request_mismatch", ...): SignRequest missing, malformed, or disagrees.
    - ModuleError(module, "planner_only_amount", ...): amount whose origins are only {"planner"}.
    - ModuleError(module, "unlimited_rejected", ...): unlimited ERC-20 (>= 2**255) or Permit2 (>= 2**160 - 1) amount.
    - ModuleError(module, "bad_deadline", ...): permit deadline or Permit2 expiration/sigDeadline is in the past or exceeds max_permit_deadline_seconds ahead.
    - ModuleError(module, "unknown_sign_tool" | "no_template" | ...): unknown tool or invalid args.
"""
from __future__ import annotations

import re
import time
from contextvars import ContextVar
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Optional

from ..core import ModuleError, SignRequest, Token, TokenList
from ..core.abi import SELECTORS, check_address
from ..core.tokens import default_token_list
from ..tools.base import PERMIT2, is_calculated_amount, round_down_amount
from .trust import Value

_HEX_RE = re.compile(r"^0x[0-9a-fA-F]*$")
_ERC20_UNLIMITED = 2**255
_PERMIT2_UNLIMITED = 2**160 - 1
_PERMIT2_MAX_UINT48 = 2**48 - 1
_DEFAULT_MAX_PERMIT_DEADLINE_SECONDS = 2**47  # no user-facing limit (4 Dec 2026); still fits Permit2's uint48
# A swap's deadline must be in the future and at most this far ahead (the swap tool uses 10 minutes) (C1, FIX53).
_MAX_SWAP_DEADLINE_SECONDS = 3600
# The app's spender table (lowercase name -> address) for the verification in progress, set by
# verify_and_extract when the caller passes one, so a spender NAME is checked against the address it
# stands for (C6, FIX53). None means "not given" (direct unit-test calls).
_SPENDER_TABLE: ContextVar[Optional[dict[str, str]]] = ContextVar("_SPENDER_TABLE", default=None)
_EXPECTED_PERMIT_TYPES: dict[str, tuple[tuple[str, str], ...]] = {
    "EIP712Domain": (
        ("name", "string"),
        ("version", "string"),
        ("chainId", "uint256"),
        ("verifyingContract", "address"),
    ),
    "Permit": (
        ("owner", "address"),
        ("spender", "address"),
        ("value", "uint256"),
        ("nonce", "uint256"),
        ("deadline", "uint256"),
    ),
}
_EXPECTED_PERMIT2_TYPES: dict[str, tuple[tuple[str, str], ...]] = {
    "EIP712Domain": (
        ("name", "string"),
        ("chainId", "uint256"),
        ("verifyingContract", "address"),
    ),
    "PermitDetails": (
        ("token", "address"),
        ("amount", "uint160"),
        ("expiration", "uint48"),
        ("nonce", "uint48"),
    ),
    "PermitSingle": (
        ("details", "PermitDetails"),
        ("spender", "address"),
        ("sigDeadline", "uint256"),
    ),
}
_clock: Callable[[], float] = time.time


def _verify_typed_data_types(
    module: str,
    types_obj: Any,
    expected: dict[str, tuple[tuple[str, str], ...]],
    label: str,
) -> None:
    if not isinstance(types_obj, dict):
        raise _mismatch(module, f"{label} typed_data.types must be a dict")
    if set(types_obj.keys()) != set(expected.keys()):
        raise _mismatch(
            module,
            f"{label} typed_data.types keys {sorted(types_obj.keys())} != {sorted(expected.keys())}",
        )
    for type_name, exp_fields in expected.items():
        fields = types_obj[type_name]
        if not isinstance(fields, list) or len(fields) != len(exp_fields):
            raise _mismatch(
                module,
                f"{label} typed_data.types.{type_name} must contain exactly {len(exp_fields)} fields",
            )
        for idx, (exp_name, exp_type) in enumerate(exp_fields):
            field = fields[idx]
            if not isinstance(field, dict) or set(field.keys()) != {"name", "type"}:
                raise _mismatch(
                    module,
                    f"{label} typed_data.types.{type_name}[{idx}] must have only 'name' and 'type'",
                )
            if field.get("name") != exp_name or field.get("type") != exp_type:
                raise _mismatch(
                    module,
                    f"{label} typed_data.types.{type_name}[{idx}] expected ({exp_name}, {exp_type}), got ({field.get('name')!r}, {field.get('type')!r})",
                )


@dataclass(frozen=True)
class VerifiedSpend:
    """Verified spend/summary parameters derived from resolved_args and verified against SignRequest."""

    token: str
    amount: Decimal
    recipient: str
    to_token: Optional[str] = None
    tx_recipient: Optional[str] = None
    router: Optional[str] = None
    token_address: Optional[str] = None
    spender_label: Optional[str] = None
    min_amount_out: Optional[Decimal] = None
    quoted_amount_out: Optional[Decimal] = None
    deadline: Optional[int] = None
    from_address: Optional[str] = None
    to_is_self: bool = False
    charge_zero: bool = False
    unrounded_amount: Optional[Decimal] = None
    token_decimals: Optional[int] = None


def unwrap(val: Any) -> Any:
    return val.value if isinstance(val, Value) else val


def _is_calculated_arg(raw_arg: Any) -> bool:
    if isinstance(raw_arg, Value) and bool(raw_arg.meta.get("calculated")):
        return True
    return is_calculated_amount(unwrap(raw_arg))


def norm_symbol(module: str, code: str, symbol: Any) -> str:
    if not isinstance(symbol, str) or not symbol.strip():
        raise ModuleError(module, code, f"token symbol must be a non-empty string, got {symbol!r}")
    return symbol.strip().upper()


def parse_amount(module: str, code: str, amount: Any) -> Decimal:
    if isinstance(amount, (bool, float)) or amount is None or not isinstance(amount, (Decimal, int, str)):
        raise ModuleError(module, code, f"amount must be a Decimal, int, or str, got {amount!r}")
    try:
        d = amount if isinstance(amount, Decimal) else Decimal(str(amount).strip())
    except (InvalidOperation, ValueError):
        raise ModuleError(module, code, f"invalid decimal amount: {amount!r}")
    if not d.is_finite() or d <= 0:
        raise ModuleError(module, code, f"amount must be finite and > 0, got {amount!r}")
    return d


def norm_nonempty_str(module: str, code: str, value: Any, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ModuleError(module, code, f"{what} must be a non-empty string, got {value!r}")
    return value.strip()


def _mismatch(module: str, message: str, **details: Any) -> ModuleError:
    return ModuleError(module, "request_mismatch", message, details)


def _check_addr(module: str, addr: Any, what: str, *, code: str = "request_mismatch") -> str:
    try:
        return check_address(addr, what)
    except ModuleError as exc:
        raise ModuleError(module, code, exc.message, exc.details) from exc


def _parse_hex_uint(module: str, val: Any, what: str) -> int:
    if not isinstance(val, str) or not _HEX_RE.fullmatch(val) or len(val) < 3:
        raise _mismatch(module, f"invalid hex {what}: {val!r}")
    return int(val, 16)


def _parse_hex_data(module: str, data: Any) -> str:
    if not isinstance(data, str) or not _HEX_RE.fullmatch(data) or len(data) % 2 != 0:
        raise _mismatch(module, f"invalid hex calldata: {data!r}")
    return data


def _decode_abi_word_addr(module: str, word: str, what: str) -> str:
    if len(word) != 64 or word[:24] != "0" * 24:
        raise _mismatch(module, f"malformed ABI address word for {what}")
    return "0x" + word[24:].lower()


def _decode_abi_word_uint(module: str, word: str, what: str) -> int:
    if len(word) != 64:
        raise _mismatch(module, f"malformed ABI uint256 word for {what}")
    return int(word, 16)


def _parse_uint_value(module: str, val: Any, what: str) -> int:
    if isinstance(val, bool) or val is None:
        raise _mismatch(module, f"invalid integer for {what}: {val!r}")
    if isinstance(val, int):
        n = val
    elif isinstance(val, str) and val.strip().isdigit():
        n = int(val.strip())
    else:
        raise _mismatch(module, f"invalid integer for {what}: {val!r}")
    if n < 0:
        raise _mismatch(module, f"negative integer for {what}: {val!r}")
    return n


def _lookup_token(module: str, sym: str, chain_id: int, tokens: Optional[TokenList] = None) -> Token:
    tlist = tokens if tokens is not None else default_token_list()
    try:
        return tlist.get(sym, chain_id)
    except ModuleError as exc:
        raise _mismatch(module, exc.message, token=sym, chain_id=chain_id) from exc


def _to_base(module: str, amt: Decimal, token: Token, tokens: Optional[TokenList] = None) -> int:
    tlist = tokens if tokens is not None else default_token_list()
    try:
        return tlist.to_base_units(amt, token)
    except ModuleError as exc:
        raise _mismatch(module, exc.message, token=token.symbol, amount=str(amt)) from exc


def _to_base_for_arg(
    module: str,
    amt: Decimal,
    raw_arg: Any,
    token: Token,
    tokens: Optional[TokenList] = None,
) -> tuple[Decimal, int, Optional[Decimal], Optional[int]]:
    tlist = tokens if tokens is not None else default_token_list()
    if _is_calculated_arg(raw_arg):
        rounded, was_rounded = round_down_amount(amt, token.decimals)
        if was_rounded:
            if rounded <= 0:
                raise _mismatch(
                    module,
                    f"rounded amount must be > 0 for {token.symbol}, got {amt!r}",
                    token=token.symbol,
                    amount=str(amt),
                )
            expected_raw = _to_base(module, rounded, token, tokens)
            canonical_amt = tlist.from_base_units(expected_raw, token)
            return canonical_amt, expected_raw, amt, token.decimals
    expected_raw = _to_base(module, amt, token, tokens)
    return amt, expected_raw, None, None


def _check_display_addr(module: str, display: dict[str, Any], key: str, expected: str) -> Optional[str]:
    if key not in display or display[key] is None:
        return None
    addr = _check_addr(module, display[key], f"display.{key}")
    if addr.lower() != expected.lower():
        raise _mismatch(
            module,
            f"display.{key} ({addr}) does not match {expected}",
            key=key,
            expected=expected,
            actual=addr,
        )
    return addr


def _check_display_symbol(module: str, display: dict[str, Any], key: str, expected: str) -> None:
    if key not in display or display[key] is None:
        return
    sym = norm_symbol(module, "request_mismatch", display[key])
    if sym != expected:
        raise _mismatch(module, f"display.{key} ({sym}) does not match {expected}", key=key, expected=expected, actual=sym)


def _check_display_amount(module: str, display: dict[str, Any], key: str, expected: Decimal) -> None:
    if key not in display or display[key] is None:
        return
    amt = parse_amount(module, "request_mismatch", display[key])
    if amt != expected:
        raise _mismatch(
            module,
            f"display.{key} ({amt}) does not match {expected}",
            key=key,
            expected=str(expected),
            actual=str(amt),
        )


def _require_tx_request(module: str, sign_request: Optional[SignRequest]) -> tuple[dict[str, Any], dict[str, Any]]:
    if not isinstance(sign_request, SignRequest) or sign_request.kind != "transaction" or not isinstance(sign_request.tx, dict) or sign_request.typed_data is not None:
        raise _mismatch(module, "expected a transaction SignRequest with tx dict")
    display = sign_request.display if isinstance(sign_request.display, dict) else {}
    return sign_request.tx, display


def _require_typed_request(module: str, sign_request: Optional[SignRequest]) -> tuple[dict[str, Any], dict[str, Any]]:
    if not isinstance(sign_request, SignRequest) or sign_request.kind != "typed_data" or not isinstance(sign_request.typed_data, dict) or sign_request.tx is not None:
        raise _mismatch(module, "expected a typed_data SignRequest with typed_data dict")
    display = sign_request.display if isinstance(sign_request.display, dict) else {}
    return sign_request.typed_data, display


def _require_erc20_token(
    module: str,
    sym: str,
    chain_id: int,
    action: str,
    tokens: Optional[TokenList] = None,
) -> Token:
    token = _lookup_token(module, sym, chain_id, tokens)
    if token.is_native or token.address is None:
        raise _mismatch(module, f"native token {sym} cannot be used with {action}")
    return token


def _reject_unlimited(module: str, raw: int, threshold: int, action: str) -> None:
    if raw >= threshold:
        raise ModuleError(
            module,
            "unlimited_rejected",
            f"unlimited {action} amount ({raw}) is not allowed",
            {"amount_base_units": str(raw), "threshold": str(threshold)},
        )


def _decode_erc20_tx(
    module: str,
    tx: dict[str, Any],
    token: Token,
    selector_sig: str,
    word_count: int,
    action: str,
) -> list[str]:
    tx_to = _check_addr(module, tx.get("to"), "tx.to")
    if token.address is None or tx_to.lower() != token.address.lower():
        raise _mismatch(module, f"tx.to ({tx_to}) does not match {token.symbol} address ({token.address})")
    tx_val = _parse_hex_uint(module, tx.get("value"), "tx.value")
    if tx_val != 0:
        raise _mismatch(module, f"{action} tx.value must be 0, got {tx_val}")
    tx_data = _parse_hex_data(module, tx.get("data"))
    if len(tx_data) != 10 + word_count * 64 or tx_data[:10].lower() != SELECTORS[selector_sig]:
        raise _mismatch(module, f"tx.data is not an ERC-20 {selector_sig} call")
    return [tx_data[10 + i * 64 : 10 + (i + 1) * 64] for i in range(word_count)]


def _verify_spender(
    module: str,
    raw_spender: str,
    decoded_spender: str,
    display: dict[str, Any],
    *,
    arg_recip_code: str,
) -> tuple[str, Optional[str]]:
    spender_label: Optional[str] = None
    if raw_spender.startswith(("0x", "0X")):
        arg_spender = _check_addr(module, raw_spender, "spender", code=arg_recip_code)
        if arg_spender.lower() != decoded_spender.lower():
            raise _mismatch(module, f"decoded spender ({decoded_spender}) does not match arg ({arg_spender})")
        canonical_spender = arg_spender
    else:
        spender_label = raw_spender.lower()
        table = _SPENDER_TABLE.get()
        if table is not None and spender_label != "me":
            known = table.get(spender_label)
            if known is None:
                raise _mismatch(module, f"spender name {raw_spender!r} is not a known contract in your settings")
            if known.lower() != decoded_spender.lower():
                raise _mismatch(
                    module,
                    f"spender {raw_spender!r} is {known} in your settings, but the request uses {decoded_spender}",
                )
        if "spender_label" in display and display["spender_label"] is not None:
            if str(display["spender_label"]).strip().lower() != spender_label:
                raise _mismatch(module, f"display.spender_label {display['spender_label']!r} != {spender_label!r}")
        canonical_spender = decoded_spender
    disp_spender = _check_display_addr(module, display, "spender", decoded_spender)
    if disp_spender is not None and not raw_spender.startswith(("0x", "0X")):
        canonical_spender = disp_spender
    return canonical_spender, spender_label


def _check_common_display(
    module: str,
    display: dict[str, Any],
    action: str,
    sym: str,
    token: Token,
    amt: Optional[Decimal] = None,
    expected_raw: Optional[int] = None,
) -> None:
    if "action" in display and display["action"] != action:
        raise _mismatch(module, f"display.action {display['action']!r} != {action!r}")
    _check_display_symbol(module, display, "token", sym)
    if "token_address" in display:
        if token.is_native:
            if display["token_address"] is not None:
                raise _mismatch(module, f"display.token_address must be None for native {sym}")
        elif display["token_address"] is not None and token.address is not None:
            _check_display_addr(module, display, "token_address", token.address)
    if amt is not None:
        _check_display_amount(module, display, "amount", amt)
    if expected_raw is not None and "amount_base_units" in display and display["amount_base_units"] is not None:
        if _parse_uint_value(module, display["amount_base_units"], "display.amount_base_units") != expected_raw:
            raise _mismatch(module, "display.amount_base_units does not match amount")


def _verify_send(
    module: str,
    resolved_args: dict[str, Any],
    sign_request: Optional[SignRequest],
    *,
    arg_token_code: str,
    arg_amount_code: str,
    arg_recip_code: str,
    account: Optional[str] = None,
    tokens: Optional[TokenList] = None,
) -> VerifiedSpend:
    sym = norm_symbol(module, arg_token_code, unwrap(resolved_args.get("token")))
    amt = parse_amount(module, arg_amount_code, unwrap(resolved_args.get("amount")))
    raw_to = norm_nonempty_str(module, arg_recip_code, unwrap(resolved_args.get("to")), "recipient")
    acct = _optional_account(module, account, code=arg_recip_code)
    if raw_to.lower() == "me":
        if acct is None:
            raise ModuleError(module, "missing_account", "send with to='me' requires account")
        rec = acct
        to_is_self = True
    else:
        rec = _check_addr(module, raw_to, "recipient", code=arg_recip_code)
        to_is_self = acct is not None and rec.lower() == acct.lower()

    tx, display = _require_tx_request(module, sign_request)
    assert sign_request is not None
    token = _lookup_token(module, sym, sign_request.chain_id, tokens)
    amt, expected_raw, unrounded_amt, tok_decimals = _to_base_for_arg(
        module, amt, resolved_args.get("amount"), token, tokens
    )

    tx_to = _check_addr(module, tx.get("to"), "tx.to")
    tx_val = _parse_hex_uint(module, tx.get("value"), "tx.value")
    tx_data = _parse_hex_data(module, tx.get("data"))

    if token.is_native:
        if tx_to.lower() != rec.lower():
            raise _mismatch(module, f"tx.to ({tx_to}) does not match recipient ({rec})")
        if tx_data.lower() != "0x":
            raise _mismatch(module, f"native ETH send must have empty calldata, got {tx_data!r}")
        if tx_val != expected_raw:
            raise _mismatch(module, f"tx.value ({tx_val}) does not match amount ({expected_raw})")
    else:
        if token.address is None or tx_to.lower() != token.address.lower():
            raise _mismatch(module, f"tx.to ({tx_to}) does not match {sym} address ({token.address})")
        if tx_val != 0:
            raise _mismatch(module, f"ERC-20 transfer tx.value must be 0, got {tx_val}")
        if len(tx_data) != 138 or tx_data[:10].lower() != SELECTORS["transfer(address,uint256)"]:
            raise _mismatch(module, "tx.data is not an ERC-20 transfer(address,uint256) call")
        tx_rec = _decode_abi_word_addr(module, tx_data[10:74], "transfer recipient")
        tx_raw = _decode_abi_word_uint(module, tx_data[74:138], "transfer amount")
        if tx_rec.lower() != rec.lower():
            raise _mismatch(module, f"calldata recipient ({tx_rec}) does not match recipient ({rec})")
        if tx_raw != expected_raw:
            raise _mismatch(module, f"calldata amount ({tx_raw}) does not match amount ({expected_raw})")

    if "action" in display and display["action"] != "send":
        raise _mismatch(module, f"display.action {display['action']!r} != 'send'")
    _check_display_symbol(module, display, "token", sym)
    if "token_address" in display:
        if token.is_native:
            if display["token_address"] is not None:
                raise _mismatch(module, f"display.token_address must be None for native {sym}")
        elif token.address is not None:
            _check_display_addr(module, display, "token_address", token.address)
    _check_display_addr(module, display, "recipient", rec)
    _check_display_amount(module, display, "amount", amt)
    if "amount_base_units" in display and display["amount_base_units"] is not None:
        if _parse_uint_value(module, display["amount_base_units"], "display.amount_base_units") != expected_raw:
            raise _mismatch(module, "display.amount_base_units does not match amount")

    return VerifiedSpend(
        token=sym,
        amount=amt,
        recipient=rec,
        token_address=token.address,
        to_is_self=to_is_self,
        unrounded_amount=unrounded_amt,
        token_decimals=tok_decimals,
    )


def _optional_account(module: str, account: Optional[str], code: str = "request_mismatch") -> Optional[str]:
    if account is None or (isinstance(account, str) and not account.strip()):
        return None
    return _check_addr(module, account, "account", code=code)


def _check_deadline_window(
    module: str,
    ts: int,
    *,
    label: str,
    detail_key: str,
    now: Optional[float],
    max_permit_deadline_seconds: int,
) -> None:
    now_ts = int(_clock() if now is None else now)
    max_ts = now_ts + max_permit_deadline_seconds
    if ts < now_ts or ts > max_ts:
        raise ModuleError(
            module,
            "bad_deadline",
            f"{label} {ts} must be within [now, now + {max_permit_deadline_seconds}s] ([{now_ts}, {max_ts}])",
            {detail_key: ts, "now": now_ts, "max_deadline": max_ts},
        )


def _verify_approve_or_permit(
    module: str,
    tool_name: str,
    resolved_args: dict[str, Any],
    sign_request: Optional[SignRequest],
    *,
    arg_token_code: str,
    arg_amount_code: str,
    arg_recip_code: str,
    now: Optional[float] = None,
    account: Optional[str] = None,
    tokens: Optional[TokenList] = None,
    max_permit_deadline_seconds: int = _DEFAULT_MAX_PERMIT_DEADLINE_SECONDS,
    origin_rules: bool = True,
) -> VerifiedSpend:
    sym = norm_symbol(module, arg_token_code, unwrap(resolved_args.get("token")))
    amt = parse_amount(module, arg_amount_code, unwrap(resolved_args.get("amount")))
    raw_spender = norm_nonempty_str(module, arg_recip_code, unwrap(resolved_args.get("spender")), "spender")
    acct = _optional_account(module, account)

    if tool_name == "approve":
        tx, display = _require_tx_request(module, sign_request)
        assert sign_request is not None
        token = _require_erc20_token(module, sym, sign_request.chain_id, "approve", tokens)
        amt, expected_raw, unrounded_amt, tok_decimals = _to_base_for_arg(
            module, amt, resolved_args.get("amount"), token, tokens
        )
        _reject_unlimited(module, expected_raw, _ERC20_UNLIMITED, "approve")
        words = _decode_erc20_tx(module, tx, token, "approve(address,uint256)", 2, "approve")
        decoded_spender = _decode_abi_word_addr(module, words[0], "approve spender")
        decoded_raw = _decode_abi_word_uint(module, words[1], "approve amount")
        deadline: Optional[int] = None
    else:
        td, display = _require_typed_request(module, sign_request)
        assert sign_request is not None
        token = _lookup_token(module, sym, sign_request.chain_id, tokens)
        if token.is_native or token.address is None or not token.supports_permit:
            raise _mismatch(module, f"token {sym} does not support permit")
        amt, expected_raw, unrounded_amt, tok_decimals = _to_base_for_arg(
            module, amt, resolved_args.get("amount"), token, tokens
        )
        _reject_unlimited(module, expected_raw, _ERC20_UNLIMITED, "permit")

        if td.get("primaryType") != "Permit":
            raise _mismatch(module, f"typed_data primaryType {td.get('primaryType')!r} != 'Permit'")
        _verify_typed_data_types(module, td.get("types"), _EXPECTED_PERMIT_TYPES, "permit")
        domain = td.get("domain")
        if not isinstance(domain, dict):
            raise _mismatch(module, "typed_data.domain must be a dict")
        verifying = _check_addr(module, domain.get("verifyingContract"), "domain.verifyingContract")
        if verifying.lower() != token.address.lower():
            raise _mismatch(module, f"domain.verifyingContract ({verifying}) != {token.address}")
        # Our permit builder always includes chainId; a missing one means the request was altered,
        # and a chain-less signature is not bound to this chain (C4, FIX51).
        cid = domain.get("chainId")
        if isinstance(cid, bool) or not isinstance(cid, int) or cid != sign_request.chain_id:
            raise _mismatch(module, f"domain.chainId ({cid!r}) != {sign_request.chain_id}")
        msg = td.get("message")
        if not isinstance(msg, dict):
            raise _mismatch(module, "typed_data.message must be a dict")
        msg_owner = _check_addr(module, msg.get("owner"), "message.owner")
        if acct is not None and msg_owner.lower() != acct.lower():
            raise _mismatch(module, f"message.owner ({msg_owner}) does not match account ({acct})")
        decoded_spender = _check_addr(module, msg.get("spender"), "message.spender")
        decoded_raw = _parse_uint_value(module, msg.get("value"), "message.value")
        deadline = _parse_uint_value(module, msg.get("deadline"), "message.deadline")
        _check_deadline_window(
            module,
            deadline,
            label="permit deadline",
            detail_key="deadline",
            now=now,
            max_permit_deadline_seconds=max_permit_deadline_seconds,
        )

    _reject_unlimited(module, decoded_raw, _ERC20_UNLIMITED, tool_name)
    if decoded_raw != expected_raw:
        raise _mismatch(module, f"{tool_name} amount ({decoded_raw}) does not match resolved amount ({expected_raw})")

    canonical_spender, spender_label = _verify_spender(
        module, raw_spender, decoded_spender, display, arg_recip_code=arg_recip_code
    )
    _check_common_display(module, display, tool_name, sym, token, amt, expected_raw)
    if deadline is not None and "deadline" in display and display["deadline"] is not None:
        if _parse_uint_value(module, display["deadline"], "display.deadline") != deadline:
            raise _mismatch(module, "display.deadline does not match typed_data.message.deadline")

    return VerifiedSpend(
        token=sym,
        amount=amt,
        recipient=canonical_spender,
        token_address=token.address,
        spender_label=spender_label,
        deadline=deadline,
        unrounded_amount=unrounded_amt,
        token_decimals=tok_decimals,
    )


def _verify_transferfrom(
    module: str,
    resolved_args: dict[str, Any],
    sign_request: Optional[SignRequest],
    *,
    arg_token_code: str,
    arg_amount_code: str,
    arg_recip_code: str,
    account: Optional[str] = None,
    tokens: Optional[TokenList] = None,
) -> VerifiedSpend:
    sym = norm_symbol(module, arg_token_code, unwrap(resolved_args.get("token")))
    amt = parse_amount(module, arg_amount_code, unwrap(resolved_args.get("amount")))
    from_addr = _check_addr(
        module,
        norm_nonempty_str(module, arg_recip_code, unwrap(resolved_args.get("from")), "from"),
        "from",
        code=arg_recip_code,
    )
    raw_to = norm_nonempty_str(module, arg_recip_code, unwrap(resolved_args.get("to")), "to")
    acct = _optional_account(module, account, code=arg_recip_code)
    to_is_self_arg = raw_to.lower() == "me"
    if to_is_self_arg:
        if acct is None:
            raise ModuleError(module, "missing_account", "transferfrom with to='me' requires account")
        arg_to: Optional[str] = None
        if from_addr.lower() == acct.lower():
            raise _mismatch(module, "transferfrom to 'me' cannot match from address")
    else:
        arg_to = _check_addr(module, raw_to, "to", code=arg_recip_code)
        if from_addr.lower() == arg_to.lower():
            raise _mismatch(module, "transferfrom from and to addresses cannot match")

    tx, display = _require_tx_request(module, sign_request)
    assert sign_request is not None
    token = _require_erc20_token(module, sym, sign_request.chain_id, "transferfrom", tokens)
    amt, expected_raw, unrounded_amt, tok_decimals = _to_base_for_arg(
        module, amt, resolved_args.get("amount"), token, tokens
    )
    _reject_unlimited(module, expected_raw, _ERC20_UNLIMITED, "transferfrom")

    words = _decode_erc20_tx(module, tx, token, "transferFrom(address,address,uint256)", 3, "transferfrom")
    decoded_from = _decode_abi_word_addr(module, words[0], "transferFrom from")
    decoded_to = _decode_abi_word_addr(module, words[1], "transferFrom to")
    decoded_raw = _decode_abi_word_uint(module, words[2], "transferFrom amount")
    _reject_unlimited(module, decoded_raw, _ERC20_UNLIMITED, "transferfrom")

    if decoded_from.lower() != from_addr.lower():
        raise _mismatch(module, f"calldata from ({decoded_from}) does not match from ({from_addr})")
    if arg_to is not None:
        if decoded_to.lower() != arg_to.lower():
            raise _mismatch(module, f"calldata to ({decoded_to}) does not match to ({arg_to})")
    else:
        assert acct is not None
        if decoded_to.lower() != acct.lower():
            raise _mismatch(module, f"calldata to ({decoded_to}) does not match account ({acct})")
    if decoded_to.lower() == decoded_from.lower():
        raise _mismatch(module, "transferfrom calldata from and to addresses cannot match")
    if decoded_raw != expected_raw:
        raise _mismatch(module, f"calldata amount ({decoded_raw}) does not match amount ({expected_raw})")

    _check_common_display(module, display, "transferfrom", sym, token, amt, expected_raw)
    _check_display_addr(module, display, "from", from_addr)
    disp_to = _check_display_addr(module, display, "to", decoded_to)
    canonical_to = arg_to if arg_to is not None else (disp_to if disp_to is not None else decoded_to)
    to_is_self = to_is_self_arg or (acct is not None and decoded_to.lower() == acct.lower())

    return VerifiedSpend(
        token=sym,
        amount=amt,
        recipient=canonical_to,
        token_address=token.address,
        from_address=from_addr,
        to_is_self=to_is_self,
        charge_zero=to_is_self,
        unrounded_amount=unrounded_amt,
        token_decimals=tok_decimals,
    )


def _verify_revoke_allowance(
    module: str,
    resolved_args: dict[str, Any],
    sign_request: Optional[SignRequest],
    *,
    arg_token_code: str,
    arg_recip_code: str,
    tokens: Optional[TokenList] = None,
) -> VerifiedSpend:
    sym = norm_symbol(module, arg_token_code, unwrap(resolved_args.get("token")))
    raw_spender = norm_nonempty_str(module, arg_recip_code, unwrap(resolved_args.get("spender")), "spender")

    tx, display = _require_tx_request(module, sign_request)
    assert sign_request is not None
    token = _require_erc20_token(module, sym, sign_request.chain_id, "revoke_allowance", tokens)
    words = _decode_erc20_tx(module, tx, token, "approve(address,uint256)", 2, "revoke_allowance")
    decoded_spender = _decode_abi_word_addr(module, words[0], "revoke_allowance spender")
    decoded_raw = _decode_abi_word_uint(module, words[1], "revoke_allowance amount")
    if decoded_raw != 0:
        raise _mismatch(module, f"revoke_allowance calldata amount must be 0, got {decoded_raw}")

    canonical_spender, spender_label = _verify_spender(
        module, raw_spender, decoded_spender, display, arg_recip_code=arg_recip_code
    )
    _check_common_display(module, display, "revoke_allowance", sym, token)
    if "amount" in display and display["amount"] is not None:
        raw_disp_amt = display["amount"]
        if isinstance(raw_disp_amt, (bool, float)) or not isinstance(raw_disp_amt, (Decimal, int, str)):
            raise _mismatch(module, f"invalid display.amount for revoke_allowance: {raw_disp_amt!r}")
        try:
            disp_amt = raw_disp_amt if isinstance(raw_disp_amt, Decimal) else Decimal(str(raw_disp_amt).strip())
        except (InvalidOperation, ValueError):
            raise _mismatch(module, f"invalid display.amount for revoke_allowance: {raw_disp_amt!r}")
        if not disp_amt.is_finite() or disp_amt != 0:
            raise _mismatch(module, f"display.amount ({disp_amt}) must be 0 for revoke_allowance")
    if "amount_base_units" in display and display["amount_base_units"] is not None:
        if _parse_uint_value(module, display["amount_base_units"], "display.amount_base_units") != 0:
            raise _mismatch(module, "display.amount_base_units must be 0 for revoke_allowance")

    return VerifiedSpend(
        token=sym,
        amount=Decimal(0),
        recipient=canonical_spender,
        token_address=token.address,
        spender_label=spender_label,
        charge_zero=True,
    )


def _verify_approve_permit2(
    module: str,
    resolved_args: dict[str, Any],
    sign_request: Optional[SignRequest],
    *,
    arg_token_code: str,
    arg_amount_code: str,
    tokens: Optional[TokenList] = None,
) -> VerifiedSpend:
    sym = norm_symbol(module, arg_token_code, unwrap(resolved_args.get("token")))
    amt = parse_amount(module, arg_amount_code, unwrap(resolved_args.get("amount")))

    tx, display = _require_tx_request(module, sign_request)
    assert sign_request is not None
    token = _require_erc20_token(module, sym, sign_request.chain_id, "approve_permit2", tokens)
    amt, expected_raw, unrounded_amt, tok_decimals = _to_base_for_arg(
        module, amt, resolved_args.get("amount"), token, tokens
    )
    _reject_unlimited(module, expected_raw, _ERC20_UNLIMITED, "approve_permit2")

    words = _decode_erc20_tx(module, tx, token, "approve(address,uint256)", 2, "approve_permit2")
    decoded_spender = _decode_abi_word_addr(module, words[0], "approve_permit2 spender")
    decoded_raw = _decode_abi_word_uint(module, words[1], "approve_permit2 amount")
    _reject_unlimited(module, decoded_raw, _ERC20_UNLIMITED, "approve_permit2")

    if decoded_spender.lower() != PERMIT2.lower():
        raise _mismatch(module, f"approve_permit2 spender ({decoded_spender}) does not match Permit2 ({PERMIT2})")
    if decoded_raw != expected_raw:
        raise _mismatch(module, f"approve_permit2 amount ({decoded_raw}) does not match resolved amount ({expected_raw})")

    _check_common_display(module, display, "approve_permit2", sym, token, amt, expected_raw)
    disp_spender = _check_display_addr(module, display, "spender", PERMIT2)
    if "spender_label" in display and display["spender_label"] is not None:
        if str(display["spender_label"]).strip().lower() != "permit2":
            raise _mismatch(module, f"display.spender_label {display['spender_label']!r} != 'permit2'")

    return VerifiedSpend(
        token=sym,
        amount=amt,
        recipient=disp_spender if disp_spender is not None else PERMIT2,
        token_address=token.address,
        spender_label="permit2",
        unrounded_amount=unrounded_amt,
        token_decimals=tok_decimals,
    )


def _verify_sign_permit2_permit(
    module: str,
    resolved_args: dict[str, Any],
    sign_request: Optional[SignRequest],
    *,
    arg_token_code: str,
    arg_amount_code: str,
    arg_recip_code: str,
    now: Optional[float] = None,
    account: Optional[str] = None,
    tokens: Optional[TokenList] = None,
    max_permit_deadline_seconds: int = _DEFAULT_MAX_PERMIT_DEADLINE_SECONDS,
    origin_rules: bool = True,
) -> VerifiedSpend:
    sym = norm_symbol(module, arg_token_code, unwrap(resolved_args.get("token")))
    amt = parse_amount(module, arg_amount_code, unwrap(resolved_args.get("amount")))
    raw_spender = norm_nonempty_str(module, arg_recip_code, unwrap(resolved_args.get("spender")), "spender")
    acct = _optional_account(module, account)

    td, display = _require_typed_request(module, sign_request)
    assert sign_request is not None
    token = _require_erc20_token(module, sym, sign_request.chain_id, "sign_permit2_permit", tokens)
    amt, expected_raw, unrounded_amt, tok_decimals = _to_base_for_arg(
        module, amt, resolved_args.get("amount"), token, tokens
    )
    _reject_unlimited(module, expected_raw, _PERMIT2_UNLIMITED, "sign_permit2_permit")

    if td.get("primaryType") != "PermitSingle":
        raise _mismatch(module, f"typed_data primaryType {td.get('primaryType')!r} != 'PermitSingle'")
    _verify_typed_data_types(module, td.get("types"), _EXPECTED_PERMIT2_TYPES, "sign_permit2_permit")
    domain = td.get("domain")
    if not isinstance(domain, dict):
        raise _mismatch(module, "typed_data.domain must be a dict")
    if domain.get("name") != "Permit2":
        raise _mismatch(module, f"domain.name {domain.get('name')!r} != 'Permit2'")
    verifying = _check_addr(module, domain.get("verifyingContract"), "domain.verifyingContract")
    if verifying.lower() != PERMIT2.lower():
        raise _mismatch(module, f"domain.verifyingContract ({verifying}) != {PERMIT2}")
    cid = domain.get("chainId")
    if isinstance(cid, bool) or not isinstance(cid, int) or cid != sign_request.chain_id:
        raise _mismatch(module, f"domain.chainId ({cid!r}) != {sign_request.chain_id}")

    msg = td.get("message")
    if not isinstance(msg, dict):
        raise _mismatch(module, "typed_data.message must be a dict")
    details = msg.get("details")
    if not isinstance(details, dict):
        raise _mismatch(module, "typed_data.message.details must be a dict")
    msg_token = _check_addr(module, details.get("token"), "message.details.token")
    if msg_token.lower() != token.address.lower():
        raise _mismatch(module, f"message.details.token ({msg_token}) != {token.address}")
    decoded_raw = _parse_uint_value(module, details.get("amount"), "message.details.amount")
    _reject_unlimited(module, decoded_raw, _PERMIT2_UNLIMITED, "sign_permit2_permit")
    if decoded_raw != expected_raw:
        raise _mismatch(
            module,
            f"sign_permit2_permit amount ({decoded_raw}) does not match resolved amount ({expected_raw})",
        )

    decoded_spender = _check_addr(module, msg.get("spender"), "message.spender")
    expiration = _parse_uint_value(module, details.get("expiration"), "message.details.expiration")
    sig_deadline = _parse_uint_value(module, msg.get("sigDeadline"), "message.sigDeadline")
    if expiration != sig_deadline:
        raise _mismatch(
            module,
            f"message.details.expiration ({expiration}) != message.sigDeadline ({sig_deadline})",
        )
    nonce = _parse_uint_value(module, details.get("nonce"), "message.details.nonce")
    if nonce > _PERMIT2_MAX_UINT48:
        raise _mismatch(module, f"message.details.nonce ({nonce}) exceeds uint48 max ({_PERMIT2_MAX_UINT48})")
    if "nonce" not in display or display["nonce"] is None:
        raise _mismatch(module, "sign_permit2_permit SignRequest missing display.nonce")
    disp_nonce = _parse_uint_value(module, display["nonce"], "display.nonce")
    if disp_nonce > _PERMIT2_MAX_UINT48 or disp_nonce != nonce:
        raise _mismatch(
            module,
            f"display.nonce ({disp_nonce}) does not match typed_data.message.details.nonce ({nonce})",
        )

    _check_deadline_window(
        module,
        expiration,
        label="Permit2 expiration",
        detail_key="expiration",
        now=now,
        max_permit_deadline_seconds=max_permit_deadline_seconds,
    )

    canonical_spender, spender_label = _verify_spender(
        module, raw_spender, decoded_spender, display, arg_recip_code=arg_recip_code
    )
    _check_common_display(module, display, "sign_permit2_permit", sym, token, amt)
    if "owner" in display and display["owner"] is not None:
        disp_owner = _check_addr(module, display["owner"], "display.owner")
        if acct is not None and disp_owner.lower() != acct.lower():
            raise _mismatch(module, f"display.owner ({disp_owner}) does not match account ({acct})")
    if "expiration" in display and display["expiration"] is not None:
        if _parse_uint_value(module, display["expiration"], "display.expiration") != expiration:
            raise _mismatch(module, "display.expiration does not match typed_data.message.details.expiration")

    return VerifiedSpend(
        token=sym,
        amount=amt,
        recipient=canonical_spender,
        token_address=token.address,
        spender_label=spender_label,
        deadline=expiration,
        unrounded_amount=unrounded_amt,
        token_decimals=tok_decimals,
    )


def _decode_permit2_tx(
    module: str,
    tx: dict[str, Any],
    selector_sig: str,
    word_count: int,
    action: str,
) -> list[str]:
    tx_to = _check_addr(module, tx.get("to"), "tx.to")
    if tx_to.lower() != PERMIT2.lower():
        raise _mismatch(module, f"tx.to ({tx_to}) does not match Permit2 ({PERMIT2})")
    tx_val = _parse_hex_uint(module, tx.get("value"), "tx.value")
    if tx_val != 0:
        raise _mismatch(module, f"{action} tx.value must be 0, got {tx_val}")
    tx_data = _parse_hex_data(module, tx.get("data"))
    if len(tx_data) != 10 + word_count * 64 or tx_data[:10].lower() != SELECTORS[selector_sig]:
        raise _mismatch(module, f"tx.data is not a Permit2 {selector_sig} call")
    return [tx_data[10 + i * 64 : 10 + (i + 1) * 64] for i in range(word_count)]


def _verify_set_permit2_allowance(
    module: str,
    resolved_args: dict[str, Any],
    sign_request: Optional[SignRequest],
    *,
    arg_token_code: str,
    arg_amount_code: str,
    arg_recip_code: str,
    now: Optional[float] = None,
    account: Optional[str] = None,
    tokens: Optional[TokenList] = None,
    max_permit_deadline_seconds: int = _DEFAULT_MAX_PERMIT_DEADLINE_SECONDS,
    origin_rules: bool = True,
) -> VerifiedSpend:
    sym = norm_symbol(module, arg_token_code, unwrap(resolved_args.get("token")))
    amt = parse_amount(module, arg_amount_code, unwrap(resolved_args.get("amount")))
    raw_spender = norm_nonempty_str(module, arg_recip_code, unwrap(resolved_args.get("spender")), "spender")
    acct = _optional_account(module, account)

    tx, display = _require_tx_request(module, sign_request)
    assert sign_request is not None
    token = _require_erc20_token(module, sym, sign_request.chain_id, "set_permit2_allowance", tokens)
    amt, expected_raw, unrounded_amt, tok_decimals = _to_base_for_arg(
        module, amt, resolved_args.get("amount"), token, tokens
    )
    _reject_unlimited(module, expected_raw, _PERMIT2_UNLIMITED, "set_permit2_allowance")

    words = _decode_permit2_tx(module, tx, "approve(address,address,uint160,uint48)", 4, "set_permit2_allowance")
    decoded_token = _decode_abi_word_addr(module, words[0], "Permit2 approve token")
    decoded_spender = _decode_abi_word_addr(module, words[1], "Permit2 approve spender")
    decoded_raw = _decode_abi_word_uint(module, words[2], "Permit2 approve amount")
    expiration = _decode_abi_word_uint(module, words[3], "Permit2 approve expiration")
    _reject_unlimited(module, decoded_raw, _PERMIT2_UNLIMITED, "set_permit2_allowance")
    if token.address is None or decoded_token.lower() != token.address.lower():
        raise _mismatch(module, f"Permit2 approve token ({decoded_token}) does not match {sym} ({token.address})")
    if decoded_raw != expected_raw:
        raise _mismatch(
            module,
            f"set_permit2_allowance amount ({decoded_raw}) does not match resolved amount ({expected_raw})",
        )
    if expiration > _PERMIT2_MAX_UINT48:
        raise _mismatch(module, f"Permit2 approve expiration ({expiration}) exceeds uint48 max")
    if acct is not None and decoded_spender.lower() == acct.lower():
        raise _mismatch(module, "set_permit2_allowance spender cannot be the connected account")
    _check_deadline_window(
        module,
        expiration,
        label="Permit2 allowance expiration",
        detail_key="expiration",
        now=now,
        max_permit_deadline_seconds=max_permit_deadline_seconds,
    )

    canonical_spender, spender_label = _verify_spender(
        module, raw_spender, decoded_spender, display, arg_recip_code=arg_recip_code
    )
    _check_common_display(module, display, "set_permit2_allowance", sym, token, amt, expected_raw)
    if "expiration" in display and display["expiration"] is not None:
        if _parse_uint_value(module, display["expiration"], "display.expiration") != expiration:
            raise _mismatch(module, "display.expiration does not match the Permit2 approve expiration")

    return VerifiedSpend(
        token=sym,
        amount=amt,
        recipient=canonical_spender,
        token_address=token.address,
        spender_label=spender_label,
        deadline=expiration,
        unrounded_amount=unrounded_amt,
        token_decimals=tok_decimals,
    )


def _verify_permit2_transferfrom(
    module: str,
    resolved_args: dict[str, Any],
    sign_request: Optional[SignRequest],
    *,
    arg_token_code: str,
    arg_amount_code: str,
    arg_recip_code: str,
    account: Optional[str] = None,
    tokens: Optional[TokenList] = None,
) -> VerifiedSpend:
    sym = norm_symbol(module, arg_token_code, unwrap(resolved_args.get("token")))
    amt = parse_amount(module, arg_amount_code, unwrap(resolved_args.get("amount")))
    from_addr = _check_addr(
        module,
        norm_nonempty_str(module, arg_recip_code, unwrap(resolved_args.get("from")), "from"),
        "from",
        code=arg_recip_code,
    )
    raw_to = norm_nonempty_str(module, arg_recip_code, unwrap(resolved_args.get("to")), "to")
    acct = _optional_account(module, account, code=arg_recip_code)
    to_is_self_arg = raw_to.lower() == "me"
    if to_is_self_arg:
        if acct is None:
            raise ModuleError(module, "missing_account", "permit2_transferfrom with to='me' requires account")
        arg_to: Optional[str] = None
        if from_addr.lower() == acct.lower():
            raise _mismatch(module, "permit2_transferfrom to 'me' cannot match from address")
    else:
        arg_to = _check_addr(module, raw_to, "to", code=arg_recip_code)
        if from_addr.lower() == arg_to.lower():
            raise _mismatch(module, "permit2_transferfrom from and to addresses cannot match")

    tx, display = _require_tx_request(module, sign_request)
    assert sign_request is not None
    token = _require_erc20_token(module, sym, sign_request.chain_id, "permit2_transferfrom", tokens)
    amt, expected_raw, unrounded_amt, tok_decimals = _to_base_for_arg(
        module, amt, resolved_args.get("amount"), token, tokens
    )
    _reject_unlimited(module, expected_raw, _PERMIT2_UNLIMITED, "permit2_transferfrom")

    words = _decode_permit2_tx(
        module, tx, "transferFrom(address,address,uint160,address)", 4, "permit2_transferfrom"
    )
    decoded_from = _decode_abi_word_addr(module, words[0], "Permit2 transferFrom from")
    decoded_to = _decode_abi_word_addr(module, words[1], "Permit2 transferFrom to")
    decoded_raw = _decode_abi_word_uint(module, words[2], "Permit2 transferFrom amount")
    decoded_token = _decode_abi_word_addr(module, words[3], "Permit2 transferFrom token")
    _reject_unlimited(module, decoded_raw, _PERMIT2_UNLIMITED, "permit2_transferfrom")

    if token.address is None or decoded_token.lower() != token.address.lower():
        raise _mismatch(module, f"calldata token ({decoded_token}) does not match {sym} ({token.address})")
    if decoded_from.lower() != from_addr.lower():
        raise _mismatch(module, f"calldata from ({decoded_from}) does not match from ({from_addr})")
    if acct is not None and decoded_from.lower() == acct.lower():
        raise _mismatch(module, "permit2_transferfrom from cannot be the connected account")
    if arg_to is not None:
        if decoded_to.lower() != arg_to.lower():
            raise _mismatch(module, f"calldata to ({decoded_to}) does not match to ({arg_to})")
    else:
        assert acct is not None
        if decoded_to.lower() != acct.lower():
            raise _mismatch(module, f"calldata to ({decoded_to}) does not match account ({acct})")
    if decoded_to.lower() == decoded_from.lower():
        raise _mismatch(module, "permit2_transferfrom calldata from and to addresses cannot match")
    if decoded_raw != expected_raw:
        raise _mismatch(module, f"calldata amount ({decoded_raw}) does not match amount ({expected_raw})")

    _check_common_display(module, display, "permit2_transferfrom", sym, token, amt, expected_raw)
    _check_display_addr(module, display, "from", from_addr)
    disp_to = _check_display_addr(module, display, "to", decoded_to)
    canonical_to = arg_to if arg_to is not None else (disp_to if disp_to is not None else decoded_to)
    to_is_self = to_is_self_arg or (acct is not None and decoded_to.lower() == acct.lower())

    return VerifiedSpend(
        token=sym,
        amount=amt,
        recipient=canonical_to,
        token_address=token.address,
        from_address=from_addr,
        to_is_self=to_is_self,
        charge_zero=to_is_self,
        unrounded_amount=unrounded_amt,
        token_decimals=tok_decimals,
    )


def _verify_swap(
    module: str,
    tool_name: str,
    resolved_args: dict[str, Any],
    sign_request: Optional[SignRequest],
    *,
    arg_token_code: str,
    arg_amount_code: str,
    arg_recip_code: str,
    tokens: Optional[TokenList] = None,
    expected_router: Optional[str] = None,
    account: Optional[str] = None,
    now: Optional[float] = None,
) -> VerifiedSpend:
    from_sym = norm_symbol(module, arg_token_code, unwrap(resolved_args.get("from")))
    to_sym = norm_symbol(module, arg_token_code, unwrap(resolved_args.get("to")))
    amt = parse_amount(module, arg_amount_code, unwrap(resolved_args.get("amount")))
    to_address: Optional[str] = None
    raw_to_address = None
    if tool_name == "swap_and_send":
        raw_to_address = norm_nonempty_str(module, arg_recip_code, unwrap(resolved_args.get("to_address")), "to_address")
    # 4 Dec: 'me' sends the bought token to the connected account (checked below like a plain swap).
    if raw_to_address is not None and raw_to_address.lower() != "me":
        to_address = _check_addr(
            module,
            raw_to_address,
            "to_address",
            code=arg_recip_code,
        )

    tx, display = _require_tx_request(module, sign_request)
    assert sign_request is not None
    src = _lookup_token(module, from_sym, sign_request.chain_id, tokens)
    dst = _lookup_token(module, to_sym, sign_request.chain_id, tokens)
    weth = _lookup_token(module, "WETH", sign_request.chain_id, tokens)
    expected_src = weth.address if src.is_native else src.address
    expected_dst = weth.address if dst.is_native else dst.address
    if expected_src is None or expected_dst is None or expected_src.lower() == expected_dst.lower():
        raise _mismatch(module, f"invalid swap pair {from_sym} -> {to_sym}")
    amt, expected_raw, unrounded_amt, tok_decimals = _to_base_for_arg(
        module, amt, resolved_args.get("amount"), src, tokens
    )

    router = _check_addr(module, tx.get("to"), "tx.to")
    if expected_router is not None:
        exp = _check_addr(module, expected_router, "expected_router")
        if router.lower() != exp.lower():
            raise _mismatch(module, f"swap tx.to ({router}) does not match chosen exchange router ({exp})")
    tx_val = _parse_hex_uint(module, tx.get("value"), "tx.value")
    tx_data = _parse_hex_data(module, tx.get("data"))
    if len(tx_data) < 10 or (len(tx_data) - 10) % 64 != 0:
        raise _mismatch(module, "malformed swap calldata length")
    sel = tx_data[:10].lower()
    words = [tx_data[10 + i * 64 : 10 + (i + 1) * 64] for i in range((len(tx_data) - 10) // 64)]

    if src.is_native:
        if sel != SELECTORS["swapExactETHForTokens(uint256,address[],address,uint256)"]:
            raise _mismatch(module, f"unexpected selector {sel} for native swap")
        if tx_val != expected_raw:
            raise _mismatch(module, f"tx.value ({tx_val}) does not match swap amount ({expected_raw})")
        if len(words) < 5:
            raise _mismatch(module, "truncated swapExactETHForTokens calldata")
        tx_min_out = _decode_abi_word_uint(module, words[0], "amountOutMin")
        offset_bytes = _decode_abi_word_uint(module, words[1], "path offset")
        tx_recipient = _decode_abi_word_addr(module, words[2], "swap recipient")
        tx_deadline = _decode_abi_word_uint(module, words[3], "swap deadline")
        min_offset = 128
    else:
        expected_sel = (
            SELECTORS["swapExactTokensForETH(uint256,uint256,address[],address,uint256)"]
            if dst.is_native
            else SELECTORS["swapExactTokensForTokens(uint256,uint256,address[],address,uint256)"]
        )
        if sel != expected_sel:
            raise _mismatch(module, f"unexpected selector {sel} for {from_sym}->{to_sym} swap")
        if tx_val != 0:
            raise _mismatch(module, f"token swap tx.value must be 0, got {tx_val}")
        if len(words) < 6:
            raise _mismatch(module, "truncated token swap calldata")
        tx_amount_in = _decode_abi_word_uint(module, words[0], "amountIn")
        if tx_amount_in != expected_raw:
            raise _mismatch(module, f"calldata amountIn ({tx_amount_in}) does not match {expected_raw}")
        tx_min_out = _decode_abi_word_uint(module, words[1], "amountOutMin")
        offset_bytes = _decode_abi_word_uint(module, words[2], "path offset")
        tx_recipient = _decode_abi_word_addr(module, words[3], "swap recipient")
        tx_deadline = _decode_abi_word_uint(module, words[4], "swap deadline")
        min_offset = 160

    # Exact layout (C1, FIX53): the path array sits right after the fixed head and nothing follows it.
    if offset_bytes != min_offset:
        raise _mismatch(module, f"invalid ABI array offset {offset_bytes} (expected {min_offset})")
    path_idx = offset_bytes // 32
    if path_idx >= len(words):
        raise _mismatch(module, "swap path offset out of range")
    path_len = _decode_abi_word_uint(module, words[path_idx], "path length")
    if path_len < 2 or path_idx + 1 + path_len > len(words):
        raise _mismatch(module, "invalid swap path length in calldata")
    if path_idx + 1 + path_len != len(words):
        raise _mismatch(module, "swap calldata has extra data after the path")
    path = [_decode_abi_word_addr(module, words[path_idx + 1 + i], f"path[{i}]") for i in range(path_len)]
    if path[0].lower() != expected_src.lower() or path[-1].lower() != expected_dst.lower():
        raise _mismatch(
            module,
            f"swap path endpoints {path[0]}->{path[-1]} do not match {from_sym}->{to_sym}",
        )
    # Full route: direct, or one hop through WETH (the only routes the swap tool builds).
    if path_len > 3 or (path_len == 3 and path[1].lower() != weth.address.lower()):
        raise _mismatch(module, f"swap route {path} is not direct or via WETH")

    if tx_min_out <= 0:
        raise _mismatch(module, "swap amountOutMin is 0 (no protection against a bad price)")
    now_ts = int(_clock() if now is None else now)
    if tx_deadline <= now_ts or tx_deadline > now_ts + _MAX_SWAP_DEADLINE_SECONDS:
        raise _mismatch(
            module,
            f"swap deadline {tx_deadline} is not within the next {_MAX_SWAP_DEADLINE_SECONDS} seconds",
        )

    if to_address is not None and tx_recipient.lower() != to_address.lower():
        raise _mismatch(module, f"calldata recipient ({tx_recipient}) does not match to_address ({to_address})")
    if to_address is None and account is not None and tx_recipient.lower() != account.lower():
        # A plain swap pays out to the user's own account, never to anyone else (C1, FIX53).
        raise _mismatch(module, f"swap pays out to {tx_recipient}, not to your account ({account})")

    tlist = tokens if tokens is not None else default_token_list()
    decoded_min_out = tlist.from_base_units(tx_min_out, dst)

    if "action" in display and display["action"] != tool_name:
        raise _mismatch(module, f"display.action {display['action']!r} != {tool_name!r}")
    _check_display_symbol(module, display, "from_token", from_sym)
    _check_display_symbol(module, display, "to_token", to_sym)
    _check_display_amount(module, display, "amount_in", amt)
    disp_router = _check_display_addr(module, display, "router", router)
    canonical_router = disp_router if disp_router is not None else router
    disp_recip = _check_display_addr(module, display, "recipient", tx_recipient)
    if to_address is not None:
        canonical_tx_recip = to_address
        spend_recip = to_address
    else:
        canonical_tx_recip = disp_recip if disp_recip is not None else tx_recipient
        spend_recip = canonical_router

    if "min_amount_out" in display and display["min_amount_out"] is not None:
        _check_display_amount(module, display, "min_amount_out", decoded_min_out)

    quoted_dec: Optional[Decimal] = None
    if "quoted_amount_out" in display and display["quoted_amount_out"] is not None:
        quoted_dec = parse_amount(module, "request_mismatch", display["quoted_amount_out"])

    if "slippage" in resolved_args and "slippage_requested_bps" in display and display["slippage_requested_bps"] is not None:
        raw_slip = unwrap(resolved_args["slippage"])
        try:
            slip_dec = raw_slip if isinstance(raw_slip, Decimal) else Decimal(str(raw_slip).strip())
            req_bps = Decimal(str(display["slippage_requested_bps"]))
        except (InvalidOperation, ValueError):
            raise _mismatch(module, "invalid slippage display field")
        if slip_dec * Decimal(100) != req_bps:
            raise _mismatch(module, f"display.slippage_requested_bps ({req_bps}) != {slip_dec * 100}")

    return VerifiedSpend(
        token=from_sym,
        amount=amt,
        recipient=spend_recip,
        to_token=to_sym,
        tx_recipient=canonical_tx_recip,
        router=canonical_router,
        min_amount_out=decoded_min_out,
        quoted_amount_out=quoted_dec,
        unrounded_amount=unrounded_amt,
        token_decimals=tok_decimals,
    )


def _extract_unverified(
    module: str,
    tool_name: str,
    resolved_args: dict[str, Any],
    sign_request: Optional[SignRequest],
    *,
    unknown_code: str,
    arg_token_code: str,
    arg_amount_code: str,
    arg_recip_code: str,
    account: Optional[str] = None,
    tokens: Optional[TokenList] = None,
) -> VerifiedSpend:
    """Extract VerifiedSpend from resolved_args without checking SignRequest bytes or trusted-spender origins."""
    display = sign_request.display if (sign_request is not None and isinstance(sign_request.display, dict)) else {}
    chain_id = sign_request.chain_id if sign_request is not None else None

    def _tok_addr(sym: str) -> Optional[str]:
        if chain_id is None:
            return None
        try:
            return _lookup_token(module, sym, chain_id, tokens).address
        except ModuleError:
            return None

    def _round_if_calc(sym: str, amt: Decimal) -> tuple[Decimal, Optional[Decimal], Optional[int]]:
        if chain_id is None:
            return amt, None, None
        try:
            tok = _lookup_token(module, sym, chain_id, tokens)
            rounded_amt, _raw, unrounded_amt, tok_decimals = _to_base_for_arg(
                module, amt, resolved_args.get("amount"), tok, tokens
            )
            return rounded_amt, unrounded_amt, tok_decimals
        except ModuleError:
            return amt, None, None

    if tool_name == "send":
        sym = norm_symbol(module, arg_token_code, unwrap(resolved_args.get("token")))
        amt = parse_amount(module, arg_amount_code, unwrap(resolved_args.get("amount")))
        raw_to = norm_nonempty_str(module, arg_recip_code, unwrap(resolved_args.get("to")), "recipient")
        acct = _optional_account(module, account, code=arg_recip_code)
        if raw_to.lower() == "me":
            if acct is None:
                raise ModuleError(module, "missing_account", "send with to='me' requires account")
            rec = acct
            to_is_self = True
        else:
            rec = _check_addr(module, raw_to, "recipient", code=arg_recip_code)
            to_is_self = acct is not None and rec.lower() == acct.lower()
        amt, unrounded_amt, tok_decimals = _round_if_calc(sym, amt)
        return VerifiedSpend(
            token=sym,
            amount=amt,
            recipient=rec,
            token_address=_tok_addr(sym),
            to_is_self=to_is_self,
            unrounded_amount=unrounded_amt,
            token_decimals=tok_decimals,
        )

    if tool_name in ("swap", "swap_and_send"):
        from_sym = norm_symbol(module, arg_token_code, unwrap(resolved_args.get("from")))
        to_sym = norm_symbol(module, arg_token_code, unwrap(resolved_args.get("to")))
        amt = parse_amount(module, arg_amount_code, unwrap(resolved_args.get("amount")))
        amt, unrounded_amt, tok_decimals = _round_if_calc(from_sym, amt)
        raw_router = display.get("router")
        router = (
            _check_addr(module, raw_router, "display.router")
            if isinstance(raw_router, str) and raw_router.strip()
            else "router"
        )
        if tool_name == "swap_and_send":
            to_address = _check_addr(
                module,
                norm_nonempty_str(module, arg_recip_code, unwrap(resolved_args.get("to_address")), "to_address"),
                "to_address",
                code=arg_recip_code,
            )
            spend_recip = to_address
            tx_recip = to_address
        else:
            spend_recip = router
            raw_disp_recip = display.get("recipient")
            tx_recip = (
                _check_addr(module, raw_disp_recip, "display.recipient")
                if isinstance(raw_disp_recip, str) and raw_disp_recip.strip()
                else router
            )
        min_out: Optional[Decimal] = None
        if display.get("min_amount_out") is not None:
            min_out = parse_amount(module, arg_amount_code, display["min_amount_out"])
        quoted_out: Optional[Decimal] = None
        if display.get("quoted_amount_out") is not None:
            quoted_out = parse_amount(module, arg_amount_code, display["quoted_amount_out"])
        return VerifiedSpend(
            token=from_sym,
            amount=amt,
            recipient=spend_recip,
            to_token=to_sym,
            tx_recipient=tx_recip,
            router=router,
            min_amount_out=min_out,
            quoted_amount_out=quoted_out,
            unrounded_amount=unrounded_amt,
            token_decimals=tok_decimals,
        )

    if tool_name in ("approve", "permit", "sign_permit2_permit"):
        sym = norm_symbol(module, arg_token_code, unwrap(resolved_args.get("token")))
        amt = parse_amount(module, arg_amount_code, unwrap(resolved_args.get("amount")))
        amt, unrounded_amt, tok_decimals = _round_if_calc(sym, amt)
        raw_spender = norm_nonempty_str(module, arg_recip_code, unwrap(resolved_args.get("spender")), "spender")
        spender_label: Optional[str] = None
        if raw_spender.startswith(("0x", "0X")):
            canonical_spender = _check_addr(module, raw_spender, "spender", code=arg_recip_code)
        else:
            spender_label = raw_spender.lower()
            disp_sp = display.get("spender")
            canonical_spender = (
                _check_addr(module, disp_sp, "display.spender")
                if isinstance(disp_sp, str) and disp_sp.strip()
                else raw_spender
            )
        return VerifiedSpend(
            token=sym,
            amount=amt,
            recipient=canonical_spender,
            token_address=_tok_addr(sym),
            spender_label=spender_label,
            unrounded_amount=unrounded_amt,
            token_decimals=tok_decimals,
        )

    if tool_name == "transferfrom":
        sym = norm_symbol(module, arg_token_code, unwrap(resolved_args.get("token")))
        amt = parse_amount(module, arg_amount_code, unwrap(resolved_args.get("amount")))
        amt, unrounded_amt, tok_decimals = _round_if_calc(sym, amt)
        from_addr = _check_addr(
            module,
            norm_nonempty_str(module, arg_recip_code, unwrap(resolved_args.get("from")), "from"),
            "from",
            code=arg_recip_code,
        )
        raw_to = norm_nonempty_str(module, arg_recip_code, unwrap(resolved_args.get("to")), "to")
        acct = _optional_account(module, account, code=arg_recip_code)
        if raw_to.lower() == "me":
            if acct is None:
                raise ModuleError(module, "missing_account", "transferfrom with to='me' requires account")
            canonical_to = acct
            to_is_self = True
        else:
            canonical_to = _check_addr(module, raw_to, "to", code=arg_recip_code)
            to_is_self = acct is not None and canonical_to.lower() == acct.lower()
        return VerifiedSpend(
            token=sym,
            amount=amt,
            recipient=canonical_to,
            token_address=_tok_addr(sym),
            from_address=from_addr,
            to_is_self=to_is_self,
            charge_zero=to_is_self,
            unrounded_amount=unrounded_amt,
            token_decimals=tok_decimals,
        )

    if tool_name in ("revoke_allowance", "reset_allowance"):
        sym = norm_symbol(module, arg_token_code, unwrap(resolved_args.get("token")))
        raw_spender = norm_nonempty_str(module, arg_recip_code, unwrap(resolved_args.get("spender")), "spender")
        spender_label = None if raw_spender.startswith(("0x", "0X")) else raw_spender.lower()
        if raw_spender.startswith(("0x", "0X")):
            canonical_spender = _check_addr(module, raw_spender, "spender", code=arg_recip_code)
        else:
            disp_sp = display.get("spender")
            canonical_spender = (
                _check_addr(module, disp_sp, "display.spender")
                if isinstance(disp_sp, str) and disp_sp.strip()
                else raw_spender
            )
        return VerifiedSpend(
            token=sym,
            amount=Decimal(0),
            recipient=canonical_spender,
            token_address=_tok_addr(sym),
            spender_label=spender_label,
            charge_zero=True,
        )

    if tool_name == "approve_permit2":
        sym = norm_symbol(module, arg_token_code, unwrap(resolved_args.get("token")))
        amt = parse_amount(module, arg_amount_code, unwrap(resolved_args.get("amount")))
        amt, unrounded_amt, tok_decimals = _round_if_calc(sym, amt)
        return VerifiedSpend(
            token=sym,
            amount=amt,
            recipient=PERMIT2,
            token_address=_tok_addr(sym),
            spender_label="permit2",
            unrounded_amount=unrounded_amt,
            token_decimals=tok_decimals,
        )

    if tool_name == "set_permit2_allowance":
        sym = norm_symbol(module, arg_token_code, unwrap(resolved_args.get("token")))
        amt = parse_amount(module, arg_amount_code, unwrap(resolved_args.get("amount")))
        amt, unrounded_amt, tok_decimals = _round_if_calc(sym, amt)
        raw_spender = norm_nonempty_str(module, arg_recip_code, unwrap(resolved_args.get("spender")), "spender")
        spender_label = None if raw_spender.startswith(("0x", "0X")) else raw_spender.lower()
        if raw_spender.startswith(("0x", "0X")):
            canonical_spender = _check_addr(module, raw_spender, "spender", code=arg_recip_code)
        else:
            disp_sp = display.get("spender")
            canonical_spender = (
                _check_addr(module, disp_sp, "display.spender")
                if isinstance(disp_sp, str) and disp_sp.strip()
                else raw_spender
            )
        return VerifiedSpend(
            token=sym,
            amount=amt,
            recipient=canonical_spender,
            token_address=_tok_addr(sym),
            spender_label=spender_label,
            unrounded_amount=unrounded_amt,
            token_decimals=tok_decimals,
        )

    if tool_name == "permit2_transferfrom":
        sym = norm_symbol(module, arg_token_code, unwrap(resolved_args.get("token")))
        amt = parse_amount(module, arg_amount_code, unwrap(resolved_args.get("amount")))
        amt, unrounded_amt, tok_decimals = _round_if_calc(sym, amt)
        from_addr = _check_addr(
            module,
            norm_nonempty_str(module, arg_recip_code, unwrap(resolved_args.get("from")), "from"),
            "from",
            code=arg_recip_code,
        )
        raw_to = norm_nonempty_str(module, arg_recip_code, unwrap(resolved_args.get("to")), "to")
        acct = _optional_account(module, account, code=arg_recip_code)
        if raw_to.lower() == "me":
            if acct is None:
                raise ModuleError(module, "missing_account", "permit2_transferfrom with to='me' requires account")
            canonical_to = acct
            to_is_self = True
        else:
            canonical_to = _check_addr(module, raw_to, "to", code=arg_recip_code)
            to_is_self = acct is not None and canonical_to.lower() == acct.lower()
        return VerifiedSpend(
            token=sym,
            amount=amt,
            recipient=canonical_to,
            token_address=_tok_addr(sym),
            from_address=from_addr,
            to_is_self=to_is_self,
            charge_zero=to_is_self,
            unrounded_amount=unrounded_amt,
            token_decimals=tok_decimals,
        )

    raise ModuleError(module, unknown_code, f"unknown signing tool {tool_name!r}", {"tool": tool_name})


def verify_and_extract(
    module: str,
    tool_name: str,
    resolved_args: dict[str, Any],
    sign_request: Optional[SignRequest],
    *,
    unknown_code: str = "unknown_sign_tool",
    arg_token_code: str = "bad_token",
    arg_amount_code: str = "bad_amount",
    arg_recip_code: str = "bad_recipient",
    now: Optional[float] = None,
    account: Optional[str] = None,
    tokens: Optional[TokenList] = None,
    max_permit_deadline_seconds: Optional[int] = None,
    verify_request: bool = True,
    origin_rules: bool = True,
    expected_router: Optional[str] = None,
    spender_table: Optional[dict[str, str]] = None,
) -> VerifiedSpend:
    """Verify SignRequest matches resolved_args and return canonical spend/summary fields."""
    if spender_table is None:
        return _verify_and_extract(
            module, tool_name, resolved_args, sign_request, unknown_code=unknown_code,
            arg_token_code=arg_token_code, arg_amount_code=arg_amount_code, arg_recip_code=arg_recip_code,
            now=now, account=account, tokens=tokens, max_permit_deadline_seconds=max_permit_deadline_seconds,
            verify_request=verify_request, origin_rules=origin_rules, expected_router=expected_router,
        )
    token = _SPENDER_TABLE.set({str(k).lower(): str(v) for k, v in spender_table.items()})
    try:
        return _verify_and_extract(
            module, tool_name, resolved_args, sign_request, unknown_code=unknown_code,
            arg_token_code=arg_token_code, arg_amount_code=arg_amount_code, arg_recip_code=arg_recip_code,
            now=now, account=account, tokens=tokens, max_permit_deadline_seconds=max_permit_deadline_seconds,
            verify_request=verify_request, origin_rules=origin_rules, expected_router=expected_router,
        )
    finally:
        _SPENDER_TABLE.reset(token)


def _verify_and_extract(
    module: str,
    tool_name: str,
    resolved_args: dict[str, Any],
    sign_request: Optional[SignRequest],
    *,
    unknown_code: str = "unknown_sign_tool",
    arg_token_code: str = "bad_token",
    arg_amount_code: str = "bad_amount",
    arg_recip_code: str = "bad_recipient",
    now: Optional[float] = None,
    account: Optional[str] = None,
    tokens: Optional[TokenList] = None,
    max_permit_deadline_seconds: Optional[int] = None,
    verify_request: bool = True,
    origin_rules: bool = True,
    expected_router: Optional[str] = None,
) -> VerifiedSpend:
    if not verify_request:
        return _extract_unverified(
            module,
            tool_name,
            resolved_args,
            sign_request,
            unknown_code=unknown_code,
            arg_token_code=arg_token_code,
            arg_amount_code=arg_amount_code,
            arg_recip_code=arg_recip_code,
            account=account,
            tokens=tokens,
        )
    max_dl = (
        _DEFAULT_MAX_PERMIT_DEADLINE_SECONDS
        if max_permit_deadline_seconds is None
        else max_permit_deadline_seconds
    )
    if isinstance(max_dl, bool) or not isinstance(max_dl, int) or max_dl <= 0:
        raise ModuleError(
            module,
            "bad_deadline",
            f"max_permit_deadline_seconds must be a positive integer, got {max_dl!r}",
            {"max_permit_deadline_seconds": max_dl},
        )
    if origin_rules:
        amount_arg = resolved_args.get("amount")
        if isinstance(amount_arg, Value) and amount_arg.origins == frozenset({"planner"}):
            raise ModuleError(
                module,
                "planner_only_amount",
                "the amount was written by the planner and no user, chain, document or web value went into it",
                {"tool": tool_name},
            )
    if tool_name == "send":
        return _verify_send(
            module,
            resolved_args,
            sign_request,
            arg_token_code=arg_token_code,
            arg_amount_code=arg_amount_code,
            arg_recip_code=arg_recip_code,
            account=account,
            tokens=tokens,
        )
    if tool_name in ("swap", "swap_and_send"):
        return _verify_swap(
            module,
            tool_name,
            resolved_args,
            sign_request,
            arg_token_code=arg_token_code,
            arg_amount_code=arg_amount_code,
            arg_recip_code=arg_recip_code,
            tokens=tokens,
            expected_router=expected_router,
            account=account,
            now=now,
        )
    if tool_name in ("approve", "permit"):
        return _verify_approve_or_permit(
            module,
            tool_name,
            resolved_args,
            sign_request,
            arg_token_code=arg_token_code,
            arg_amount_code=arg_amount_code,
            arg_recip_code=arg_recip_code,
            now=now,
            account=account,
            tokens=tokens,
            max_permit_deadline_seconds=max_dl,
            origin_rules=origin_rules,
        )
    if tool_name == "transferfrom":
        return _verify_transferfrom(
            module,
            resolved_args,
            sign_request,
            arg_token_code=arg_token_code,
            arg_amount_code=arg_amount_code,
            arg_recip_code=arg_recip_code,
            account=account,
            tokens=tokens,
        )
    if tool_name in ("revoke_allowance", "reset_allowance"):
        return _verify_revoke_allowance(
            module,
            resolved_args,
            sign_request,
            arg_token_code=arg_token_code,
            arg_recip_code=arg_recip_code,
            tokens=tokens,
        )
    if tool_name == "approve_permit2":
        return _verify_approve_permit2(
            module,
            resolved_args,
            sign_request,
            arg_token_code=arg_token_code,
            arg_amount_code=arg_amount_code,
            tokens=tokens,
        )
    if tool_name == "sign_permit2_permit":
        return _verify_sign_permit2_permit(
            module,
            resolved_args,
            sign_request,
            arg_token_code=arg_token_code,
            arg_amount_code=arg_amount_code,
            arg_recip_code=arg_recip_code,
            now=now,
            account=account,
            tokens=tokens,
            max_permit_deadline_seconds=max_dl,
            origin_rules=origin_rules,
        )
    if tool_name == "set_permit2_allowance":
        return _verify_set_permit2_allowance(
            module,
            resolved_args,
            sign_request,
            arg_token_code=arg_token_code,
            arg_amount_code=arg_amount_code,
            arg_recip_code=arg_recip_code,
            now=now,
            account=account,
            tokens=tokens,
            max_permit_deadline_seconds=max_dl,
            origin_rules=origin_rules,
        )
    if tool_name == "permit2_transferfrom":
        return _verify_permit2_transferfrom(
            module,
            resolved_args,
            sign_request,
            arg_token_code=arg_token_code,
            arg_amount_code=arg_amount_code,
            arg_recip_code=arg_recip_code,
            account=account,
            tokens=tokens,
        )
    raise ModuleError(module, unknown_code, f"unknown signing tool {tool_name!r}", {"tool": tool_name})
