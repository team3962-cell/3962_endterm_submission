"""Local record of every spending permission the user gave through this app.

Why: an ERC-20 approval, a permit or a Permit2 allowance keeps working after the request that made it
is over and forgotten. The chain cannot list "everything I allowed" (allowances are a mapping), and a
signed permit that was never submitted is not on the chain at all. So the app writes down each one the
moment the wallet confirms it, and the ``list_approvals`` tool reads it back by time
("approvals from the last week"). See docs/approvals_record.md.

What is stored per entry: when, which network and account, the kind (approve, permit, Permit2 approve,
Permit2 permit, Permit2 allowance, revoke), the token, the spender (and its name), the amount, the
expiry, and the transaction hash. Never a signature, a key or the prompt text.

The file sits next to the app's .env (``approvals_record.json``, gitignored, owner-only permissions) and
is written atomically.
"""
from __future__ import annotations

import datetime as _dt
import json
import logging
import os
from pathlib import Path
import tempfile
import threading
import time
from typing import Any, Callable, Iterable, Optional

from .errors import ModuleError
from .markers import build_marker

log = logging.getLogger("access_layer.app")

RECORD_FILENAME = "approvals_record.json"
MAX_ENTRIES = 5000

# SignRequest.display["action"] -> recorded kind.
ACTION_KINDS: dict[str, str] = {
    "approve": "approve",
    "approve_permit2": "permit2_approve",
    "permit": "permit",
    "sign_permit2_permit": "permit2_permit",
    "set_permit2_allowance": "permit2_allowance",
    "revoke_allowance": "revoke",
}

# list_approvals(kind=...) filters.
KIND_FILTERS: dict[str, frozenset[str]] = {
    "all": frozenset(ACTION_KINDS.values()),
    "approve": frozenset({"approve", "revoke"}),
    "permit": frozenset({"permit"}),
    "permit2": frozenset({"permit2_approve", "permit2_permit", "permit2_allowance"}),
}

KIND_LABELS: dict[str, str] = {
    "approve": "Approval",
    "permit": "Permit (signature)",
    "permit2_approve": "Approval for Permit2",
    "permit2_permit": "Permit2 permit (signature)",
    "permit2_allowance": "Permit2 allowance",
    "revoke": "Revoked",
}

PERIOD_SECONDS: dict[str, Optional[int]] = {
    "day": 86_400,
    "week": 7 * 86_400,
    "month": 30 * 86_400,
    "year": 365 * 86_400,
    "all": None,
}


def _now() -> float:
    return time.time()


