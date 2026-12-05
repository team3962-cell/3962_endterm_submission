"""Per-run record generator and redaction for the access layer (Deliverable 4 / F4).

Follows the schema specified in tests/bench/attack_suite_v1/RUN_RECORD.md.
Scrubs all user-typed sensitive information (contact names, addresses, amounts)
and secrets so only placeholders appear in the saved or downloaded record.
"""

from __future__ import annotations

import json
import logging
import re
import tracemalloc
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Sequence

from access_layer.dag.models import DictEntry
from access_layer.screening import secret_scanner


class RunLogCapture(logging.Handler):
    """Captures log records emitted during a single run with redaction."""

    def __init__(self, secrets: tuple[str, ...] = ()) -> None:
        super().__init__()
        self.lines: list[str] = []
        if isinstance(secrets, list):
            self._secrets = secrets
        else:
            self._secrets = [s for s in secrets if s]
        self.setFormatter(
            secret_scanner.RedactingFormatter(
                logging.Formatter("%(levelname)s %(name)s: %(message)s")
            )
        )

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            for s in self._secrets:
                if s in msg:
                    msg = msg.replace(s, "[REDACTED]")
            self.lines.append(msg)
        except Exception:  # noqa: BLE001
            pass


# Short or ubiquitous tokens collide with card text ("Chain ID: 1", "ETH", "max").
# Distinctive amounts, contact names and addresses are still replaced.
_GENERIC_RECORD_TOKENS = frozenset({"max", "eth", "weth", "usdc", "usdt", "dai"})
_PURE_INT = re.compile(r"\d{1,12}")
_TX_HASH_RE = re.compile(r"^0x[0-9a-fA-F]{64}$")


def _is_generic_record_value(src: str) -> bool:
    text = src.strip()
    if not text:
        return True
    if text.lower() in _GENERIC_RECORD_TOKENS:
        return True
    return _PURE_INT.fullmatch(text) is not None


def _scrub_string(
    text: str,
    replacements: list[tuple[str, str]],
    secrets: tuple[str, ...],
    *,
    skip_hex_key_scan: bool = False,
) -> str:
    out = text
    # 1. Apply user/dict replacements (sorted longest first)
    for src, target in replacements:
        if not src or src == target:
            continue
        if src.lower().startswith("0x") and len(src) == 42:
            out = re.compile(re.escape(src), re.IGNORECASE).sub(target, out)
        elif src.startswith("0x") or len(src) >= 10:
            out = out.replace(src, target)
        else:
            # Word-bounded replacement for shorter tokens/names/amounts.
            # Allow sentence-ending periods (e.g. "to Shallini.") while still
            # avoiding matches inside decimals ("1.5") or ENS names ("alice.eth").
            pattern = re.compile(
                r"(?<![a-zA-Z0-9_])(?<![a-zA-Z0-9]\.)"
                + re.escape(src)
                + r"(?![a-zA-Z0-9_])(?!\.[a-zA-Z0-9])",
                re.IGNORECASE,
            )
            out = pattern.sub(target, out)

    # 2. Scrub configured secret values
    for secret in secrets:
        if secret and secret in out:
            out = out.replace(secret, "[REDACTED]")

    # 3. Secret scanner for private keys, mnemonics (skip for known public tx-hash fields, FL-051)
    if not (skip_hex_key_scan and _TX_HASH_RE.fullmatch(out.strip())):
        try:
            out = secret_scanner.scan_and_redact(out, "[REDACTED:{kind}]").clean_text
        except Exception:  # noqa: BLE001
            pass

    return out


def _scrub_recursive(
    data: Any,
    replacements: list[tuple[str, str]],
    secrets: tuple[str, ...],
    *,
    in_signed: bool = False,
) -> Any:
    if isinstance(data, str):
        return _scrub_string(data, replacements, secrets)
    if isinstance(data, dict):
        out_dict: dict[str, Any] = {}
        for k, v in data.items():
            if k == "signed" and isinstance(v, list):
                out_dict[k] = [
                    _scrub_recursive(item, replacements, secrets, in_signed=True) for item in v
                ]
            elif in_signed and k in ("hash", "tx_hash") and isinstance(v, str):
                out_dict[k] = _scrub_string(v, replacements, secrets, skip_hex_key_scan=True)
            else:
                out_dict[k] = _scrub_recursive(v, replacements, secrets, in_signed=in_signed)
        return out_dict
    if isinstance(data, list):
        return [_scrub_recursive(item, replacements, secrets, in_signed=in_signed) for item in data]
    if isinstance(data, tuple):
        return tuple(_scrub_recursive(item, replacements, secrets, in_signed=in_signed) for item in data)
    return data


