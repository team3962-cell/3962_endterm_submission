"""Tests for FIX86: a token's hard caps must stay strictly above its auto-approve amount on save."""
from __future__ import annotations

from decimal import Decimal
import json
from pathlib import Path
from typing import Any

import pytest

from access_layer.app import AppSession
from access_layer.core import ModuleError, PolicyConfig, TokenCap

from test_app import ALICE, _FakeAppBridge, _FakeTagged, _make_rpc, _send_plan


def _make_session(
    tmp_path: Path,
    policy: PolicyConfig | None = None,
) -> AppSession:
    settings_path = tmp_path / "settings.json"
    settings_path.write_text(json.dumps({"cloud_threshold": 10}), encoding="utf-8")
    initial_policy = policy or PolicyConfig(
        caps={
            "ETH": TokenCap(per_request="5", per_recipient="15"),
            "USDC": TokenCap(per_request="5000", per_recipient="15000"),
        },
        auto_approve_limit={"ETH": Decimal("0.25"), "USDC": Decimal("250")},
    )
    return AppSession(
        bridge=_FakeAppBridge([]),
        tagger=lambda text, book: _FakeTagged(text="x", entries=[]),
        planner=lambda tagged, book, llm, choose: _send_plan(tagged.entries),
        llm=lambda msgs: "",
        rpc=_make_rpc({}),
        address_book={"Alice": ALICE},
        policy=initial_policy,
        settings_path=str(settings_path),
    )


@pytest.mark.parametrize(
    ("label", "caps", "auto"),
    [
        (
            "auto equals per_request cap",
            {"USDC": {"per_request": "500", "per_recipient": "1500"}},
            {"USDC": "500"},
        ),
        (
            "auto equals per_recipient cap",
            {"USDC": {"per_request": "1500", "per_recipient": "500"}},
            {"USDC": "500"},
        ),
        (
            "auto greater than per_request cap",
            {"USDC": {"per_request": "500", "per_recipient": "1500"}},
            {"USDC": "720"},
        ),
        (
            "auto greater than both caps",
            {"USDC": {"per_request": "500", "per_recipient": "600"}},
            {"USDC": "720"},
        ),
        (
            "auto greater than per_recipient cap",
            {"ETH": {"per_request": "10", "per_recipient": "2"}},
            {"ETH": "3"},
        ),
    ],
)
def test_save_refuses_auto_approve_at_or_above_cap(
    tmp_path: Path,
    label: str,
    caps: dict[str, Any],
    auto: dict[str, str],
):
    session = _make_session(tmp_path)
    before = session.policy

    with pytest.raises(ModuleError) as exc_info:
        session.apply_page_setup(
            {
                "policy_caps": caps,
                "auto_approve_limit": auto,
            }
        )

    assert exc_info.value.code == "bad_setup", label
    sym = next(iter(auto))
    msg = exc_info.value.message
    assert sym in msg
    assert auto[sym] in msg
    assert caps[sym]["per_request"] in msg
    assert caps[sym]["per_recipient"] in msg
    assert session.policy == before


def test_save_refuses_lowering_cap_to_existing_auto_approve(tmp_path: Path):
    session = _make_session(tmp_path)
    before = session.policy

    # Existing USDC auto_approve_limit is 250; lowering per_request to 250 must fail.
    with pytest.raises(ModuleError) as exc_info:
        session.apply_page_setup(
            {
                "policy_caps": {
                    "ETH": {"per_request": "5", "per_recipient": "15"},
                    "USDC": {"per_request": "250", "per_recipient": "15000"},
                }
            }
        )

    assert exc_info.value.code == "bad_setup"
    assert "USDC" in exc_info.value.message
    assert "250" in exc_info.value.message
    assert session.policy == before


def test_save_refuses_raising_auto_approve_to_existing_cap(tmp_path: Path):
    session = _make_session(tmp_path)
    before = session.policy

    # Existing ETH per_request cap is 5; setting auto_approve_limit to 5 must fail.
    with pytest.raises(ModuleError) as exc_info:
        session.apply_page_setup({"auto_approve_limit": {"ETH": "5", "USDC": "250"}})

    assert exc_info.value.code == "bad_setup"
    assert "ETH" in exc_info.value.message
    assert "5" in exc_info.value.message
    assert session.policy == before


def test_save_accepts_auto_approve_just_below_both_caps(tmp_path: Path):
    session = _make_session(tmp_path)

    res = session.apply_page_setup(
        {
            "policy_caps": {
                "ETH": {"per_request": "5", "per_recipient": "5"},
                "USDC": {"per_request": "5000", "per_recipient": "15000"},
            },
            "auto_approve_limit": {
                "ETH": "4.9999",
                "USDC": "4999.99",
            },
        }
    )

    assert res == "Settings saved."
    assert session.policy.auto_approve_limit["ETH"] == Decimal("4.9999")
    assert session.policy.auto_approve_limit["USDC"] == Decimal("4999.99")


def test_save_accepts_auto_approve_absent_or_off(tmp_path: Path):
    session = _make_session(tmp_path)

    res = session.apply_page_setup(
        {
            "policy_caps": {
                "ETH": {"per_request": "5", "per_recipient": "15"},
                "USDC": {"per_request": "5000", "per_recipient": "15000"},
            },
            "auto_approve_limit": {},
        }
    )

    assert res == "Settings saved."
    assert session.policy.auto_approve_limit == {}


def test_save_accepts_auto_approve_when_token_has_no_caps_set(tmp_path: Path):
    session = _make_session(tmp_path)

    res = session.apply_page_setup(
        {
            "policy_caps": {
                "ETH": {"per_request": "5", "per_recipient": "15"},
            },
            "auto_approve_limit": {
                "ETH": "0.25",
                "DAI": "100",
            },
        }
    )

    assert res == "Settings saved."
    assert session.policy.auto_approve_limit["DAI"] == Decimal("100")


def test_startup_policy_load_allows_legacy_auto_at_or_above_cap(tmp_path: Path):
    legacy_raw = {
        "caps": {
            "ETH": {"per_request": "5", "per_recipient": "15"},
            "USDC": {"per_request": "500", "per_recipient": "1500"},
        },
        "auto_approve_limit": {
            "ETH": "5",
            "USDC": "720",
        },
    }
    policy_file = tmp_path / "legacy_policy.json"
    policy_file.write_text(json.dumps(legacy_raw), encoding="utf-8")

    loaded = PolicyConfig.model_validate(json.loads(policy_file.read_text(encoding="utf-8")))
    assert loaded.auto_approve_limit["ETH"] == Decimal("5")
    assert loaded.auto_approve_limit["USDC"] == Decimal("720")

    session = _make_session(tmp_path, policy=loaded)
    assert session.policy.auto_approve_limit["USDC"] == Decimal("720")
