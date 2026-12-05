"""4 Dec (user-approved): swap_and_send accepts 'me', tool names match in any case, get_bal may be an amount."""
from __future__ import annotations

from pathlib import Path

from access_layer.dag.parser import parse_call
from access_layer.tools import TOOLS

REPO = Path(__file__).resolve().parents[2] / "source"


def test_tool_names_match_in_any_case():
    assert parse_call("get_exchange_rate(<currency_1>, <currency_2>)").tool == "get_exchange_Rate"
    assert parse_call("SEND('me', <amount_1>, <currency_1>)").tool == "send"


def test_swap_and_send_to_address_accepts_me():
    spec = TOOLS.get("swap_and_send").spec
    to_address = next(a for a in spec.args if a.name == "to_address")
    assert "string" in to_address.accepted
    src = (REPO / "src" / "access_layer" / "dag" / "static_checks.py").read_text(encoding="utf-8")
    assert 'if aspec.name in ("owner", "to", "to_address"):' in src


def test_prompt_rules_follow_the_code():
    p = (REPO / "prompts" / "one_model.txt").read_text(encoding="utf-8")
    assert "Never pass get_bal straight into a signing tool" not in p
    assert "to_address (swap_and_send)" in p
    assert "use 'uniswap_universal_router'" in p
    assert "registry returned to you" not in p
    assert "[lookup]" not in p
