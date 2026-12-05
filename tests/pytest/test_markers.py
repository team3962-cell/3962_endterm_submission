"""Unit tests for FIX5A: the shared time-marker format in core/markers.py."""
from __future__ import annotations

import pytest

from access_layer.core import MARKER_KINDS, MARKER_RE, ModuleError, build_marker, parse_marker


def test_marker_regex_and_kinds():
    assert MARKER_KINDS == ("days_until", "date_from_now", "ago")
    assert MARKER_RE.pattern == r"^<:(days_until|date_from_now|ago):(-?[0-9]{1,15})>$"
    for good in (
        "<:days_until:259200>",
        "<:days_until:-45>",
        "<:date_from_now:0>",
        "<:ago:0>",
        "<:ago:10800>",
        "<:ago:-60>",
        "<:days_until:281474976710655>",
        "<:date_from_now:-999999999999999>",
    ):
        assert MARKER_RE.fullmatch(good)
    for bad in (
        "<:days_until:1000000000000000>",
        "<:days_until:-1000000000000000>",
        "<:days_until:+5>",
        "<:ago:+5>",
        "<:ago:5.0>",
        "<:ago:>",
        "<:days_until:5.0>",
        "<:days_until:>",
        "<:other:5>",
        " <:days_until:5>",
        "<:days_until:5> ",
        "x<:days_until:5>",
        "<:days_until:5>\n",
    ):
        assert MARKER_RE.fullmatch(bad) is None


def test_build_marker_and_parse_marker_round_trip():
    assert build_marker("days_until", 259_200) == "<:days_until:259200>"
    assert build_marker("days_until", -45) == "<:days_until:-45>"
    assert build_marker("date_from_now", 0) == "<:date_from_now:0>"
    assert build_marker("ago", 0) == "<:ago:0>"
    assert build_marker("ago", 10_800) == "<:ago:10800>"
    assert build_marker("ago", -30) == "<:ago:-30>"
    assert build_marker("days_until", 281_474_976_710_655) == "<:days_until:281474976710655>"
    assert build_marker("date_from_now", -999_999_999_999_999) == "<:date_from_now:-999999999999999>"
    assert parse_marker("<:days_until:-45>") == ("days_until", -45)
    assert parse_marker("<:date_from_now:7>") == ("date_from_now", 7)
    assert parse_marker("<:ago:10800>") == ("ago", 10800)
    assert parse_marker("<:ago:-30>") == ("ago", -30)
    assert parse_marker("<:days_until:281474976710655>") == ("days_until", 281_474_976_710_655)
    assert parse_marker("<:date_from_now:-999999999999999>") == ("date_from_now", -999_999_999_999_999)
    assert parse_marker("<:days_until:1000000000000000>") is None
    assert parse_marker("<:days_until:-1000000000000000>") is None
    assert parse_marker("<:days_until:-45> tail") is None
    assert parse_marker(5) is None and parse_marker(None) is None


@pytest.mark.parametrize(
    "kind,left,code",
    [
        ("other", 5, "bad_marker_kind"),
        ("days_until", True, "bad_marker_value"),
        ("days_until", 1.5, "bad_marker_value"),
        ("days_until", "5", "bad_marker_value"),
        ("days_until", 10**15, "bad_marker_value"),
        ("days_until", -(10**15), "bad_marker_value"),
    ],
)
def test_build_marker_rejects_bad_input(kind, left, code):
    with pytest.raises(ModuleError) as exc:
        build_marker(kind, left)
    assert exc.value.module == "core.markers" and exc.value.code == code
