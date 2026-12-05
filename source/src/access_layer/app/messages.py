"""Deterministic plain-text chat messages built from a completed DAG run report.

Purpose:
    Turn a RunReport and its DAG nodes into a list of user-facing action and answer
    messages in warm, plain English using shared DisplayNames, without calling any
    model, network, or RPC.

Inputs / Outputs:
    - build_messages(nodes, report, entries, address_book, *, secret_values=(),
      display_names=None, wallet_address=None, chain_id=None, exchange_options=()) -> list[dict]

Failure codes:
    - None (pure best-effort formatting; missing fields fall back to safe defaults).
"""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Mapping, Optional, Sequence

from ..core.help_topics import HELP_TOPIC_IDS

from ..core import ModuleError, build_marker, parse_marker
from ..core.tokens import TokenList, format_amount
from ..dag.executor import RunReport
from ..dag.parser import Arg, Node, parse_call
from ..tools.base import PERMIT2
from .display_names import (
    DisplayNames,
    format_allowance_amount,
    format_chain_name,
    format_spender_key,
    friendly_error_message,
    is_unlimited_allowance,
    short_address,
    short_hash,
)

SIGNING_TOOLS = frozenset({
    "send",
    "swap",
    "swap_and_send",
    "approve",
    "permit",
    "approve_permit2",
    "sign_permit2_permit",
    "revoke_allowance",
    "transferfrom",
    "set_permit2_allowance",
    "permit2_transferfrom",
})

_OUTPUT_REF_RE = re.compile(r"<output_(\d+)>")
_ADDR_RE = re.compile(r"0x[0-9a-fA-F]{40}")
_STANDALONE_ADDR_RE = re.compile(r"(?<![0-9a-fA-F])0x[0-9a-fA-F]{40}(?![0-9a-fA-F])")
_APPROVAL_TO_LABELED_ADDR_RE = re.compile(r"(\bto\s+)([^,\n(]+?)\s+\((0x[0-9a-fA-F]{40})\)")
_APPROVAL_LABELED_ADDR_RE = re.compile(r"\b([A-Za-z][A-Za-z0-9_]*)\s+\((0x[0-9a-fA-F]{40})\)")
_BRACKET_LABEL_RE = re.compile(r"\[([^\]]+)\]")
_CHAIN_ID_IN_TEXT_RE = re.compile(r"\b(?:chain\s+id\s*[:=]\s*|chain_id\s*[:=]?\s*|chain\s+)(\d+)\b", re.IGNORECASE)
_HELP_LINK_MARKER_RE = re.compile(r"\s*\[\[OPEN_HELP(?::([a-z0-9-]{1,40}))?\]\]\s*")
_PROVENANCE_BADGES = frozenset({"UNTRUSTED", "CALCULATED"})
_MAX_MESSAGE_LEN = 2000


def _replace_chain_ids(text: str) -> str:
    """Replace bare numeric chain references (e.g. 'chain 11155111') with the network name."""
    if not text:
        return text
    return _CHAIN_ID_IN_TEXT_RE.sub(lambda m: format_chain_name(int(m.group(1))), text)


def _scrub(text: str, secrets: tuple[str, ...]) -> str:
    out = text
    for sec in secrets:
        if sec:
            out = out.replace(sec, "[REDACTED]")
    return out


def _truncate(text: str) -> str:
    if len(text) > _MAX_MESSAGE_LEN:
        return text[:_MAX_MESSAGE_LEN]
    return text


def _format_val(val: Any) -> str:
    if isinstance(val, Decimal):
        return format_amount(val)
    if isinstance(val, bool):
        return "yes" if val else "no"
    return str(val)


