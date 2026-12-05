"""Sign tools only BUILD unsigned requests. No keys anywhere: account is Anvil test account #0 address only."""
from decimal import Decimal
import time

import pytest

from access_layer.core import FakeRpc, ModuleError, PolicyConfig, ToolContext
from access_layer.tools import TOOLS
from access_layer.tools.base import PERMIT2, UNISWAP_V2_ROUTER

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
BOB = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
USDC = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
WETH = "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"
ROUTER = "0x7a250d5630B4cF539739dF2C5dAcb4c659F2488D"
AAVE = "0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2"


def w(n: int) -> str:
    return format(n, "064x")


def a(addr: str) -> str:
    return addr[2:].lower().rjust(64, "0")


def make_rpc(quote_out=10**18, nonce=3):
    def handler(method, params):
        if method == "eth_getCode":
            return "0x6000"
        data = params[0]["data"]
        if data.startswith("0xd06ca61f"):  # getAmountsOut -> uint[] [in, out]
            n = int(data[138:202], 16)
            mids = [w(1)] * (n - 2)
            return "0x" + w(0x20) + w(n) + w(int(data[10:74], 16)) + "".join(mids) + w(quote_out)
        if data.startswith("0x7ecebe00"):  # nonces(owner)
            return "0x" + w(nonce)
        raise AssertionError(f"unexpected call {data}")
    return FakeRpc(handler)


def ctx(**kw):
    base = dict(rpc=make_rpc(), chain_id=1, account=ACCOUNT, config={"deadline_ts": 2_000_000_000})
    base.update(kw)
    return ToolContext(**base)


def test_registered():
    for n in ("send", "swap", "swap_and_send", "approve", "permit"):
        assert TOOLS.get(n).spec.exec_class == "sign"


def test_send_eth():
    r = TOOLS.get("send").run({"to": BOB, "amount": "1.5", "token": "ETH"}, ctx())
    sr = r.sign_request
    assert sr.kind == "transaction" and sr.chain_id == 1
    assert sr.tx == {"to": BOB, "value": hex(15 * 10**17), "data": "0x"}
    assert sr.display["recipient"] == BOB


def test_send_usdc_calldata():
    r = TOOLS.get("send").run({"to": BOB, "amount": 25, "token": "usdc"}, ctx())
    assert r.sign_request.tx == {
        "to": USDC, "value": "0x0",
        "data": "0xa9059cbb" + "00000000000000000000000070997970c51812dc3a010c7d01b50e0d17dc79c8"
                + "00000000000000000000000000000000000000000000000000000000017d7840",
    }


def test_send_unknown_token():
    with pytest.raises(ModuleError) as e:
        TOOLS.get("send").run({"to": BOB, "amount": 1, "token": "PEPE"}, ctx())
    assert e.value.module == "tool.send" and e.value.code == "unknown_token"


def test_send_bad_address():
    with pytest.raises(ModuleError) as e:
        TOOLS.get("send").run({"to": "0x1234", "amount": 1, "token": "ETH"}, ctx())
    assert e.value.code == "bad_address" and e.value.module == "tool.send"


def test_send_too_many_decimals():
    with pytest.raises(ModuleError) as e:
        TOOLS.get("send").run({"to": BOB, "amount": "1.0000001", "token": "USDC"}, ctx())
    assert e.value.code == "too_many_decimals"


@pytest.mark.parametrize("amt", [True, 0, -1, "abc"])
def test_send_bad_amounts(amt):
    with pytest.raises(ModuleError) as e:
        TOOLS.get("send").run({"to": BOB, "amount": amt, "token": "ETH"}, ctx())
    assert e.value.module == "tool.send" and e.value.code == "bad_amount"


def test_approve_aave_calldata():
    r = TOOLS.get("approve").run({"token": "USDC", "spender": "Aave", "amount": 100}, ctx())
    assert r.sign_request.tx == {"to": USDC, "value": "0x0",
                                 "data": "0x095ea7b3" + a(AAVE) + w(100 * 10**6)}