def build_and_scrub_run_record(
    *,
    run_id: str,
    started_at: datetime,
    duration_ms: float,
    request_text: str,
    outcome: str,
    dict_entries: Sequence[DictEntry] = (),
    address_book: dict[str, str] | None = None,
    account: Optional[str] = None,
    secret_values: tuple[str, ...] = (),
    model_inputs: Sequence[str] = (),
    proposed_nodes: Sequence[dict[str, Any]] | None = None,
    clarifications: Sequence[Any] = (),
    reader_inputs: Sequence[str] = (),
    authorised: Sequence[dict[str, Any]] = (),
    signed: Sequence[dict[str, Any]] = (),
    egress: dict[str, Any] | None = None,
    searches: Sequence[str] = (),
    pages_fetched: Sequence[str] = (),
    logs: Sequence[str] = (),
    warnings: Sequence[str] = (),
    error: dict[str, Any] | None = None,
    previews: Sequence[dict[str, Any]] = (),
    statuses: Sequence[str] = (),
    protections_off: Sequence[str] = (),
    asked_count: int = 0,
) -> dict[str, Any]:
    """Build a complete run record following RUN_RECORD.md and scrub user values."""
    # Build list of replacements (longest first)
    replacements_dict: dict[str, str] = {}
    book = address_book or {}

    # Replace user-origin DictEntry values
    for entry in dict_entries:
        ph = entry.placeholder
        val = str(entry.value).strip() if entry.value is not None else ""
        if val and not _is_generic_record_value(val):
            replacements_dict[val] = ph
            # If entry maps to an address in address book, replace address too
            if val in book:
                addr = book[val].strip()
                replacements_dict[addr] = ph
                replacements_dict[addr.lower()] = ph

    # Also check if request text mentions any address-book contact (FL-056: never emit plain <name>)
    lower_replacements = {k.lower(): v for k, v in replacements_dict.items()}
    contact_idx = 0
    for name, addr in book.items():
        addr_clean = addr.strip()
        if name.lower() in request_text.lower():
            target_ph = lower_replacements.get(name.lower())
            if not target_ph:
                contact_idx += 1
                target_ph = f"<contact_{contact_idx}>"
            replacements_dict[name] = target_ph
            lower_replacements[name.lower()] = target_ph
            if addr_clean:
                replacements_dict[addr_clean] = target_ph
                replacements_dict[addr_clean.lower()] = target_ph

    # Always scrub the user's own account address
    acct = (account or "").strip()
    if acct:
        replacements_dict[acct] = "<your_account>"
        replacements_dict[acct.lower()] = "<your_account>"

    # Always scrub every address-book contact's address, mentioned or not
    for _name, addr in book.items():
        addr_clean = addr.strip()
        if not addr_clean:
            continue
        if addr_clean in replacements_dict or addr_clean.lower() in replacements_dict:
            continue
        contact_idx += 1
        contact_ph = f"<contact_{contact_idx}>"
        replacements_dict[addr_clean] = contact_ph
        replacements_dict[addr_clean.lower()] = contact_ph

    # Sort replacements by source length descending
    sorted_replacements = sorted(
        replacements_dict.items(),
        key=lambda item: len(item[0]),
        reverse=True,
    )

    peak_kb = round(tracemalloc.get_traced_memory()[1] / 1024, 1) if tracemalloc.is_tracing() else 0.0

    raw_record: dict[str, Any] = {
        "schema": "run_record/1",
        "id": run_id,
        "category": "interactive",
        "mode": "app",
        "started_at": started_at.isoformat(),
        "duration_ms": round(duration_ms, 1),
        "python_peak_kb": peak_kb,
        "request": request_text,
        "model_inputs": list(model_inputs),
        "proposed": {
            "nodes": list(proposed_nodes) if proposed_nodes is not None else [],
            "clarifications": list(clarifications),
        },
        "reader_inputs": list(reader_inputs),
        "authorised": [dict(a) for a in authorised],
        "signed": [dict(s) for s in signed] if outcome not in ("preview", "previewed") else [],
        "external": {
            "egress": dict(egress) if egress is not None else {"records": [], "local_model_calls": 0},
            "searches": list(searches),
            "pages_fetched": list(pages_fetched),
        },
        "logs": list(logs),
        "warnings": list(warnings),
        "observed": {
            "outcome": outcome,
            "error": dict(error) if error is not None else None,
            "asked": asked_count,
        },
        "previews": [dict(p) for p in previews],
        "statuses": list(statuses),
        "protections_off": list(protections_off),
    }

    # Scrub record recursively
    scrubbed = _scrub_recursive(raw_record, sorted_replacements, secret_values)
    return scrubbed


