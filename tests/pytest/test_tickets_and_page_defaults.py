"""OA chat ticket summary for Settings, and composer choices remembered in the settings file."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

import pytest

from access_layer.app import oa_tickets
from access_layer.app.session import load_settings
from access_layer.core import ModuleError
from access_layer.core.tokens import set_custom_tokens, set_listed_builtins

from test_custom_tokens import _make_erc20_rpc, _make_session  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_tokens() -> Any:
    set_custom_tokens([])
    set_listed_builtins({})
    yield
    set_custom_tokens([])
    set_listed_builtins({})


def _iso(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).isoformat().replace("+00:00", "Z")


def test_ticket_summary_counts_active_and_last_20_minutes(tmp_path: Path) -> None:
    now = 1_800_000_000.0
    f = tmp_path / "t.json"
    f.write_text(
        json.dumps(
            {
                "data": {
                    "tickets": {
                        "active": [{"finalized_ticket": "a"}, {"finalized_ticket": "b"}, {"finalized_ticket": ""}],
                        "archived": [
                            {"finalized_ticket": "c", "status": "consumed", "consumed_at": _iso(now - 60)},
                            {"finalized_ticket": "d", "status": "consumed", "consumed_at": _iso(now - 1199)},
                            {"finalized_ticket": "e", "status": "consumed", "consumed_at": _iso(now - 1300)},
                            {"finalized_ticket": "f", "status": "used", "consumed_at": _iso(now - 10)},
                            {"finalized_ticket": "g", "status": "invalidated", "consumed_at": _iso(now - 10)},
                        ],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    summary = oa_tickets.ticket_summary(f, now=now)
    assert summary == {"active": 2, "spent_recent": 3, "spent_total": 4}
    assert oa_tickets.KEY_LEASE_SECONDS == 1200


def test_page_defaults_are_validated_saved_and_reloaded(tmp_path: Path) -> None:
    session, sp, bridge = _make_session(tmp_path, _make_erc20_rpc({}))
    note = session.apply_page_defaults({"rpc": "sepolia", "rpc_verify": False, "preview": True})
    assert note == "Saved."
    saved = json.loads(sp.read_text(encoding="utf-8"))
    assert saved["rpc_default"] == "sepolia"
    assert saved["page_defaults"] == {"preview": True, "rpc_verify": False}
    assert bridge.runtime["page_defaults"] == {"rpc_verify": False, "preview": True}

    reloaded = load_settings(sp)
    assert reloaded.rpc_default == "sepolia"
    assert reloaded.page_defaults == {"preview": True, "rpc_verify": False}

    with pytest.raises(ModuleError) as bad_id:
        session.apply_page_defaults({"rpc": "nope"})
    assert bad_id.value.code == "bad_defaults"
    with pytest.raises(ModuleError) as bad_switch:
        session.apply_page_defaults({"preview": "yes"})
    assert bad_switch.value.code == "bad_defaults"
    assert json.loads(sp.read_text(encoding="utf-8"))["rpc_default"] == "sepolia"


def test_bad_page_defaults_in_settings_file_is_refused(tmp_path: Path) -> None:
    _session, sp, _bridge = _make_session(tmp_path, _make_erc20_rpc({}))
    data = json.loads(sp.read_text(encoding="utf-8"))
    data["page_defaults"] = {"secret_switch": True}
    sp.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ModuleError) as exc:
        load_settings(sp)
    assert exc.value.code == "bad_settings"


def test_one_save_applies_and_persists_every_kind_of_setting(tmp_path: Path) -> None:
    """Settings' single Save sends one setup message with many changes; all apply and reach the files."""
    session, sp, bridge = _make_session(tmp_path, _make_erc20_rpc({}))
    note = session.apply_page_setup(
        {
            "cloud_threshold": 7,
            "cloud_planner_ask": False,
            "allow_remote_extractor": False,
            "ask_before_every_signing": True,
            "planner_mode": "local",
            "receipt_source": "public",
            "network_mode": "direct",
            "own_ip_fallback": "never",
            "address_book": {"Alice": "0x" + "1" * 40, "Bob": "0x" + "2" * 40},
            "policy_caps": {"ETH": {"per_request": "2", "per_recipient": "3"}},
            "auto_approve_limit": {"ETH": "0.1"},
            "permit_expiry_seconds": 600,
        }
    )
    assert isinstance(note, str)
    saved = json.loads(sp.read_text(encoding="utf-8"))
    assert saved["cloud_threshold"] == 7
    assert saved["cloud_planner_ask"] is False
    assert saved["ask_before_every_signing"] is True
    assert saved["receipt_source"] == "public"
    assert saved["network"]["mode"] == "direct" and saved["network"]["own_ip_fallback"] == "never"
    book = json.loads((tmp_path / "ab.json").read_text(encoding="utf-8"))
    assert set(book) == {"Alice", "Bob"}
    policy = json.loads((tmp_path / "policy.json").read_text(encoding="utf-8"))
    assert policy["caps"]["ETH"] == {"per_request": "2", "per_recipient": "3"}
    assert policy["auto_approve_limit"] == {"ETH": "0.1"}
    assert policy["permit_expiry_seconds"] == 600
    # The page gets the new values back.
    assert bridge.runtime["cloud_threshold"] == 7
    assert bridge.runtime["receipt_source"] == "public"

    # Remembered reader choice (page_defaults) round-trips too.
    session.apply_page_defaults({"reader": "cloud"})
    assert load_settings(sp).page_defaults["reader"] == "cloud"
    with pytest.raises(ModuleError):
        session.apply_page_defaults({"reader": "somewhere"})

    # The chosen browser wallet (Settings -> Wallet & Bridge) is remembered the same way.
    session.apply_page_defaults({"wallet": "io.rabby"})
    assert load_settings(sp).page_defaults["wallet"] == "io.rabby"
    assert bridge.runtime["page_defaults"]["wallet"] == "io.rabby"
    for bad in ("", "io.rabby; drop", "x" * 81, 5):
        with pytest.raises(ModuleError):
            session.apply_page_defaults({"wallet": bad})
