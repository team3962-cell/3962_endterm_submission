"""Permit2 expiry: "Default" (policy.permit_expiry_seconds) or "Set every time" (picked per request on the page)."""
from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from access_layer.app.session import AppSession
from access_layer.bridge.server import _PROMPT_KEYS, BridgePrompt
from access_layer.core.errors import ModuleError
from access_layer.core.policy_config import PolicyConfig
from access_layer.tools.base import mentions_permit2, permit2_deadline, permit_deadline

REPO = Path(__file__).resolve().parents[2]
WEB = REPO / "source" / "web" / "src"


def picker_src() -> str:
    return (WEB / "components" / "Permit2ExpiryPicker.tsx").read_text(encoding="utf-8")


def _policy(mode: str = "ask") -> PolicyConfig:
    return PolicyConfig.model_validate({"permit_expiry_mode": mode, "permit_expiry_seconds": 1800})


def _check(mode: str, text: str, expiry=None):
    fake = SimpleNamespace(policy=_policy(mode))
    return AppSession._permit2_expiry_for(fake, SimpleNamespace(text=text, permit2_expiry=expiry))


def test_policy_mode_defaults_and_is_checked() -> None:
    assert PolicyConfig.model_validate({}).permit_expiry_mode == "default"
    assert _policy("ask").permit_expiry_mode == "ask"
    with pytest.raises(ModuleError):
        PolicyConfig.model_validate({"permit_expiry_mode": "sometimes"})


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Give Uniswap a Permit2 allowance of 10 USDC", True),
        ("sign a permit 2 for the router", True),
        ("use PERMIT-2", True),
        ("send 2 ETH to alice", False),
        ("sign a permit for the router", False),
    ],
)
def test_word_check(text: str, expected: bool) -> None:
    assert mentions_permit2(text) is expected


def test_default_mode_never_asks() -> None:
    assert _check("default", "Give Uniswap a Permit2 allowance") is None


def test_set_every_time_needs_the_picked_expiry_for_permit2_requests() -> None:
    with pytest.raises(ModuleError) as exc:
        _check("ask", "Give Uniswap a Permit2 allowance")
    assert exc.value.code == "permit2_expiry_needed"
    assert _check("ask", "send 1 ETH to bob") is None


def test_picked_expiry_must_be_in_the_window() -> None:
    now = int(time.time())
    assert _check("ask", "permit2 please", now + 3600) == now + 3600
    with pytest.raises(ModuleError):
        _check("ask", "permit2 please", now - 10)
    with pytest.raises(ModuleError):
        _check("ask", "permit2 please", now + 2**48)  # beyond what Permit2 can store
    assert _check("ask", "permit2 please", now + 86400 * 365 * 5) == now + 86400 * 365 * 5  # years are fine


def test_permit2_tools_use_the_picked_expiry_else_the_default() -> None:
    policy = _policy("ask")
    picked = int(time.time()) + 7200
    ctx = SimpleNamespace(policy=policy, config={"permit2_expiry_ts": picked})
    assert permit2_deadline(ctx) == picked
    plain = SimpleNamespace(policy=policy, config={})
    assert abs(permit2_deadline(plain) - permit_deadline(plain)) <= 1
    for tool in ("sign_permit2_permit.py", "set_permit2_allowance.py"):
        src = (REPO / "source" / "src" / "access_layer" / "tools" / tool).read_text(encoding="utf-8")
        assert "permit2_deadline(ctx)" in src and "= permit_deadline(ctx)" not in src


def test_bridge_carries_the_expiry() -> None:
    assert "permit2_expiry" in _PROMPT_KEYS
    assert BridgePrompt(id="p", text="t", account="0x", chain_id=1, permit2_expiry=123).permit2_expiry == 123


def test_page_has_the_switch_and_the_picker() -> None:
    signing = (WEB / "components" / "SetupPanel.tsx").read_text(encoding="utf-8")
    assert "Set every time" in signing and "permitExpiryMode" in signing
    # With "Set every time" the default expiry field is hidden.
    assert signing.index('expiryMode === "default" ? (') < signing.index("setup-permit-expiry-label")
    picker = (WEB / "components" / "Permit2ExpiryPicker.tsx").read_text(encoding="utf-8")
    assert 'type="date"' in picker and 'type="time"' in picker
    assert "set a default expiry" in picker and "1 year" in picker  # Duration buttons and the Settings hint
    assert "DurationButtons" in signing  # Settings uses the same Duration buttons
    assert "setup-permit-expiry-custom" not in signing  # no typed duration field (removed 4 Dec)
    assert "disabled={disabled || tooLong}" not in picker_src()  # long durations are never blocked
    assert "setup-permit-expiry-date" in signing and "setup-permit-expiry-time" in signing  # and a date and time
    assert "LongExpiryWarning" in signing and "LongExpiryWarning" in picker_src()  # warning above 24 hours
    css = (WEB / "styles.css").read_text(encoding="utf-8")
    picker_css = css[css.index(".kibo-permit2-picker {"):]
    assert "aboveComposer" in (WEB / "App.tsx").read_text(encoding="utf-8")  # inside the prompt box container: same width
    app = (WEB / "App.tsx").read_text(encoding="utf-8")
    assert "mentionsPermit2(" in app and "permit2Expiry" in app