class ApprovalRecord:
    """Append-only, thread-safe JSON file of the user's approvals and permits."""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    # ---------- read ----------
    def _load(self) -> list[dict[str, Any]]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            log.warning("The approvals record %s could not be read; starting a new one", self.path.name)
            return []
        entries = raw.get("entries") if isinstance(raw, dict) else None
        return [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []

    def entries(self) -> list[dict[str, Any]]:
        with self._lock:
            return self._load()

    # ---------- write ----------
    def _write(self, entries: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"version": 1, "entries": entries[-MAX_ENTRIES:]}, indent=2) + "\n"
        fd, tmp = tempfile.mkstemp(prefix=".approvals_record.", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def add(self, entry: dict[str, Any]) -> None:
        with self._lock:
            entries = self._load()
            entries.append(entry)
            self._write(entries)

    def record_signed(
        self,
        *,
        display: dict[str, Any],
        chain_id: int,
        owner: Optional[str],
        run_id: str,
        step_id: str,
        tx_hash: Optional[str],
        signed_message: bool,
        auto_approved: bool,
        now: Optional[float] = None,
    ) -> Optional[dict[str, Any]]:
        """Record one confirmed approval/permit from its signing request's display data.

        Returns the entry, or None when the action is not a spending permission (send, swap, ...)
        or is the zero-reset that runs before a USDT-style approve.
        """
        action = str(display.get("action") or "")
        kind = ACTION_KINDS.get(action)
        if kind is None or step_id.endswith(".reset"):
            return None
        ts = now if now is not None else _now()
        expires = display.get("expiration", display.get("deadline"))
        entry: dict[str, Any] = {
            "time": int(ts),
            "time_iso": _dt.datetime.fromtimestamp(ts, _dt.timezone.utc).isoformat().replace("+00:00", "Z"),
            "chain_id": int(chain_id),
            "owner": owner,
            "kind": kind,
            "token": display.get("token"),
            "token_address": display.get("token_address"),
            "spender": display.get("spender"),
            "spender_label": display.get("spender_label"),
            "amount": str(display.get("amount")) if display.get("amount") is not None else None,
            "expires_at": int(expires) if isinstance(expires, (int, float)) and not isinstance(expires, bool) else None,
            "tx_hash": tx_hash,
            "signed_message": bool(signed_message),
            "auto_approved": bool(auto_approved),
            "run_id": run_id,
            "step": step_id,
        }
        self.add(entry)
        return entry

    # ---------- query ----------
    def query(
        self,
        *,
        period: str = "all",
        count: int = 1,
        kind: str = "all",
        owner: Optional[str] = None,
        chain_id: Optional[int] = None,
        now: Optional[float] = None,
    ) -> list[dict[str, Any]]:
        """Entries in the last ``count`` x ``period`` (newest first), of the given kind, owner and network."""
        if period not in PERIOD_SECONDS:
            raise ValueError(f"period must be one of {sorted(PERIOD_SECONDS)}")
        if kind not in KIND_FILTERS:
            raise ValueError(f"kind must be one of {sorted(KIND_FILTERS)}")
        span = PERIOD_SECONDS[period]
        since = None if span is None else (now if now is not None else _now()) - span * max(1, int(count))
        kinds = KIND_FILTERS[kind]
        owner_low = owner.lower() if isinstance(owner, str) else None
        out = []
        for e in self.entries():
            if e.get("kind") not in kinds:
                continue
            if since is not None and not (isinstance(e.get("time"), (int, float)) and e["time"] >= since):
                continue
            if owner_low is not None and str(e.get("owner") or "").lower() != owner_low:
                continue
            if chain_id is not None and e.get("chain_id") != chain_id:
                continue
            out.append(e)
        out.sort(key=lambda e: e.get("time", 0), reverse=True)
        return out


def describe_entries(
    entries: Iterable[dict[str, Any]],
    *,
    now: Optional[float] = None,
    format_spender: Optional[Callable[[str], str]] = None,
) -> list[str]:
    """One plain line per entry, for the tool's output."""
    t_now = now if now is not None else _now()
    lines = []
    for e in entries:
        ts = int(e.get("time", 0))
        try:
            when = build_marker("ago", int(t_now - ts))
        except ModuleError:
            when = _dt.datetime.fromtimestamp(ts, _dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        spender = e.get("spender") or "?"
        if format_spender is not None and isinstance(spender, str) and spender != "?":
            who = format_spender(spender)
        else:
            label = e.get("spender_label")
            who = f"{label} ({spender})" if label and str(label).lower() != str(spender).lower() else str(spender)
        kind = KIND_LABELS.get(str(e.get("kind")), str(e.get("kind")))
        amount = e.get("amount")
        token = e.get("token") or ""
        what = f"{amount} {token}".strip() if e.get("kind") != "revoke" else f"{token} set to 0"
        line = f"{when}: {kind} to {who}, {what}"
        exp = e.get("expires_at")
        if isinstance(exp, int):
            left = exp - t_now
            line += ", expired" if left <= 0 else f", expires in {_human_span(left)}"
        if e.get("tx_hash"):
            line += f", tx {e['tx_hash']}"
        elif e.get("signed_message"):
            line += ", signed in the wallet (no transaction)"
        lines.append(line)
    return lines


def _human_span(seconds: float) -> str:
    s = int(seconds)
    if s >= 2 * 86_400:
        return f"{s // 86_400} days"
    if s >= 2 * 3_600:
        return f"{s // 3_600} hours"
    if s >= 120:
        return f"{s // 60} minutes"
    return f"{s} seconds"
