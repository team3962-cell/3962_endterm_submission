"""FIX53: exact swap bytes (C1), swap router from settings (C2), spender name = its address (C6)."""
from __future__ import annotations

import copy
import time

import pytest

from access_layer.core import FakeRpc, ModuleError, ToolContext
from access_layer.core.abi import enc_address, enc_uint
from access_layer.policy import _verify
from access_layer.policy._verify import verify_and_extract
from access_layer.policy.trust import Value
from access_layer.tools import TOOLS
from access_layer.tools.base import UNISWAP_V2_ROUTER, default_spenders_for_chain

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
BOB = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
EVIL = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"
AAVE = "0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2"
TABLE = default_spenders_for_chain(1)


def _w(n: int) -> str:
    return format(n, "064x")


def _ctx() -> ToolContext:
    def handler(method, params):
        if method == "eth_getCode":
            return "0x6000"
        data = params[0]["data"]
        if data.startswith("0xd06ca61f"):  # getAmountsOut -> uint[] [in, ..., out]
            n = int(data[138:202], 16)
            mids = [_w(1)] * (n - 2)
            return "0x" + _w(0x20) + _w(n) + _w(int(data[10:74], 16)) + "".join(mids) + _w(10**18)
        if data.startswith("0x7ecebe00"):  # nonces(owner)
            return "0x" + _w(3)
        raise AssertionError(f"unexpected call {data}")

    return ToolContext(rpc=FakeRpc(handler), chain_id=1, account=ACCOUNT, config={})


def _u(v):
    return Value(value=v, origins=frozenset({"user"}), trusted=True)


def _swap(args):
    sr = TOOLS.get("swap").run(args, _ctx()).sign_request
    return {k: _u(v) for k, v in args.items()}, sr


def _check(tool, vargs, sr, **kw):
    kw.setdefault("account", ACCOUNT)
    kw.setdefault("spender_table", TABLE)
    return verify_and_extract("t", tool, vargs, sr, **kw)


def _set_data(sr, data):
    sr = copy.deepcopy(sr)
    sr.tx["data"] = data
    return sr


def _words(data):
    return data[:10], [data[10 + i * 64: 10 + (i + 1) * 64] for i in range((len(data) - 10) // 64)]


def _join(sel, words):
    return sel + "".join(words)


TOKEN_SWAP = {"from": "USDC", "to": "DAI", "amount": "10"}  # three-hop route via WETH
ETH_SWAP = {"from": "ETH", "to": "USDC", "amount": "0.1"}


@pytest.mark.parametrize("args", [TOKEN_SWAP, ETH_SWAP, {"from": "USDC", "to": "ETH", "amount": "5"}])
def test_honest_swaps_still_verify(args):
    vargs, sr = _swap(args)
    _check("swap", vargs, sr, expected_router=UNISWAP_V2_ROUTER)


def test_c1_plain_swap_paying_someone_else_is_refused():
    vargs, sr = _swap(TOKEN_SWAP)
    sel, w = _words(sr.tx["data"])
    w[3] = enc_address(EVIL)[2:] if enc_address(EVIL).startswith("0x") else enc_address(EVIL)
    bad = _set_data(sr, _join(sel, w))
    bad.display["recipient"] = EVIL  # a faulty builder would also change its own description
    with pytest.raises(ModuleError) as exc:
        _check("swap", vargs, bad)
    assert "not to your account" in exc.value.message


def test_c1_extra_words_after_the_path_refused():
    vargs, sr = _swap(TOKEN_SWAP)
    with pytest.raises(ModuleError) as exc:
        _check("swap", vargs, _set_data(sr, sr.tx["data"] + _w(0)))
    assert "extra data" in exc.value.message


def test_c1_non_canonical_offset_refused():
    vargs, sr = _swap(TOKEN_SWAP)
    sel, w = _words(sr.tx["data"])
    w[2] = _w(0xC0)
    w.insert(5, _w(0))  # padding word so the moved array still decodes
    with pytest.raises(ModuleError) as exc:
        _check("swap", vargs, _set_data(sr, _join(sel, w)))
    assert "offset" in exc.value.message


def test_c1_route_through_an_unknown_middle_token_refused():
    vargs, sr = _swap(TOKEN_SWAP)
    sel, w = _words(sr.tx["data"])
    assert int(w[5], 16) == 3  # USDC -> WETH -> DAI
    w[7] = _w(int(EVIL, 16))
    with pytest.raises(ModuleError) as exc:
        _check("swap", vargs, _set_data(sr, _join(sel, w)))
    assert "via WETH" in exc.value.message


def test_c1_zero_min_out_refused():
    vargs, sr = _swap(TOKEN_SWAP)
    sel, w = _words(sr.tx["data"])
    w[1] = _w(0)
    bad = _set_data(sr, _join(sel, w))
    bad.display.pop("min_amount_out", None)
    with pytest.raises(ModuleError) as exc:
        _check("swap", vargs, bad)
    assert "amountOutMin is 0" in exc.value.message


@pytest.mark.parametrize("delta", [-5, 10 * 3600])
def test_c1_deadline_in_the_past_or_far_future_refused(delta):
    vargs, sr = _swap(TOKEN_SWAP)
    sel, w = _words(sr.tx["data"])
    w[4] = _w(int(time.time()) + delta)
    with pytest.raises(ModuleError) as exc:
        _check("swap", vargs, _set_data(sr, _join(sel, w)))
    assert "deadline" in exc.value.message


def test_c2_swap_to_another_router_refused():
    vargs, sr = _swap(TOKEN_SWAP)
    with pytest.raises(ModuleError) as exc:
        _check("swap", vargs, sr, expected_router=EVIL)
    assert "chosen exchange router" in exc.value.message


def test_c2_executor_passes_the_settings_router():
    import inspect

    from access_layer.dag import executor

    src = inspect.getsource(executor)
    assert 'spend_kwargs["expected_router"] = expected_router' in src
    assert 'sum_kwargs["expected_router"] = expected_router' in src


# --- C6 ---

def _approve(spender="aave"):
    args = {"token": "USDC", "spender": spender, "amount": "20"}
    sr = TOOLS.get("approve").run(args, _ctx()).sign_request
    return {k: _u(v) for k, v in args.items()}, sr


def test_c6_honest_named_spender_verifies():
    vargs, sr = _approve()
    _check("approve", vargs, sr)


def test_c6_name_pointing_at_another_address_refused():
    vargs, sr = _approve()
    bad = copy.deepcopy(sr)
    bad.tx["data"] = bad.tx["data"].replace(AAVE[2:].lower(), UNISWAP_V2_ROUTER[2:].lower())
    bad.display["spender"] = UNISWAP_V2_ROUTER
    with pytest.raises(ModuleError) as exc:
        _check("approve", vargs, bad)
    assert "in your settings" in exc.value.message


def test_c6_unknown_spender_name_refused():
    vargs, sr = _approve()
    vargs["spender"] = _u("compound")
    with pytest.raises(ModuleError):
        _check("approve", vargs, sr)


def test_c6_no_table_given_keeps_old_behaviour():
    vargs, sr = _approve()
    bad = copy.deepcopy(sr)
    bad.tx["data"] = bad.tx["data"].replace(AAVE[2:].lower(), UNISWAP_V2_ROUTER[2:].lower())
    bad.display["spender"] = UNISWAP_V2_ROUTER
    verify_and_extract("t", "approve", vargs, bad, account=ACCOUNT)  # direct call without a table
    assert _verify._SPENDER_TABLE.get() is None