@pytest.mark.parametrize("amt", ["unlimited", "max", str(2**256 - 1), str((2**255) // 10**18 + 1)])
def test_approve_unlimited_rejected(amt):
    with pytest.raises(ModuleError) as e:
        TOOLS.get("approve").run({"token": "DAI", "spender": "aave", "amount": amt},
                                 ctx(tokens=ctx().tokens))
    assert e.value.module == "tool.approve" and e.value.code == "unlimited_rejected"


def test_approve_eth_and_unknown_spender():
    with pytest.raises(ModuleError) as e:
        TOOLS.get("approve").run({"token": "ETH", "spender": "aave", "amount": 1}, ctx())
    assert e.value.code == "native_not_approvable"
    with pytest.raises(ModuleError) as e:
        TOOLS.get("approve").run({"token": "USDC", "spender": "compound", "amount": 1}, ctx())
    assert e.value.code == "unknown_spender"


def test_permit_typed_data():
    r = TOOLS.get("permit").run({"token": "USDC", "spender": "aave", "amount": 20}, ctx())
    sr = r.sign_request
    assert sr.kind == "typed_data" and sr.tx is None
    td = sr.typed_data
    assert td["primaryType"] == "Permit"
    assert td["domain"] == {"name": "USD Coin", "version": "2", "chainId": 1, "verifyingContract": USDC}
    assert [f["name"] for f in td["types"]["Permit"]] == ["owner", "spender", "value", "nonce", "deadline"]
    assert td["message"] == {"owner": ACCOUNT, "spender": AAVE, "value": "20000000", "nonce": "3",
                             "deadline": "2000000000"}


def test_permit_unsupported():
    with pytest.raises(ModuleError) as e:
        TOOLS.get("permit").run({"token": "USDT", "spender": "aave", "amount": 1}, ctx())
    assert e.value.code == "permit_unsupported"


def test_swap_usdc_to_eth():
    c = ctx()
    r = TOOLS.get("swap").run({"from": "USDC", "to": "ETH", "amount": 3000}, c)
    tx = r.sign_request.tx
    assert tx["to"] == ROUTER and tx["value"] == "0x0"
    d = tx["data"]
    assert d.startswith("0x18cbafe5")
    words = [d[10 + i * 64: 10 + (i + 1) * 64] for i in range((len(d) - 10) // 64)]
    min_out = 10**18 * (10000 - 50) // 10000
    assert words == [w(3000 * 10**6), w(min_out), w(0xa0), a(ACCOUNT), w(2_000_000_000), w(2), a(USDC), a(WETH)]
    assert r.meta["needs_allowance"] == {"token": "USDC", "token_address": USDC, "spender": ROUTER,
                                         "amount": str(3000 * 10**6)}
    assert c.rpc.calls[0][1][0]["to"] == ROUTER


def test_swap_eth_to_token_value():
    r = TOOLS.get("swap").run({"from": "ETH", "to": "USDC", "amount": "0.5"}, ctx())
    tx = r.sign_request.tx
    assert tx["data"].startswith("0x7ff36ab5") and tx["value"] == hex(5 * 10**17)
    assert "needs_allowance" not in r.meta


def test_swap_missing_rpc():
    with pytest.raises(ModuleError) as e:
        TOOLS.get("swap").run({"from": "USDC", "to": "ETH", "amount": 1}, ctx(rpc=None))
    assert e.value.module == "tool.swap" and e.value.code == "missing_context"


def test_swap_and_send_recipient():
    r = TOOLS.get("swap_and_send").run({"from": "USDC", "to": "DAI", "amount": 10, "to_address": BOB}, ctx())
    d = r.sign_request.tx["data"]
    assert d.startswith("0x38ed1739")
    assert d[10 + 3 * 64: 10 + 4 * 64] == a(BOB)
    assert r.sign_request.display["recipient"] == BOB


def test_swap_slippage_default_from_policy_ignores_config():
    c = ctx(
        config={"deadline_ts": 2_000_000_000, "slippage_bps": 999},
        policy=PolicyConfig(slippage_default_bps=75, slippage_max_bps=200),
    )
    r = TOOLS.get("swap").run({"from": "USDC", "to": "ETH", "amount": 3000}, c)
    sr = r.sign_request
    assert sr.display["slippage_used_bps"] == 75
    assert sr.display["slippage_bps"] == 75
    assert sr.display["slippage_source"] == "settings"
    assert sr.display["slippage_clamped"] is False
    assert "slippage_requested_bps" not in sr.display
    assert "75 bps" in sr.summary and "from settings" in sr.summary
    min_out = 10**18 * (10000 - 75) // 10000
    d = sr.tx["data"]
    assert d[10 + 1 * 64: 10 + 2 * 64] == w(min_out)


@pytest.mark.parametrize("slippage,expected_bps", [
    (0.5, 50),
    ("0.25", 25),
    (Decimal("0.01"), 1),
    (1, 100),
])
def test_swap_slippage_given_within_max(slippage, expected_bps):
    c = ctx(policy=PolicyConfig(slippage_default_bps=50, slippage_max_bps=150))
    r = TOOLS.get("swap").run({"from": "USDC", "to": "ETH", "amount": 3000, "slippage": slippage}, c)
    sr = r.sign_request
    assert sr.display["slippage_used_bps"] == expected_bps
    assert sr.display["slippage_requested_bps"] == expected_bps
    assert sr.display["slippage_source"] == "prompt"
    assert sr.display["slippage_clamped"] is False
    assert f"{expected_bps} bps" in sr.summary and "from prompt" in sr.summary
    min_out = 10**18 * (10000 - expected_bps) // 10000
    d = sr.tx["data"]
    assert d[10 + 1 * 64: 10 + 2 * 64] == w(min_out)


def test_swap_and_swap_and_send_slippage_clamped():
    c = ctx(policy=PolicyConfig(slippage_default_bps=50, slippage_max_bps=100))
    for tool_name, extra in [("swap", {}), ("swap_and_send", {"to_address": BOB})]:
        r = TOOLS.get(tool_name).run({"from": "USDC", "to": "ETH", "amount": 3000, "slippage": 2.5, **extra}, c)
        sr = r.sign_request
        assert sr.display["slippage_requested_bps"] == 250
        assert sr.display["slippage_used_bps"] == 100
        assert sr.display["slippage_bps"] == 100
        assert sr.display["slippage_clamped"] is True
        assert sr.display["slippage_source"] == "prompt"
        assert "reduced" in sr.summary.lower()
        assert "100 bps" in sr.summary and "250 bps" in sr.summary and "from prompt" in sr.summary
        min_out = 10**18 * (10000 - 100) // 10000
        d = sr.tx["data"]
        assert d[10 + 1 * 64: 10 + 2 * 64] == w(min_out)


@pytest.mark.parametrize("bad_slippage", [
    0, 0.0, "0", -0.5, -1, "-0.01", True, False, None, "abc", "",
    Decimal("NaN"), Decimal("Infinity"), 0.125, "0.001", Decimal("1.234"),
])
def test_swap_bad_slippage(bad_slippage):
    with pytest.raises(ModuleError) as e:
        TOOLS.get("swap").run({"from": "USDC", "to": "ETH", "amount": 100, "slippage": bad_slippage}, ctx())
    assert e.value.module == "tool.swap" and e.value.code == "bad_slippage"


def test_sign_tools_leave_origins_empty():
    c = ctx()
    assert TOOLS.get("send").run({"to": BOB, "amount": 1, "token": "ETH"}, c).origins == set()
    assert TOOLS.get("swap").run({"from": "USDC", "to": "ETH", "amount": 100}, c).origins == set()
    assert TOOLS.get("swap_and_send").run(
        {"from": "USDC", "to": "DAI", "amount": 10, "to_address": BOB}, c
    ).origins == set()
    assert TOOLS.get("approve").run({"token": "USDC", "spender": "aave", "amount": 10}, c).origins == set()
    assert TOOLS.get("permit").run({"token": "USDC", "spender": "aave", "amount": 10}, c).origins == set()


def test_approve_uniswap_maps_to_v2_router_and_allows_raw_for_executor():
    r = TOOLS.get("approve").run({"token": "USDC", "spender": "uniswap", "amount": 50}, ctx())
    assert r.sign_request.tx["data"] == "0x095ea7b3" + a(UNISWAP_V2_ROUTER) + w(50 * 10**6)
    assert r.sign_request.display["spender"] == UNISWAP_V2_ROUTER
    assert r.sign_request.display["spender"] != PERMIT2

    # Executor's auto-inserted approval passes the raw router address directly
    r_raw = TOOLS.get("approve").run({"token": "USDC", "spender": ROUTER, "amount": 50}, ctx())
    assert r_raw.sign_request.display["spender"] == ROUTER
    assert r_raw.sign_request.display["spender_label"] == ROUTER


def test_permit_uses_30min_default_deadline_and_swap_keeps_10min():
    before = int(time.time())
    p = TOOLS.get("permit").run(
        {"token": "USDC", "spender": "aave", "amount": 10},
        ctx(config={}),
    )
    s = TOOLS.get("swap").run(
        {"from": "USDC", "to": "ETH", "amount": 100},
        ctx(config={}),
    )
    after = int(time.time())
    p_dl = p.sign_request.display["deadline"]
    s_dl = s.sign_request.display["deadline"]
    assert before + 1800 <= p_dl <= after + 1800
    assert before + 600 <= s_dl <= after + 600


def test_sign_tools_accepted_kinds_and_optional_slippage():
    send_args = {a.name: a for a in TOOLS.get("send").spec.args}
    assert "output:websearch:address" in send_args["to"].accepted
    assert "output:doc_search:address" in send_args["to"].accepted
    assert "output:websearch:amount" in send_args["amount"].accepted
    assert "output:doc_search:amount" in send_args["amount"].accepted
    assert "output:doc_search:amount_sum" not in send_args["amount"].accepted
    assert "output:doc_search:currency" in send_args["token"].accepted

    swap_args = TOOLS.get("swap").spec.args
    assert [a.name for a in swap_args] == ["from", "to", "amount", "slippage", "exchange"]
    assert "output:doc_search:currency" in swap_args[0].accepted
    assert "output:doc_search:currency" in swap_args[1].accepted
    assert "output:websearch:amount" in swap_args[2].accepted
    assert "output:doc_search:amount" in swap_args[2].accepted
    assert "output:doc_search:amount_sum" not in swap_args[2].accepted
    assert swap_args[3].optional is True and swap_args[3].accepted == ["number"]
    assert swap_args[4].optional is True and swap_args[4].accepted == ["string"]

    sas_args = TOOLS.get("swap_and_send").spec.args
    assert [a.name for a in sas_args] == ["from", "to", "amount", "to_address", "slippage", "exchange"]
    assert "output:doc_search:currency" in sas_args[0].accepted
    assert "output:doc_search:currency" in sas_args[1].accepted
    assert "output:websearch:amount" in sas_args[2].accepted
    assert "output:doc_search:amount" in sas_args[2].accepted
    assert "output:doc_search:amount_sum" not in sas_args[2].accepted
    assert "output:websearch:address" in sas_args[3].accepted
    assert "output:doc_search:address" in sas_args[3].accepted
    assert sas_args[4].optional is True and sas_args[4].accepted == ["number"]
    assert sas_args[5].optional is True and sas_args[5].accepted == ["string"]

    app_args = {a.name: a for a in TOOLS.get("approve").spec.args}
    assert app_args["token"].accepted == ["currency", "output:doc_search:currency"]
    assert app_args["spender"].accepted == ["string", "crypto_address", "output:websearch:address", "output:doc_search:address", "output:check_registry"]
    assert "output:websearch:amount" in app_args["amount"].accepted
    assert "output:doc_search:amount" in app_args["amount"].accepted
    assert "output:doc_search:amount_sum" not in app_args["amount"].accepted

    perm_args = {a.name: a for a in TOOLS.get("permit").spec.args}
    assert perm_args["token"].accepted == ["currency", "output:doc_search:currency"]
    assert perm_args["spender"].accepted == ["string", "crypto_address", "output:websearch:address", "output:doc_search:address", "output:check_registry"]
    assert "output:websearch:amount" in perm_args["amount"].accepted
    assert "output:doc_search:amount" in perm_args["amount"].accepted
    assert "output:doc_search:amount_sum" not in perm_args["amount"].accepted


def test_fix4a_permit_accepts_raw_spender():
    r = TOOLS.get("permit").run({"token": "USDC", "spender": BOB, "amount": 15}, ctx())
    sr = r.sign_request
    assert sr.kind == "typed_data"
    assert sr.typed_data["message"]["spender"] == BOB
    assert sr.display["spender"] == BOB
    assert sr.display["spender_label"] == BOB
    assert BOB in sr.summary


def test_f16_no_rounding_in_token_conversions():
    c = ctx()
    dai = c.tokens.get("DAI", 1)

    # 30-digit input with 19 decimal places (1 more than DAI's 18) must raise too_many_decimals, never round
    with pytest.raises(ModuleError) as e:
        TOOLS.get("send").run({"to": BOB, "amount": "12345678901.1234567890123456789", "token": "DAI"}, c)
    assert e.value.module == "tool.send" and e.value.code == "too_many_decimals"

    # 29-digit input with exactly 18 decimal places converts without rounding
    r = TOOLS.get("send").run({"to": BOB, "amount": "12345678901.123456789012345678", "token": "DAI"}, c)
    expected_raw = 12345678901123456789012345678
    assert r.sign_request.display["amount_base_units"] == str(expected_raw)
    assert r.sign_request.display["amount"] == "12345678901.123456789012345678"

    # from_base_units also never rounds >28 digits
    exact_back = c.tokens.from_base_units(123456789011234567890123456789, dai)
    assert exact_back == Decimal("123456789011.234567890123456789")
    assert str(exact_back) == "123456789011.234567890123456789"


def test_f7_sign_tools_never_emit_scientific_notation():
    c = ctx()

    r_dust = TOOLS.get("send").run({"to": BOB, "amount": "0.0000001", "token": "ETH"}, c)
    assert r_dust.sign_request.display["amount"] == "0.0000001"
    assert r_dust.value["amount"] == "0.0000001"
    assert "0.0000001 ETH" in r_dust.sign_request.summary
    assert "1e-7" not in r_dust.sign_request.summary.lower()

    r_trim = TOOLS.get("send").run({"to": BOB, "amount": "10.5000", "token": "USDC"}, c)
    assert r_trim.sign_request.display["amount"] == "10.5"
    assert "10.5 USDC" in r_trim.sign_request.summary

    r_big = TOOLS.get("send").run({"to": BOB, "amount": "10000000000", "token": "ETH"}, c)
    assert r_big.sign_request.display["amount"] == "10000000000"
    assert "10000000000 ETH" in r_big.sign_request.summary
    assert "1e+10" not in r_big.sign_request.summary.lower()

    r_app = TOOLS.get("approve").run({"token": "USDC", "spender": "aave", "amount": "0.000001"}, c)
    assert r_app.sign_request.display["amount"] == "0.000001"
    assert "0.000001 USDC" in r_app.sign_request.summary

    r_perm = TOOLS.get("permit").run({"token": "USDC", "spender": "aave", "amount": "0.000001"}, c)
    assert r_perm.sign_request.display["amount"] == "0.000001"
    assert "0.000001 USDC" in r_perm.sign_request.summary

    c_small_quote = ctx(rpc=make_rpc(quote_out=100_000_000_000))  # 1e-7 ETH quoted
    r_swap = TOOLS.get("swap").run({"from": "USDC", "to": "ETH", "amount": "10000000000"}, c_small_quote)
    assert r_swap.sign_request.display["amount_in"] == "10000000000"
    assert r_swap.sign_request.display["quoted_amount_out"] == "0.0000001"
    assert r_swap.sign_request.display["min_amount_out"] == "0.0000000995"
    assert "e-" not in r_swap.sign_request.summary.lower()
    assert "e+" not in r_swap.sign_request.summary.lower()

    r_sas = TOOLS.get("swap_and_send").run(
        {"from": "ETH", "to": "USDC", "amount": "0.0000001", "to_address": BOB},
        ctx(rpc=make_rpc(quote_out=100)),
    )
    assert r_sas.sign_request.display["amount_in"] == "0.0000001"
    assert "0.0000001 ETH" in r_sas.sign_request.summary
    assert "1e-7" not in r_sas.sign_request.summary.lower()


def _allowance_rpc(raw_allowance: int, *, fail: bool = False):
    calls: list[tuple[str, list]] = []

    def handler(method, params):
        if method == "eth_getCode":
            return "0x6000"
        calls.append((method, params))
        if fail:
            raise ModuleError("core.rpc", "rpc_error", "rpc down")
        data = params[0]["data"]
        assert data.startswith("0xdd62ed3e")
        return "0x" + w(raw_allowance)

    rpc = FakeRpc(handler)
    return rpc, calls


def test_fix7a_approve_usdt_and_approve_zero_first():
    from access_layer.core import Token, TokenList, default_token_list

    tool = TOOLS.get("approve")
    usdt = "0xdAC17F958D2ee523a2206206994597C13D831ec7"

    # Non-approve_zero_first token (USDC) makes zero RPC calls even when rpc is failing/absent
    res_usdc = tool.run({"token": "USDC", "spender": "aave", "amount": "10"}, ctx(rpc=None))
    assert res_usdc.reset_sign_request is None
    assert len(res_usdc.sign_requests) == 1

    # USDT with allowance == 0 -> single request, after 1 eth_call allowance check
    rpc0, calls0 = _allowance_rpc(0)
    res0 = tool.run({"token": "USDT", "spender": "aave", "amount": "10"}, ctx(rpc=rpc0))
    assert len(calls0) == 1
    assert calls0[0][1][0]["to"].lower() == usdt.lower()
    assert res0.reset_sign_request is None
    assert len(res0.sign_requests) == 1

    # USDT with allowance > 0 (even equal to raw_target) -> two requests: reset(0) then main(target)
    for existing in (5_000_000, 10_000_000):
        rpc_nz, _ = _allowance_rpc(existing)
        res_nz = tool.run({"token": "USDT", "spender": "aave", "amount": "10"}, ctx(rpc=rpc_nz))
        assert len(res_nz.sign_requests) == 2
        reset_sr, main_sr = res_nz.sign_requests
        assert reset_sr is res_nz.reset_sign_request
        assert main_sr is res_nz.sign_request
        assert reset_sr.tx["to"].lower() == usdt.lower()
        assert reset_sr.tx["data"] == "0x095ea7b3" + a(AAVE) + w(0)
        assert reset_sr.display["action"] == "revoke_allowance"
        assert reset_sr.display["amount"] == "0"
        assert reset_sr.display["amount_base_units"] == "0"
        assert reset_sr.display["spender"].lower() == AAVE.lower()
        assert main_sr.tx["data"] == "0x095ea7b3" + a(AAVE) + w(10_000_000)

    # Amount == 0 is rejected by approve (zero approvals use revoke_allowance) and
    # maybe_build_reset_approve_request returns None for raw_target=0 with no RPC call
    with pytest.raises(ModuleError) as e_zero:
        tool.run({"token": "USDT", "spender": "aave", "amount": "0"}, ctx(rpc=None))
    assert e_zero.value.module == "tool.approve" and e_zero.value.code == "bad_amount"
    from access_layer.tools.base import maybe_build_reset_approve_request

    usdt_tok = default_token_list().get("USDT", 1)
    assert maybe_build_reset_approve_request(tool, usdt_tok, AAVE, "aave", 0, ctx(rpc=None)) is None

    # revoke_allowance is unaffected and makes no extra RPC call
    res_rev = TOOLS.get("revoke_allowance").run({"token": "USDT", "spender": "aave"}, ctx(rpc=None))
    assert res_rev.reset_sign_request is None
    assert len(res_rev.sign_requests) == 1

    # Custom TokenList with approve_zero_first=True triggers the same reset behavior
    custom = TokenList([Token(symbol="ZUSD", chain_id=1, address="0x" + "55" * 20, decimals=6, approve_zero_first=True)])
    rpc_c, _ = _allowance_rpc(42)
    res_c = tool.run({"token": "ZUSD", "spender": "aave", "amount": "5"}, ctx(rpc=rpc_c, tokens=custom))
    assert res_c.reset_sign_request is not None
    assert res_c.sign_requests[0].tx["data"] == "0x095ea7b3" + a(AAVE) + w(0)

    # Missing rpc/account or RPC error on approve_zero_first=True token fails closed
    with pytest.raises(ModuleError) as e_ctx:
        tool.run({"token": "USDT", "spender": "aave", "amount": "10"}, ctx(rpc=None))
    assert e_ctx.value.module == "tool.approve" and e_ctx.value.code == "missing_context"

    rpc_fail, _ = _allowance_rpc(0, fail=True)
    with pytest.raises(ModuleError) as e_rpc:
        tool.run({"token": "USDT", "spender": "aave", "amount": "10"}, ctx(rpc=rpc_fail))
    assert e_rpc.value.module == "tool.approve" and e_rpc.value.code == "allowance_failed"


def test_fix24_calculated_decimal_rounding_across_all_sign_tools():
    from access_layer.tools.base import CalculatedDecimal

    def _full_rpc(method, params):
        if method == "eth_getCode":
            return "0x6000"
        data = params[0]["data"]
        if data.startswith("0xd06ca61f"):  # getAmountsOut
            n = int(data[138:202], 16)
            mids = [w(1)] * (n - 2)
            return "0x" + w(0x20) + w(n) + w(int(data[10:74], 16)) + "".join(mids) + w(10**18)
        if data.startswith("0x7ecebe00"):  # nonces(owner)
            return "0x" + w(3)
        if data.startswith("0xdd62ed3e"):  # ERC-20 allowance
            return "0x" + w(100 * 10**6)
        if data.startswith("0x927da105"):  # Permit2 allowance
            return "0x" + w(0) + w(0) + w(5)
        raise AssertionError(f"unexpected call {data}")

    c = ctx(rpc=FakeRpc(_full_rpc))

    # 1. ETH (18 decimals) hand-test value: 0.99977978155925143775 -> 0.999779781559251437 (ROUND_DOWN, never up)
    calc_eth = CalculatedDecimal("0.99977978155925143775")
    r_send_eth = TOOLS.get("send").run({"to": BOB, "amount": calc_eth, "token": "ETH"}, c)
    assert int(r_send_eth.sign_request.tx["value"], 16) == 999779781559251437
    assert r_send_eth.sign_request.display["amount"] == "0.999779781559251437"
    assert r_send_eth.sign_request.display["amount_base_units"] == "999779781559251437"

    # 2. USDC (6 decimals) across all 8 signing tools with an amount argument: 3.3333339 -> 3.333333 (3_333_333)
    calc_usdc = CalculatedDecimal("3.3333339")
    for tool_name, call_args in (
        ("send", {"to": BOB, "amount": calc_usdc, "token": "USDC"}),
        ("swap", {"from": "USDC", "to": "ETH", "amount": calc_usdc}),
        ("swap_and_send", {"from": "USDC", "to": "ETH", "amount": calc_usdc, "to_address": BOB}),
        ("approve", {"token": "USDC", "spender": "aave", "amount": calc_usdc}),
        ("permit", {"token": "USDC", "spender": "aave", "amount": calc_usdc}),
        ("transferfrom", {"token": "USDC", "from": BOB, "to": "me", "amount": calc_usdc}),
        ("approve_permit2", {"token": "USDC", "amount": calc_usdc}),
        ("sign_permit2_permit", {"token": "USDC", "spender": "uniswap", "amount": calc_usdc}),
    ):
        res = TOOLS.get(tool_name).run(call_args, c)
        disp = res.sign_request.display
        amt_key = "amount_in" if tool_name in ("swap", "swap_and_send") else "amount"
        assert disp[amt_key] == "3.333333", f"{tool_name} did not round down to 6 decimals"

    # 3. Non-calculated Decimal or str with too many decimals still fails too_many_decimals
    for raw_non_calc in (Decimal("0.9997797815592514377"), "0.99977978155925143775"):
        with pytest.raises(ModuleError) as e_eth:
            TOOLS.get("send").run({"to": BOB, "amount": raw_non_calc, "token": "ETH"}, c)
        assert e_eth.value.module == "tool.send" and e_eth.value.code == "too_many_decimals"

    for raw_usdc_non_calc in (Decimal("3.3333339"), "3.3333339"):
        with pytest.raises(ModuleError) as e_usdc:
            TOOLS.get("send").run({"to": BOB, "amount": raw_usdc_non_calc, "token": "USDC"}, c)
        assert e_usdc.value.module == "tool.send" and e_usdc.value.code == "too_many_decimals"

    # 4. Computed amount that rounds down to zero raises bad_amount (no zero transfer)
    with pytest.raises(ModuleError) as e_zero_usdc:
        TOOLS.get("send").run({"to": BOB, "amount": CalculatedDecimal("0.0000009"), "token": "USDC"}, c)
    assert e_zero_usdc.value.module == "tool.send" and e_zero_usdc.value.code == "bad_amount"

    with pytest.raises(ModuleError) as e_zero_eth:
        TOOLS.get("send").run({"to": BOB, "amount": CalculatedDecimal("0.0000000000000000009"), "token": "ETH"}, c)
    assert e_zero_eth.value.module == "tool.send" and e_zero_eth.value.code == "bad_amount"


def test_send_to_me_resolves_account_and_rejects_other_strings():
    r_eth = TOOLS.get("send").run({"to": "me", "amount": "1", "token": "ETH"}, ctx())
    assert r_eth.value == {"to": ACCOUNT, "amount": "1", "token": "ETH"}
    assert r_eth.sign_request.tx == {"to": ACCOUNT, "value": hex(10**18), "data": "0x"}
    assert r_eth.sign_request.display["recipient"] == ACCOUNT

    r_usdc = TOOLS.get("send").run({"to": " ME ", "amount": "2.5", "token": "USDC"}, ctx())
    assert r_usdc.value == {"to": ACCOUNT, "amount": "2.5", "token": "USDC"}
    assert r_usdc.sign_request.tx["to"] == USDC
    assert r_usdc.sign_request.display["recipient"] == ACCOUNT

    with pytest.raises(ModuleError) as e_no_acct:
        TOOLS.get("send").run({"to": "me", "amount": "1", "token": "ETH"}, ctx(account=None))
    assert e_no_acct.value.module == "tool.send" and e_no_acct.value.code == "missing_context"

    with pytest.raises(ModuleError) as e_other:
        TOOLS.get("send").run({"to": "Alice", "amount": "1", "token": "ETH"}, ctx())
    assert e_other.value.module == "tool.send" and e_other.value.code == "bad_address"