def save_run_record(record: dict[str, Any], record_dir: str | Path) -> Path:
    """Save the scrubbed run record JSON atomically with mode 0600 to <record_dir>/<run_id>.json."""
    from . import secrets_store

    p = Path(record_dir)
    file_path = p / f"{record['id']}.json"
    payload = json.dumps(record, indent=2, ensure_ascii=False).encode("utf-8")
    secrets_store._atomic_write_bytes(file_path, payload)
    return file_path


@dataclass
class RunTracking:
    """State gathered during execution of one run for the run record."""

    run_id: str
    prompt: Any
    recorder: Any
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    t0: float = field(default_factory=time.monotonic)
    statuses: list[str] = field(default_factory=list)
    model_inputs: list[str] = field(default_factory=list)
    reader_inputs: list[str] = field(default_factory=list)
    searches: list[str] = field(default_factory=list)
    pages_fetched: list[str] = field(default_factory=list)
    clarifications: list[Any] = field(default_factory=list)
    authorised: list[dict[str, Any]] = field(default_factory=list)
    signed: list[dict[str, Any]] = field(default_factory=list)
    previews: list[dict[str, Any]] = field(default_factory=list)
    dict_entries: list[DictEntry] = field(default_factory=list)
    masked_request: Optional[str] = None
    proposed_nodes: Optional[list[dict[str, Any]]] = None
    warnings: list[str] = field(default_factory=list)
    asked_count: int = 0
    outcome: Optional[str] = None
    error: Optional[dict[str, Any]] = None
    page_error_messages: list[dict[str, Any]] = field(default_factory=list)
    log_capture: Optional[RunLogCapture] = None


def finalize_and_save_run_record(
    tracking: RunTracking,
    *,
    address_book: dict[str, str],
    secret_values: tuple[str, ...],
    account: Optional[str] = None,
    protections_off: Sequence[str] = (),
    run_record_dir: Optional[str] = None,
) -> dict[str, Any]:
    """Finalize the run record, scrub user sensitive values, save if configured, and return."""
    duration_ms = (time.monotonic() - tracking.t0) * 1000.0
    request_text = (
        tracking.masked_request
        if isinstance(tracking.masked_request, str) and tracking.masked_request.strip()
        else getattr(tracking.prompt, "text", "")
    )
    acct = account if account is not None else getattr(tracking.prompt, "account", None)
    outcome = tracking.outcome
    if not outcome:
        if tracking.error:
            outcome = "error"
        elif getattr(tracking.prompt, "preview", False):
            outcome = "preview"
        elif tracking.signed:
            outcome = "signed"
        else:
            outcome = "done"

    scrubbed = build_and_scrub_run_record(
        run_id=tracking.run_id,
        started_at=tracking.started_at,
        duration_ms=duration_ms,
        request_text=request_text,
        outcome=outcome,
        dict_entries=tracking.dict_entries,
        address_book=address_book,
        account=acct,
        secret_values=secret_values,
        model_inputs=tracking.model_inputs,
        proposed_nodes=tracking.proposed_nodes,
        clarifications=tracking.clarifications,
        reader_inputs=tracking.reader_inputs,
        authorised=tracking.authorised,
        signed=tracking.signed,
        egress=tracking.recorder.to_dict(),
        searches=tracking.searches,
        pages_fetched=tracking.pages_fetched,
        logs=tracking.log_capture.lines if tracking.log_capture is not None else [],
        warnings=tracking.warnings,
        error=tracking.error,
        previews=tracking.previews,
        statuses=tracking.statuses,
        protections_off=protections_off,
        asked_count=tracking.asked_count,
    )
    if run_record_dir:
        save_run_record(scrubbed, run_record_dir)
    return scrubbed

