"""policy.permit_expiry_seconds: how long permits, Permit2 permits and Permit2 allowances stay valid."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from access_layer.app.session import AppSession, load_settings
from access_layer.core import FakeRpc, ModuleError, PolicyConfig, ToolContext
from access_layer.core.abi import SELECTORS, enc_uint
from access_layer.front.llm import make_llm
from access_layer.policy import spend_of
from access_layer.tools import TOOLS
from access_layer.tools.base import PERMIT_DEADLINE_SECONDS

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
BOB = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"


def _rpc() -> FakeRpc:
    def handler(method: str, params: list) -> Any:
        if method == "eth_getCode":
            return "0x6000"
        data = (params[0].get("data") or "").lower()
        if data.startswith(SELECTORS["allowance(address,address,address)"]):
            return "0x" + enc_uint(0) + enc_uint(0) + enc_uint(0)
        if data.startswith(SELECTORS["allowance(address,address)"]):
            return "0x" + enc_uint(10**12)
        if data.startswith(SELECTORS["nonces(address)"]):
            return "0x" + enc_uint(0)
        raise AssertionError(f"unexpected {method} {params}")

    return FakeRpc(handler)


def _ctx(expiry: int | None = None) -> ToolContext:
    policy = PolicyConfig() if expiry is None else PolicyConfig(permit_expiry_seconds=expiry)
    return ToolContext(rpc=_rpc(), chain_id=1, account=ACCOUNT, policy=policy)


def test_default_is_thirty_minutes() -> None:
    assert PolicyConfig().permit_expiry_seconds == PERMIT_DEADLINE_SECONDS == 1800


@pytest.mark.parametrize("bad", [59, 0, -5, True, "600", 2**47 + 1])
def test_bad_values_refused(bad: Any) -> None:
    with pytest.raises(ModuleError) as e:
        PolicyConfig(permit_expiry_seconds=bad)
    assert e.value.code == "bad_policy"


@pytest.mark.parametrize(
    "tool, args, field",
    [
        ("sign_permit2_permit", {"token": "USDC", "spender": BOB, "amount": "1"}, "expiration"),
        ("set_permit2_allowance", {"token": "USDC", "spender": BOB, "amount": "1"}, "expiration"),
        ("permit", {"token": "USDC", "spender": BOB, "amount": "1"}, "deadline"),
    ],
)
def test_tools_use_the_policy_expiry(tool: str, args: dict[str, Any], field: str) -> None:
    before = int(time.time())
    sr = TOOLS.get(tool).run(args, _ctx(expiry=600)).sign_request
    assert before + 600 <= sr.display[field] <= int(time.time()) + 600
    # The policy check accepts it (inside max_permit_deadline_seconds).
    spend_of(tool, args, sr, account=ACCOUNT)


def test_swap_keeps_its_own_ten_minutes() -> None:
    rpc = FakeRpc(lambda m, p: "0x" + enc_uint(32) + enc_uint(2) + enc_uint(100 * 10**6) + enc_uint(10**18))
    ctx = ToolContext(rpc=rpc, chain_id=1, account=ACCOUNT, policy=PolicyConfig(permit_expiry_seconds=7200))
    before = int(time.time())
    sr = TOOLS.get("swap").run({"from": "USDC", "to": "ETH", "amount": 100}, ctx).sign_request
    assert before + 600 <= sr.display["deadline"] <= int(time.time()) + 600


def _write(tmp_path: Path, policy: dict[str, Any]) -> Path:
    (tmp_path / "address_book.json").write_text(json.dumps({"Alice": BOB}))
    (tmp_path / "policy.json").write_text(json.dumps({"caps": {"USDC": {"per_request": "50", "per_recipient": "50"}}, **policy}))
    sp = tmp_path / "app_settings.json"
    sp.write_text(
        json.dumps(
            {
                "rpc": "http://127.0.0.1:8545",
                "address_book": "address_book.json",
                "policy": "policy.json",
                "llm": {"base_url": "http://127.0.0.1:8080/v1", "model": "local-model"},
            }
        )
    )
    return sp


def test_settings_file_loads_it_and_refuses_more_than_the_max(tmp_path: Path) -> None:
    assert load_settings(_write(tmp_path, {"permit_expiry_seconds": 3600})).policy.permit_expiry_seconds == 3600
    # A maximum in the policy file no longer limits the expiry the user set.
    assert load_settings(
        _write(tmp_path, {"permit_expiry_seconds": 7200, "max_permit_deadline_seconds": 3600})
    ).policy.permit_expiry_seconds == 7200
    # A short maximum now works when the expiry is shorter too.
    s = load_settings(_write(tmp_path, {"permit_expiry_seconds": 300, "max_permit_deadline_seconds": 600}))
    assert s.policy.permit_expiry_seconds == 300


class _Bridge:
    def __init__(self) -> None:
        self.runtime_setup: dict[str, Any] = {}

    def set_cloud_reader_available(self, available: bool) -> None:
        pass

    def set_ask_before_every_signing(self, value: bool) -> None:
        pass

    def set_provider_options(self, **kwargs: Any) -> None:
        pass

    def set_runtime_setup(self, **kwargs: Any) -> None:
        self.runtime_setup = dict(kwargs)


def test_page_setup_changes_and_saves_it(tmp_path: Path) -> None:
    sp = _write(tmp_path, {})
    settings = load_settings(sp)
    bridge = _Bridge()
    session = AppSession(
        bridge=bridge,
        tagger=lambda text, ab: (text, {}),
        planner=lambda *a, **k: None,
        llm=make_llm("http://127.0.0.1:8080/v1", "local-model", None),
        rpc=FakeRpc(lambda m, p: "0x1"),
        address_book=settings.address_book,
        policy=settings.policy,
        settings_path=str(sp),
        env_path=str(tmp_path / ".env"),
    )
    session.apply_page_setup({"cloud_threshold": 10, "permit_expiry_seconds": 3600})
    assert session.policy.permit_expiry_seconds == 3600
    assert bridge.runtime_setup["permit_expiry_seconds"] == 3600
    assert bridge.runtime_setup["max_permit_deadline_seconds"] == 2**47
    saved = json.loads((tmp_path / "policy.json").read_text(encoding="utf-8"))
    assert saved["permit_expiry_seconds"] == 3600 and saved["caps"]["USDC"]["per_request"] == "50"
    for bad in (30, 2**47 + 1, "600"):
        with pytest.raises(ModuleError) as e:
            session.apply_page_setup({"cloud_threshold": 10, "permit_expiry_seconds": bad})
        assert e.value.code == "bad_setup"
    assert session.policy.permit_expiry_seconds == 3600
