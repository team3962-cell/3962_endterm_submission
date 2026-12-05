"""Time markers: the one place that defines, builds and recognises `<:kind:LEFT>` strings.

Purpose:
    A tool that wants the page to show a readable time returns a marker string instead of text. The page
    turns the marker into words or a date. Python builds and recognises markers only here, so every
    tool and every filter uses the same format.

Inputs / Outputs:
    - MARKER_KINDS: ("days_until", "date_from_now", "ago")
    - MARKER_RE: `^<:(days_until|date_from_now|ago):(-?[0-9]{1,15})>$`
    - build_marker(kind: str, left: int) -> str
    - parse_marker(text: object) -> tuple[str, int] | None
    LEFT is a signed whole number of seconds (expiration minus now for days_until/date_from_now,
    or now minus event time for ago), in plain decimal digits.

Failure codes:
    - ModuleError("core.markers", "bad_marker_kind" | "bad_marker_value", ...): unknown kind, or LEFT is
      not an int (bool included) or has more than 15 digits.
"""
from __future__ import annotations
import re
from typing import Optional

from .errors import ModuleError

MODULE = "core.markers"
MARKER_KINDS = ("days_until", "date_from_now", "ago")
MARKER_RE = re.compile(r"^<:(days_until|date_from_now|ago):(-?[0-9]{1,15})>$")


def build_marker(kind: str, left: int) -> str:
    """Return the marker string for `kind` and the signed number of seconds `left`."""
    if kind not in MARKER_KINDS:
        raise ModuleError(MODULE, "bad_marker_kind", f"marker kind must be one of {list(MARKER_KINDS)}", {"kind": kind})
    if isinstance(left, bool) or not isinstance(left, int):
        raise ModuleError(MODULE, "bad_marker_value", "marker value must be an integer", {"kind": kind})
    text = f"<:{kind}:{left}>"
    if not MARKER_RE.fullmatch(text):
        raise ModuleError(MODULE, "bad_marker_value", "marker value has more than 15 digits", {"kind": kind})
    return text


def parse_marker(text: object) -> Optional[tuple[str, int]]:
    """Return (kind, left) when `text` is exactly one marker, else None."""
    if not isinstance(text, str):
        return None
    m = MARKER_RE.fullmatch(text)
    return (m.group(1), int(m.group(2))) if m else None
