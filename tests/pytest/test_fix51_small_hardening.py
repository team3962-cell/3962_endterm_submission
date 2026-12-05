"""FIX51 small items done directly: C3 (strict hex), C4 (permit chainId required), C14 (generic User-Agent)."""
from __future__ import annotations

import copy

import pytest

from access_layer.core import FakeRpc, ModuleError, ToolContext
from access_layer.policy import _verify
from access_layer.policy._verify import verify_and_extract
from access_layer.tools import TOOLS

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"


def _ctx() -> ToolContext:
    def handler(method, params):
        if method == "eth_getCode":
            return "0x6000"
        if params[0]["data"].startswith("0x7ecebe00"):  # nonces(owner)
            return "0x" + format(3, "064x")
        raise AssertionError(f"unexpected call {params}")

    return ToolContext(rpc=FakeRpc(handler), chain_id=1, account=ACCOUNT, config={"deadline_ts": 2_000_000_000})


# --- C3: a trailing newline is not valid hex ---

@pytest.mark.parametrize("bad", ["0x0\n", "0x1a\n", "0x\n"])
def test_c3_hex_uint_rejects_trailing_newline(bad):
    with pytest.raises(ModuleError):
        _verify._parse_hex_uint("t", bad, "value")


def test_c3_hex_data_rejects_trailing_newline_and_keeps_good_values():
    with pytest.raises(ModuleError):
        _verify._parse_hex_data("t", "0xdeadbeef\n")
    assert _verify._parse_hex_uint("t", "0x0", "value") == 0
    assert _verify._parse_hex_data("t", "0xdeadbeef") == "0xdeadbeef"


# --- C4: an EIP-2612 permit without chainId is refused ---

def _permit():
    args = {"token": "USDC", "spender": "aave", "amount": "20"}
    sr = TOOLS.get("permit").run(args, _ctx()).sign_request
    return args, sr


def _verify_permit(args, sr):
    return verify_and_extract(
        "t", "permit", args, sr, now=1_999_999_000.0, account=ACCOUNT, origin_rules=False,
        max_permit_deadline_seconds=10**9,
    )


def test_c4_honest_permit_still_verifies():
    args, sr = _permit()
    assert sr.typed_data["domain"]["chainId"] == 1
    _verify_permit(args, sr)


@pytest.mark.parametrize("cid", [None, "1", True, 5])
def test_c4_permit_missing_or_wrong_chain_id_refused(cid):
    args, sr = _permit()
    sr = copy.deepcopy(sr)
    if cid is None:
        del sr.typed_data["domain"]["chainId"]
    else:
        sr.typed_data["domain"]["chainId"] = cid
    with pytest.raises(ModuleError) as exc:
        _verify_permit(args, sr)
    assert "chainId" in exc.value.message


# --- C14: no app name in User-Agents ---

def test_c14_user_agents_do_not_name_the_app():
    from access_layer.app import oa_tickets
    from access_layer.webfetch import fetch

    for ua in (oa_tickets._USER_AGENT, fetch.DEFAULT_USER_AGENT):
        assert ua.startswith("Mozilla/5.0 (")
        low = ua.lower()
        assert "access" not in low and "layer" not in low and "oa-tickets" not in low
