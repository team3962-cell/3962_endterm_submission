"""Only ETH and USDC are listed by default; other built-ins (WETH, USDT, DAI) are added back by address."""
from __future__ import annotations

from decimal import Decimal
import json
from pathlib import Path
from typing import Any

import pytest

from access_layer.app.session import load_settings
from access_layer.core import ModuleError
from access_layer.core.tokens import listed_builtins, set_custom_tokens, set_listed_builtins
from access_layer.policy import CapLedger

from test_custom_tokens import (  # noqa: E402  (shared fakes for the settings session)
    RECIPIENT,
    SEPOLIA_USDC,
    _enc_abi_string,
    _enc_uint,
    _make_erc20_rpc,
    _make_session,
)

SEPOLIA_USDT = "0xaA8E23Fb1079EA71e0a56F48a2aA51851D8433D0"
SEPOLIA_DAI = "0xFF34B3d4Aee8ddCd6F9AFFFB6Fe49bD371b8a357"
FAKE_USDT = "0x2222222222222222222222222222222222222222"


@pytest.fixture(autouse=True)
def _reset_token_registries() -> Any:
    set_custom_tokens([])
    set_listed_builtins({})
    yield
    set_custom_tokens([])
    set_listed_builtins({})


def _rpc() -> Any:
    return _make_erc20_rpc(
        {
            SEPOLIA_USDT: {"symbol": _enc_abi_string("USDT"), "name": _enc_abi_string("Tether USD"), "decimals": _enc_uint(6)},
            FAKE_USDT: {"symbol": _enc_abi_string("USDT"), "name": _enc_abi_string("Fake Tether"), "decimals": _enc_uint(6)},
        }
    )


def _symbols(bridge: Any, chain: str) -> list[str]:
    return [t["symbol"] for t in bridge.runtime["tokens"][chain]]


def test_only_eth_and_usdc_listed_by_default(tmp_path: Path) -> None:
    _session, _sp, bridge = _make_session(tmp_path, _rpc())
    for chain in ("1", "31337", "11155111"):
        assert _symbols(bridge, chain) == ["ETH", "USDC"]
        assert all(t["builtin"] is True for t in bridge.runtime["tokens"][chain])


def test_add_hidden_builtin_by_address_lists_it_with_builtin_rules(tmp_path: Path) -> None:
    session, sp, bridge = _make_session(tmp_path, _rpc())

    looked = session.lookup_token_for_page({"chain_id": 11155111, "address": SEPOLIA_USDT})
    assert looked["symbol"] == "USDT"

    note = session.apply_page_setup(
        {"add_token": {"chain_id": 11155111, "address": SEPOLIA_USDT, "symbol": "USDT", "decimals": 6}}
    )
    assert "USDT" in note
    assert _symbols(bridge, "11155111") == ["ETH", "USDC", "USDT"]
    usdt = next(t for t in bridge.runtime["tokens"]["11155111"] if t["symbol"] == "USDT")
    assert usdt["builtin"] is False  # the page offers Remove for it
    assert _symbols(bridge, "1") == ["ETH", "USDC"]  # other networks unchanged
    # Not stored as a custom token: the built-in entry (with approve_zero_first) is used.
    saved = json.loads(sp.read_text(encoding="utf-8"))
    assert saved["listed_tokens"] == {"11155111": ["USDT"]}
    assert saved.get("custom_tokens") == {}

    # Adding it again is refused.
    with pytest.raises(ModuleError) as dup:
        session.apply_page_setup(
            {"add_token": {"chain_id": 11155111, "address": SEPOLIA_USDT, "symbol": "USDT", "decimals": 6}}
        )
    assert dup.value.code == "token_exists"

    # Reload restores the listing.
    set_listed_builtins({})
    load_settings(sp)
    assert listed_builtins() == {11155111: frozenset({"USDT"})}


def test_other_address_with_known_symbol_is_refused_with_hint(tmp_path: Path) -> None:
    session, _sp, _bridge = _make_session(tmp_path, _rpc())
    with pytest.raises(ModuleError) as exc:
        session.lookup_token_for_page({"chain_id": 11155111, "address": FAKE_USDT})
    assert exc.value.code == "symbol_taken"
    assert SEPOLIA_USDT in exc.value.message


def test_remove_hides_builtin_again_and_drops_its_cap(tmp_path: Path) -> None:
    session, sp, bridge = _make_session(tmp_path, _rpc())
    session.apply_page_setup(
        {"add_token": {"chain_id": 11155111, "address": SEPOLIA_USDT, "symbol": "USDT", "decimals": 6}}
    )
    session.apply_page_setup(
        {
            "policy_caps": {
                "ETH": {"per_request": "1", "per_recipient": "1"},
                "USDT": {"per_request": "50", "per_recipient": "50"},
            },
            "auto_approve_limit": {"USDT": "5"},
        }
    )
    CapLedger(session.policy).check("USDT", Decimal("1"), RECIPIENT)

    note = session.apply_page_setup({"remove_token": {"chain_id": 11155111, "address": SEPOLIA_USDT}})
    assert "USDT" in note
    assert _symbols(bridge, "11155111") == ["ETH", "USDC"]
    assert "USDT" not in session.policy.caps
    assert "USDT" not in session.policy.auto_approve_limit
    with pytest.raises(ModuleError) as exc:
        CapLedger(session.policy).check("USDT", Decimal("1"), RECIPIENT)
    assert exc.value.code == "no_cap_set"
    saved = json.loads(sp.read_text(encoding="utf-8"))
    assert saved.get("listed_tokens") == {}


def test_eth_and_usdc_cannot_be_removed_and_hidden_ones_are_not_added(tmp_path: Path) -> None:
    session, _sp, _bridge = _make_session(tmp_path, _rpc())
    with pytest.raises(ModuleError) as fixed:
        session.apply_page_setup({"remove_token": {"chain_id": 11155111, "address": SEPOLIA_USDC}})
    assert fixed.value.code == "builtin_token"
    with pytest.raises(ModuleError) as hidden:
        session.apply_page_setup({"remove_token": {"chain_id": 11155111, "address": SEPOLIA_DAI}})
    assert hidden.value.code == "unknown_token"


@pytest.mark.parametrize(
    "bad",
    [[], {"abc": ["USDT"]}, {"11155111": "USDT"}, {"11155111": ["NOPE"]}, {"0": ["USDT"]}],
)
def test_bad_listed_tokens_setting_raises(tmp_path: Path, bad: Any) -> None:
    _session, sp, _bridge = _make_session(tmp_path, _rpc())
    data = json.loads(sp.read_text(encoding="utf-8"))
    data["listed_tokens"] = bad
    sp.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ModuleError) as exc:
        load_settings(sp)
    assert exc.value.code == "bad_settings"