def _entry_map(entries: Sequence[Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for e in entries:
        ph = getattr(e, "placeholder", None)
        val = getattr(e, "value", None)
        if isinstance(ph, str) and isinstance(val, str):
            out[ph] = val
    return out


def _resolve_arg_text(arg: Arg, entry_by_ph: dict[str, str], report: RunReport) -> str:
    if arg.kind == "output":
        m = _OUTPUT_REF_RE.fullmatch(arg.raw)
        if m:
            pid = f"n{m.group(1)}"
            if pid in report.outputs:
                return _format_val(report.outputs[pid])
    if arg.raw in entry_by_ph:
        return entry_by_ph[arg.raw]
    return arg.raw


def _book_by_addr(address_book: dict[str, str]) -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {}
    for name, addr in address_book.items():
        if isinstance(name, str) and isinstance(addr, str) and addr.strip():
            out[addr.strip().lower()] = (name.strip(), addr.strip())
    return out


def _entry_ens_map(entries: Sequence[Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for e in entries:
        ph = getattr(e, "placeholder", None)
        meta = getattr(e, "meta", None)
        if isinstance(ph, str) and isinstance(meta, dict):
            ens_name = meta.get("ens")
            if isinstance(ens_name, str) and ens_name.strip():
                out[ph] = ens_name.strip()
    return out


def _collect_run_ens_by_addr(entries: Sequence[Any], report: RunReport) -> dict[str, str]:
    ens_by_addr: dict[str, str] = {}
    for e in entries:
        val = getattr(e, "value", None)
        meta = getattr(e, "meta", None)
        if isinstance(val, str) and isinstance(meta, dict) and _ADDR_RE.fullmatch(val.strip()):
            ens_name = meta.get("ens")
            if isinstance(ens_name, str) and ens_name.strip():
                ens_by_addr[val.strip().lower()] = ens_name.strip()
    for sid, meta in (report.output_meta or {}).items():
        if not isinstance(meta, dict):
            continue
        ens_name = meta.get("ens")
        out_val = report.outputs.get(sid)
        if (
            isinstance(ens_name, str)
            and ens_name.strip()
            and isinstance(out_val, str)
            and _ADDR_RE.fullmatch(out_val.strip())
        ):
            ens_by_addr[out_val.strip().lower()] = ens_name.strip()
    return ens_by_addr


def _ens_name_for_arg(
    arg: Arg,
    entry_ens_by_ph: dict[str, str],
    report: Optional[RunReport] = None,
) -> Optional[str]:
    if arg.kind == "placeholder":
        return entry_ens_by_ph.get(arg.raw)
    if arg.kind == "output" and report is not None:
        m = _OUTPUT_REF_RE.fullmatch(arg.raw)
        if m:
            meta = report.output_meta.get(f"n{m.group(1)}", {})
            if isinstance(meta, dict):
                ens_name = meta.get("ens")
                if isinstance(ens_name, str) and ens_name.strip():
                    return ens_name.strip()
    return None


def _summary_fields(summary: Optional[dict[str, Any]]) -> dict[str, str]:
    fields: dict[str, str] = {}
    if not isinstance(summary, dict):
        return fields
    for line in summary.get("lines") or []:
        if not isinstance(line, str) or ": " not in line:
            continue
        key, val = line.split(": ", 1)
        fields[key.strip()] = val.strip()
    return fields


def _strip_provenance(val: str) -> str:
    for suffix in (" [UNTRUSTED]", " [CALCULATED]"):
        if val.endswith(suffix):
            val = val[: -len(suffix)].rstrip()
    # Strip balanced trailing parenthetical provenance notes like "(calculated from your ETH balance (2 ETH))",
    # while keeping raw addresses like "(0x7099...)".
    while val.endswith(")"):
        depth = 0
        open_idx = -1
        for i in range(len(val) - 1, -1, -1):
            ch = val[i]
            if ch == ")":
                depth += 1
            elif ch == "(":
                depth -= 1
                if depth == 0:
                    open_idx = i
                    break
        if open_idx <= 0 or val[open_idx - 1] != " ":
            break
        inner = val[open_idx + 1 : -1]
        if _ADDR_RE.fullmatch(inner):
            break
        val = val[:open_idx].rstrip()
    return val


def _extract_addr(text: str) -> Optional[str]:
    m = _ADDR_RE.search(text)
    return m.group(0) if m else None


def _format_amt_tok(amt_raw: str, tok_raw: str, dn: DisplayNames) -> str:
    tok = dn.format_token(tok_raw)
    try:
        amt = format_amount(amt_raw)
    except Exception:  # noqa: BLE001
        amt = amt_raw.strip()
    return f"{amt} {tok}".strip()


def _format_amt_tok_field(raw_field: str, dn: DisplayNames) -> str:
    cleaned = _strip_provenance(raw_field).strip()
    if not cleaned:
        return ""
    parts = cleaned.split(None, 1)
    if len(parts) == 2:
        return f"{parts[0]} {dn.format_token(parts[1])}"
    return dn.format_token(cleaned)


def _format_spender_label(raw_label: str) -> str:
    cleaned = raw_label.strip()
    if cleaned.lower() in ("you", "me"):
        return "your wallet"
    return format_spender_key(cleaned)


def _signing_party_display(
    raw_line: str,
    arg: Optional[Arg],
    entry_ens_by_ph: dict[str, str],
    entry_by_ph: dict[str, str],
    dn: DisplayNames,
    report: RunReport,
) -> str:
    """Format a recipient, sender, or spender for a signing step: name NEXT TO short address."""
    cleaned_line = _strip_provenance(raw_line)
    addr = _extract_addr(cleaned_line) or _extract_addr(raw_line)
    if addr is None and arg is not None:
        candidate = _resolve_arg_text(arg, entry_by_ph, report)
        if _ADDR_RE.fullmatch(candidate.strip()):
            addr = candidate.strip()

    ens = _ens_name_for_arg(arg, entry_ens_by_ph, report) if arg is not None else None

    if "your account" in cleaned_line.lower() or "your wallet" in cleaned_line.lower():
        own = addr or dn.wallet_address
        if own and _ADDR_RE.fullmatch(own):
            return f"your wallet ({short_address(own)})"
        return "your wallet"

    if addr is not None:
        named = dn.lookup_name(addr, ens_hint=ens)
        if named is not None:
            return f"{named} ({short_address(addr)})"
        bm = _BRACKET_LABEL_RE.search(cleaned_line)
        if bm:
            raw_lbl = bm.group(1).strip()
            if raw_lbl and raw_lbl.upper() not in _PROVENANCE_BADGES:
                lbl = _format_spender_label(raw_lbl)
                return f"{lbl} ({short_address(addr)})"
        return short_address(addr)

    bm = _BRACKET_LABEL_RE.search(cleaned_line)
    if bm:
        raw_lbl = bm.group(1).strip()
        if raw_lbl and raw_lbl.upper() not in _PROVENANCE_BADGES:
            return _format_spender_label(raw_lbl)
    if arg is not None:
        resolved = _resolve_arg_text(arg, entry_by_ph, report)
        return _format_spender_label(resolved)
    return cleaned_line.strip()


def _answer_spender_display(
    meta: dict[str, Any],
    arg: Optional[Arg],
    entry_ens_by_ph: dict[str, str],
    entry_by_ph: dict[str, str],
    dn: DisplayNames,
    report: RunReport,
) -> str:
    spender_addr = str(meta.get("spender") or "").strip()
    if not spender_addr and arg is not None:
        cand = _resolve_arg_text(arg, entry_by_ph, report).strip()
        if _ADDR_RE.fullmatch(cand):
            spender_addr = cand
    ens = _ens_name_for_arg(arg, entry_ens_by_ph, report) if arg is not None else None
    if spender_addr and _ADDR_RE.fullmatch(spender_addr):
        named = dn.lookup_name(spender_addr, ens_hint=ens)
        if named is not None:
            return named
    spender_label = str(meta.get("spender_label") or "").strip()
    if spender_label and not _ADDR_RE.fullmatch(spender_label):
        return _format_spender_label(spender_label)
    if spender_addr:
        return dn.format_address(spender_addr, ens_hint=ens)
    if arg is not None:
        resolved = _resolve_arg_text(arg, entry_by_ph, report).strip()
        if resolved:
            return _format_spender_label(resolved)
    return spender_label or "that contract"


def _error_for_step(sid: str, report: RunReport) -> Optional[dict[str, Any]]:
    candidates = {sid, f"{sid}.reset", f"{sid}.approve", f"{sid}.approve.reset"}
    for err in report.errors:
        if not isinstance(err, dict):
            continue
        details = err.get("details")
        if isinstance(details, dict) and details.get("node_id") in candidates:
            return err
    return None


def _tx_hash_suffix(sid: str, status: str, report: RunReport) -> str:
    if status != "ok":
        return ""
    out = report.outputs.get(sid)
    if not isinstance(out, dict):
        return ""
    tx_hash = out.get("hash") or out.get("tx_hash")
    if isinstance(tx_hash, str) and tx_hash.strip():
        return f" Transaction {short_hash(tx_hash.strip())}."
    return ""


def _build_signing_message(
    sid: str,
    tool: str,
    args: list[Arg],
    status: str,
    report: RunReport,
    entry_ens_by_ph: dict[str, str],
    entry_by_ph: dict[str, str],
    dn: DisplayNames,
) -> str:
    if status in ("denied", "failed", "cancelled"):
        err = _error_for_step(sid, report)
        if status == "denied" or (err and err.get("code") in ("denied", "rejected")):
            return "I didn't send it because you said no."
        if status == "cancelled" or (err and err.get("code") in ("run_cancelled", "cancelled", "stopped")):
            return "I stopped before sending because the request was cancelled."
        if err is not None:
            code = str(err.get("code") or "")
            mod = str(err.get("module") or "")
            raw_msg = str(err.get("message") or "")
            return _replace_chain_ids(friendly_error_message(code, raw_msg, module=mod))
        if report.cancel_reason:
            return _replace_chain_ids(friendly_error_message(str(report.cancel_reason)))
        return "I couldn't complete this step."

    is_preview = report.preview or status == "preview"
    fields = _summary_fields(report.summaries.get(sid))
    has_reset = f"{sid}.reset" in report.status or f"{sid}.approve.reset" in report.status
    reset_note = " (resetting the old allowance to zero first)" if has_reset else ""
    hash_sfx = _tx_hash_suffix(sid, status, report)

    if tool == "send":
        amt_tok = _format_amt_tok_field(fields.get("Amount", ""), dn)
        if not amt_tok and len(args) >= 3:
            amt_tok = _format_amt_tok(
                _resolve_arg_text(args[1], entry_by_ph, report),
                _resolve_arg_text(args[2], entry_by_ph, report),
                dn,
            )
        recip_disp = _signing_party_display(
            fields.get("Recipient", ""),
            args[0] if args else None,
            entry_ens_by_ph,
            entry_by_ph,
            dn,
            report,
        )
        if is_preview:
            return f"Here's what would happen: I'd send {amt_tok} to {recip_disp}{reset_note}."
        return f"Done! I sent {amt_tok} to {recip_disp}{reset_note}.{hash_sfx}"

    if tool == "approve":
        amt_tok = _format_amt_tok_field(fields.get("Allowance amount", ""), dn)
        if not amt_tok and len(args) >= 3:
            amt_tok = _format_amt_tok(
                _resolve_arg_text(args[2], entry_by_ph, report),
                _resolve_arg_text(args[0], entry_by_ph, report),
                dn,
            )
        spender_disp = _signing_party_display(
            fields.get("Spender", ""),
            args[1] if len(args) > 1 else None,
            entry_ens_by_ph,
            entry_by_ph,
            dn,
            report,
        )
        if is_preview:
            return f"Here's what would happen: I'd approve {spender_disp} to spend up to {amt_tok}{reset_note}."
        return f"Done! I approved {spender_disp} to spend up to {amt_tok}{reset_note}.{hash_sfx}"

    if tool == "revoke_allowance":
        tok = _strip_provenance(fields.get("Token", "")).split(" ", 1)[0]
        if not tok and args:
            tok = _resolve_arg_text(args[0], entry_by_ph, report)
        tok = dn.format_token(tok)
        spender_disp = _signing_party_display(
            fields.get("Spender", ""),
            args[1] if len(args) > 1 else None,
            entry_ens_by_ph,
            entry_by_ph,
            dn,
            report,
        )
        if is_preview:
            return f"Here's what would happen: I'd revoke {spender_disp}'s permission to spend your {tok}."
        return f"Done! I revoked {spender_disp}'s permission to spend your {tok}.{hash_sfx}"

    if tool in ("swap", "swap_and_send"):
        amt_from = _format_amt_tok_field(fields.get("Amount sold", ""), dn)
        raw_to_tok = _strip_provenance(fields.get("Buy token", "")).strip()
        to_tok = dn.format_token(raw_to_tok) if raw_to_tok else ""
        if not amt_from and len(args) >= 3:
            amt_from = _format_amt_tok(
                _resolve_arg_text(args[2], entry_by_ph, report),
                _resolve_arg_text(args[0], entry_by_ph, report),
                dn,
            )
        if not to_tok and len(args) >= 2:
            to_tok = dn.format_token(_resolve_arg_text(args[1], entry_by_ph, report))
        ex_label = fields.get("Exchange", "").strip()
        if ex_label:
            ex_label = dn.format_address(ex_label) if _ADDR_RE.fullmatch(ex_label) else format_spender_key(ex_label)
        ex_part = f" on {ex_label}" if ex_label else ""
        if tool == "swap_and_send":
            recip_disp = _signing_party_display(
                fields.get("Recipient", ""),
                args[3] if len(args) > 3 else None,
                entry_ens_by_ph,
                entry_by_ph,
                dn,
                report,
            )
            if is_preview:
                return f"Here's what would happen: I'd swap {amt_from} for {to_tok}{ex_part} and send it to {recip_disp}{reset_note}."
            return f"Done! I swapped {amt_from} for {to_tok}{ex_part} and sent it to {recip_disp}{reset_note}.{hash_sfx}"
        if is_preview:
            return f"Here's what would happen: I'd swap {amt_from} for {to_tok}{ex_part}{reset_note}."
        return f"Done! I swapped {amt_from} for {to_tok}{ex_part}{reset_note}.{hash_sfx}"

    if tool == "permit":
        amt_tok = _format_amt_tok_field(fields.get("Permitted amount", ""), dn)
        if not amt_tok and len(args) >= 3:
            amt_tok = _format_amt_tok(
                _resolve_arg_text(args[2], entry_by_ph, report),
                _resolve_arg_text(args[0], entry_by_ph, report),
                dn,
            )
        spender_disp = _signing_party_display(
            fields.get("Spender", ""),
            args[1] if len(args) > 1 else None,
            entry_ens_by_ph,
            entry_by_ph,
            dn,
            report,
        )
        if is_preview:
            return f"Here's what would happen: I'd sign a permit allowing {spender_disp} to spend up to {amt_tok}."
        return f"Done! I signed a permit allowing {spender_disp} to spend up to {amt_tok}.{hash_sfx}"

    if tool == "approve_permit2":
        amt_tok = _format_amt_tok_field(fields.get("Allowance amount", ""), dn)
        if not amt_tok and len(args) >= 2:
            amt_tok = _format_amt_tok(
                _resolve_arg_text(args[1], entry_by_ph, report),
                _resolve_arg_text(args[0], entry_by_ph, report),
                dn,
            )
        permit2_disp = _signing_party_display(
            fields.get("Spender", "") or f"{PERMIT2} [permit2]",
            None,
            entry_ens_by_ph,
            entry_by_ph,
            dn,
            report,
        )
        if is_preview:
            return f"Here's what would happen: I'd approve {permit2_disp} to handle up to {amt_tok}{reset_note}."
        return f"Done! I approved {permit2_disp} to handle up to {amt_tok}{reset_note}.{hash_sfx}"

    if tool == "sign_permit2_permit":
        amt_tok = _format_amt_tok_field(fields.get("Permitted amount", ""), dn)
        if not amt_tok and len(args) >= 3:
            amt_tok = _format_amt_tok(
                _resolve_arg_text(args[2], entry_by_ph, report),
                _resolve_arg_text(args[0], entry_by_ph, report),
                dn,
            )
        spender_disp = _signing_party_display(
            fields.get("Spender", ""),
            args[1] if len(args) > 1 else None,
            entry_ens_by_ph,
            entry_by_ph,
            dn,
            report,
        )
        if is_preview:
            return f"Here's what would happen: I'd sign a Permit2 permit allowing {spender_disp} to spend up to {amt_tok}."
        return f"Done! I signed a Permit2 permit allowing {spender_disp} to spend up to {amt_tok}.{hash_sfx}"

    if tool == "set_permit2_allowance":
        amt_tok = _format_amt_tok_field(fields.get("Permitted amount", ""), dn)
        if not amt_tok and len(args) >= 3:
            amt_tok = _format_amt_tok(
                _resolve_arg_text(args[2], entry_by_ph, report),
                _resolve_arg_text(args[0], entry_by_ph, report),
                dn,
            )
        spender_disp = _signing_party_display(
            fields.get("Spender", ""),
            args[1] if len(args) > 1 else None,
            entry_ens_by_ph,
            entry_by_ph,
            dn,
            report,
        )
        if is_preview:
            return f"Here's what would happen: I'd give {spender_disp} a Permit2 allowance of up to {amt_tok}."
        return f"Done! I gave {spender_disp} a Permit2 allowance of up to {amt_tok}.{hash_sfx}"

    # transferfrom / permit2_transferfrom
    via = " through Permit2" if tool == "permit2_transferfrom" else ""
    amt_tok = _format_amt_tok_field(fields.get("Amount", ""), dn)
    if not amt_tok and len(args) >= 4:
        amt_tok = _format_amt_tok(
            _resolve_arg_text(args[3], entry_by_ph, report),
            _resolve_arg_text(args[0], entry_by_ph, report),
            dn,
        )
    from_disp = _signing_party_display(
        fields.get("From", ""),
        args[1] if len(args) > 1 else None,
        entry_ens_by_ph,
        entry_by_ph,
        dn,
        report,
    )
    to_disp = _signing_party_display(
        fields.get("To", ""),
        args[2] if len(args) > 2 else None,
        entry_ens_by_ph,
        entry_by_ph,
        dn,
        report,
    )
    if is_preview:
        return f"Here's what would happen: I'd transfer {amt_tok} from {from_disp} to {to_disp}{via}."
    return f"Done! I transferred {amt_tok} from {from_disp} to {to_disp}{via}.{hash_sfx}"


def _format_list_approvals_text(text: str, dn: DisplayNames) -> str:
    """Format spender labels and bare 40-hex addresses in list_approvals output using DisplayNames."""
    if not text or "0x" not in text:
        return text

    def _repl_to_labeled(m: re.Match[str]) -> str:
        prefix, _raw_label, addr = m.group(1), m.group(2), m.group(3)
        return f"{prefix}{dn.format_address(addr, with_address=True)}"

    out = _APPROVAL_TO_LABELED_ADDR_RE.sub(_repl_to_labeled, text)

    def _repl_labeled(m: re.Match[str]) -> str:
        _raw_key, addr = m.group(1), m.group(2)
        return dn.format_address(addr, with_address=True)

    out = _APPROVAL_LABELED_ADDR_RE.sub(_repl_labeled, out)

    def _repl_bare(m: re.Match[str]) -> str:
        addr = m.group(0)
        return dn.format_address(addr, with_address=True)

    return _STANDALONE_ADDR_RE.sub(_repl_bare, out)


def _indefinite_article(phrase: str) -> str:
    word = phrase.lstrip().split(" ", 1)[0].lower() if phrase.strip() else ""
    return "an" if word[:1] in ("a", "e", "i", "o", "u") else "a"


def _format_yes_no_answer(raw_out: Any, description: str, source_label: str) -> str:
    """Turn a bare 'yes'/'no' result plus its question/description into a readable sentence."""
    is_yes = str(raw_out).strip().lower() == "yes"
    desc = " ".join((description or "").strip().split()).rstrip("?!.").strip()
    if not desc:
        return "Yes." if is_yes else "No."

    clause = re.sub(r"^(?:whether|if)\s+", "", desc, flags=re.IGNORECASE).strip()

    # "is there any <rest>" / "there is any <rest>"
    m = re.match(r"^(?:is\s+there|there\s+is)\s+any\s+(.+)$", clause, flags=re.IGNORECASE)
    if m:
        rest = m.group(1).strip()
        return f"Yes, there is {_indefinite_article(rest)} {rest}." if is_yes else f"No, there is no {rest}."

    # "are there any <rest>" / "there are any <rest>"
    m = re.match(r"^(?:are\s+there|there\s+are)\s+any\s+(.+)$", clause, flags=re.IGNORECASE)
    if m:
        rest = m.group(1).strip()
        return f"Yes, there are {rest}." if is_yes else f"No, there are no {rest}."

    # "is there <rest>" / "there is <rest>"
    m = re.match(r"^(?:is\s+there|there\s+is)\s+(.+)$", clause, flags=re.IGNORECASE)
    if m:
        rest = m.group(1).strip()
        return f"Yes, there is {rest}." if is_yes else f"No, there is not {rest}."

    # "are there <rest>" / "there are <rest>"
    m = re.match(r"^(?:are\s+there|there\s+are)\s+(.+)$", clause, flags=re.IGNORECASE)
    if m:
        rest = m.group(1).strip()
        return f"Yes, there are {rest}." if is_yes else f"No, there are not {rest}."

    # "does <subj> (have|contain|include|mention) [any] <rest>"
    m = re.match(
        r"^does\s+(.+?)\s+(have|contain|include|mention)\s+(?:(any)\s+)?(.+)$",
        clause,
        flags=re.IGNORECASE,
    )
    if m:
        subj, verb, had_any, rest = m.group(1).strip(), m.group(2).lower(), m.group(3), m.group(4).strip()
        verb_3s = "has" if verb == "have" else f"{verb}s"
        if is_yes:
            obj = f"{_indefinite_article(rest)} {rest}" if had_any else rest
            return f"Yes, {subj} {verb_3s} {obj}."
        obj = f"any {rest}" if had_any else rest
        return f"No, {subj} does not {verb} {obj}."

    # "<subj> (has|contains|includes|mentions) [any] <rest>"
    m = re.match(
        r"^(.+?)\s+(has|contains|includes|mentions)\s+(?:(any)\s+)?(.+)$",
        clause,
        flags=re.IGNORECASE,
    )
    if m:
        subj, verb_3s, had_any, rest = m.group(1).strip(), m.group(2).lower(), m.group(3), m.group(4).strip()
        base_verb = "have" if verb_3s == "has" else verb_3s[:-1]
        if is_yes:
            obj = f"{_indefinite_article(rest)} {rest}" if had_any else rest
            return f"Yes, {subj} {verb_3s} {obj}."
        obj = f"any {rest}" if had_any else rest
        return f"No, {subj} does not {base_verb} {obj}."

    # "any <rest>" (e.g. "any link in this doc")
    m = re.match(r"^any\s+(.+)$", clause, flags=re.IGNORECASE)
    if m:
        rest = m.group(1).strip()
        return f"Yes, there is {_indefinite_article(rest)} {rest}." if is_yes else f"No, there is no {rest}."

    # Fallback: clear affirmative/negative with context
    return (
        f"Yes — {clause} (from {source_label})."
        if is_yes
        else f"No — {clause} is not indicated (from {source_label})."
    )


def _build_answer_message(
    sid: str,
    node: Node,
    tool: str,
    args: list[Arg],
    report: RunReport,
    entry_ens_by_ph: dict[str, str],
    entry_by_ph: dict[str, str],
    book_by_addr: dict[str, tuple[str, str]],
    dn: DisplayNames,
) -> Optional[dict[str, Any]]:
    raw_out = report.outputs.get(sid)
    meta = report.output_meta.get(sid, {})

    if tool == "list_approvals":
        # Built by the tool from the app's own record: format any bare addresses or internal spender keys.
        return {
            "kind": "answer",
            "step": sid,
            "text": _format_list_approvals_text(str(raw_out), dn),
            "source": None,
            "untrusted": False,
        }

    if tool == "get_bal":
        raw_tok = str(meta.get("symbol") or (_resolve_arg_text(args[0], entry_by_ph, report) if args else ""))
        tok = dn.format_token(raw_tok)
        return {
            "kind": "answer",
            "step": sid,
            "text": f"You have {_format_val(raw_out)} {tok} in your wallet.",
            "source": None,
            "untrusted": False,
        }

    if tool in ("allowance", "get_permit2_allowance"):
        spender_disp = _answer_spender_display(
            meta,
            args[2] if len(args) > 2 else None,
            entry_ens_by_ph,
            entry_by_ph,
            dn,
            report,
        )
        tok = dn.format_token(str(meta.get("token") or (_resolve_arg_text(args[0], entry_by_ph, report) if args else "")))
        exp_sfx = " (expired)" if (tool == "get_permit2_allowance" and meta.get("expired") is True) else ""
        unlimited = bool(meta.get("unlimited")) or is_unlimited_allowance(raw_out)
        if unlimited:
            text = f"{spender_disp} is allowed to spend any amount of your {tok} (unlimited){exp_sfx}."
        elif isinstance(raw_out, (Decimal, int)) and not isinstance(raw_out, bool) and raw_out == 0:
            text = f"{spender_disp} is not currently allowed to spend your {tok}{exp_sfx}."
        else:
            amt = format_allowance_amount(raw_out)
            text = f"{spender_disp} is allowed to spend up to {amt} of your {tok}{exp_sfx}."
        return {
            "kind": "answer",
            "step": sid,
            "text": text,
            "source": None,
            "untrusted": False,
        }

    if tool == "get_permit2_expiry_time":
        spender_disp = _answer_spender_display(
            meta,
            args[2] if len(args) > 2 else None,
            entry_ens_by_ph,
            entry_by_ph,
            dn,
            report,
        )
        tok = dn.format_token(str(meta.get("token") or (_resolve_arg_text(args[0], entry_by_ph, report) if args else "")))
        if isinstance(raw_out, str) and parse_marker(raw_out) is not None:
            time_part = raw_out
        elif isinstance(raw_out, int) and not isinstance(raw_out, bool):
            try:
                time_part = build_marker("days_until", raw_out)
            except ModuleError:
                time_part = "does not expire" if raw_out > 0 else "expired"
        else:
            time_part = str(raw_out)
        if time_part == "does not expire":
            text = f"{spender_disp}'s Permit2 allowance for {tok} does not expire."
        elif time_part == "expired":
            text = f"{spender_disp}'s Permit2 allowance for {tok} has expired."
        else:
            text = f"{spender_disp}'s Permit2 allowance for {tok} expires {time_part}."
        return {
            "kind": "answer",
            "step": sid,
            "text": text,
            "source": None,
            "untrusted": False,
        }

    if tool == "check_registry":
        name = _resolve_arg_text(args[0], entry_by_ph, report) if args else ""
        hit = book_by_addr.get(str(raw_out).strip().lower())
        if hit is not None:
            name = hit[0]  # the address book's own spelling ("Alice"), not the typed "alice"
        return {
            "kind": "answer",
            "step": sid,
            "text": f"{name} is in your address book ({raw_out}).",
            "source": None,
            "untrusted": False,
        }

    if tool == "ens_resolve":
        ens_name = str(meta.get("ens") or (_resolve_arg_text(args[0], entry_by_ph, report) if args else "")).strip()
        return {
            "kind": "answer",
            "step": sid,
            "text": f"{ens_name} points to {raw_out} (looked up online, not verified by you).",
            "source": "web",
            "untrusted": True,
        }

    if tool == "get_exchange_Rate":
        base_raw = str(meta.get("base") or (_resolve_arg_text(args[0], entry_by_ph, report) if len(args) >= 1 else ""))
        quote_raw = str(meta.get("quote") or (_resolve_arg_text(args[1], entry_by_ph, report) if len(args) >= 2 else ""))
        base_tok = dn.format_token(base_raw) if base_raw else ""
        quote_tok = dn.format_token(quote_raw) if quote_raw else ""
        ex_label = str(meta.get("exchange_label") or "").strip()
        ex_part = f" on {ex_label}" if ex_label else ""
        if base_tok and quote_tok:
            amt_in_str = str(meta.get("amount_in") or "").strip()
            if meta.get("has_amount") and amt_in_str:
                text = f"{amt_in_str} {base_tok} buys about {_format_val(raw_out)} {quote_tok}{ex_part}."
            else:
                text = f"1 {base_tok} buys about {_format_val(raw_out)} {quote_tok}{ex_part}."
        else:
            text = f"That works out to {_format_val(raw_out)}{ex_part}."
        return {
            "kind": "answer",
            "step": sid,
            "text": text,
            "source": None,
            "untrusted": False,
        }

    if node.type == "math":
        return {
            "kind": "answer",
            "step": sid,
            "text": f"That works out to {_format_val(raw_out)}.",
            "source": None,
            "untrusted": False,
        }

    if tool == "websearch":
        qtype = _resolve_arg_text(args[1], entry_by_ph, report).strip().lower() if len(args) >= 2 else ""
        if qtype == "yes_no" or str(raw_out).strip().lower() in ("yes", "no"):
            desc = (
                _resolve_arg_text(args[2], entry_by_ph, report)
                if len(args) >= 3
                else (_resolve_arg_text(args[0], entry_by_ph, report) if args else "")
            )
            text = _format_yes_no_answer(raw_out, desc, "the web")
        else:
            text = f"Here's what I found on the web: {raw_out}"
        return {
            "kind": "answer",
            "step": sid,
            "text": text,
            "source": "web",
            "untrusted": True,
        }

    if tool in ("doc_search", "product_info"):
        if tool == "product_info":
            doc_num = "0"
        else:
            src_raw = args[0].raw if args else ""
            if src_raw.startswith("<doc_") and src_raw.endswith(">"):
                doc_num = src_raw.removeprefix("<doc_").removesuffix(">")
            else:
                doc_num = "1"
        if doc_num == "0":
            # The app's own live information document (app/app_info.py), not a user attachment.
            raw_text = str(raw_out)
            has_marker = bool(_HELP_LINK_MARKER_RE.search(raw_text))
            clean_text = _HELP_LINK_MARKER_RE.sub(" ", raw_text).strip() if has_marker else raw_text
            meta = report.output_meta.get(sid) or {}
            msg: dict[str, Any] = {
                "kind": "answer",
                "step": sid,
                "text": clean_text,
                "source": "app info",
                "untrusted": False,
            }
            if meta.get("open_settings") == "help" or has_marker:
                msg["action"] = {
                    "type": "open_settings",
                    "category": "help",
                    "label": "Open Help",
                }
                # Open Help at the exact section or answer the info document linked (only a real topic id).
                target = meta.get("open_help_target")
                if not isinstance(target, str) or target not in HELP_TOPIC_IDS:
                    target = next(
                        (m.group(1) for m in _HELP_LINK_MARKER_RE.finditer(raw_text) if m.group(1) in HELP_TOPIC_IDS),
                        None,
                    )
                if target is not None:
                    msg["action"]["target"] = target
                    msg["action"]["label"] = "Show in Help"
            return msg
        qtype = _resolve_arg_text(args[1], entry_by_ph, report).strip().lower() if len(args) >= 2 else ""
        if qtype == "yes_no" or str(raw_out).strip().lower() in ("yes", "no"):
            desc = _resolve_arg_text(args[2], entry_by_ph, report) if len(args) >= 3 else ""
            doc_label = "your document" if doc_num == "1" else f"Document {doc_num}"
            text = _format_yes_no_answer(raw_out, desc, doc_label)
        else:
            text = str(raw_out).strip()
        return {
            "kind": "answer",
            "step": sid,
            "text": text,
            "source": "document",
            "untrusted": True,
        }

    return None


def build_messages(
    nodes: Sequence[Node],
    report: RunReport,
    entries: Sequence[Any],
    address_book: dict[str, str],
    *,
    secret_values: tuple[str, ...] = (),
    display_names: Optional[DisplayNames] = None,
    wallet_address: Optional[str] = None,
    chain_id: Optional[int] = None,
    exchange_options: Sequence[Any] = (),
    spenders: Optional[Mapping[str, str]] = None,
    tokens: Optional[TokenList] = None,
) -> list[dict[str, Any]]:
    """Build deterministic chat messages for signing steps and unused leaf outputs."""
    node_by_id = {n.id: n for n in nodes}
    entry_by_ph = _entry_map(entries)
    entry_ens_by_ph = _entry_ens_map(entries)
    book_by_addr = _book_by_addr(address_book)
    run_ens = _collect_run_ens_by_addr(entries, report)

    if display_names is not None:
        dn = display_names.with_ens(run_ens)
    else:
        dn = DisplayNames.build(
            address_book=address_book,
            wallet_address=wallet_address,
            chain_id=chain_id,
            exchange_options=exchange_options,
            spenders=spenders,
            tokens=tokens,
            ens_by_address=run_ens,
        )

    used_nodes: set[str] = set()
    for n in nodes:
        used_nodes.update(n.parents)
        for m in _OUTPUT_REF_RE.finditer(n.call):
            used_nodes.add(f"n{m.group(1)}")

    ordered_ids: list[str] = []
    seen: set[str] = set()
    source_ids = list(report.order) if report.order else list(report.status.keys())
    for sid in source_ids:
        if "." in sid or sid in seen:
            continue
        seen.add(sid)
        ordered_ids.append(sid)

    messages: list[dict[str, Any]] = []
    for sid in ordered_ids:
        node = node_by_id.get(sid)
        if node is None or node.type == "cond":
            continue
        status = report.status.get(sid, "")
        if status == "stray":
            continue

        if node.type == "math":
            if status == "ok" and (sid not in used_nodes or node.show is True):
                msg = _build_answer_message(
                    sid, node, "math", [], report, entry_ens_by_ph, entry_by_ph, book_by_addr, dn
                )
                if msg is not None:
                    msg["text"] = _truncate(_scrub(msg["text"], secret_values))
                    messages.append(msg)
            continue

        if node.type != "tool":
            continue
        try:
            pc = parse_call(node.call)
        except ModuleError:
            continue
        if pc.tool == "ask_user":
            continue

        if pc.tool in SIGNING_TOOLS:
            text = _build_signing_message(
                sid, pc.tool, pc.args, status, report, entry_ens_by_ph, entry_by_ph, dn,
            )
            messages.append({
                "kind": "action",
                "step": sid,
                "text": _truncate(_scrub(text, secret_values)),
                "source": None,
                "untrusted": False,
            })
        elif status == "ok" and (sid not in used_nodes or node.show is True):
            msg = _build_answer_message(
                sid, node, pc.tool, pc.args, report, entry_ens_by_ph, entry_by_ph, book_by_addr, dn
            )
            if msg is not None:
                msg["text"] = _truncate(_scrub(msg["text"], secret_values))
                messages.append(msg)

    return messages
