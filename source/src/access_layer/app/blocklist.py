"""Blocklist: wallet addresses the user never wants to pay through a request (Settings -> Blocklist).

Before a request runs, its typed text is checked with plain string matching (no model, no names): if it
contains a blocked 0x address in any letter case, the request is refused before tagging, planning or any
network call.
"""
from __future__ import annotations

import re
from typing import Any, Optional

from ..core.errors import ModuleError

MOD = "app.blocklist"
_ADDR_RE = re.compile(r"0x[0-9a-fA-F]{40}")
# A 0x address in the request: 40 hex characters not part of a longer hex string.
_TEXT_ADDR_RE = re.compile(r"(?<![0-9a-zA-Z])0x[0-9a-fA-F]{40}(?![0-9a-fA-F])")


def parse_blocklist(raw: Any) -> list[str]:
    """Check a blocklist (a list of 0x addresses) from the settings file or the Settings page."""
    if not isinstance(raw, list):
        raise ModuleError(MOD, "bad_blocklist", "blocklist must be a list of wallet addresses")
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str) or not _ADDR_RE.fullmatch(item.strip()):
            raise ModuleError(MOD, "bad_blocklist", f"blocklist entry {item!r} must be a 0x address with 40 hex characters")
        addr = item.strip()
        if addr.lower() in seen:
            raise ModuleError(MOD, "bad_blocklist", f"{addr} is in the blocklist twice")
        seen.add(addr.lower())
        out.append(addr)
    return out


def blocklist_hit(text: str, blocklist: list[str]) -> Optional[str]:
    """The first blocked address the request contains (any letter case), or None."""
    if not text or not blocklist:
        return None
    blocked = {a.lower(): a for a in blocklist}
    for m in _TEXT_ADDR_RE.finditer(text):
        hit = blocked.get(m.group(0).lower())
        if hit is not None:
            return hit
    return None
