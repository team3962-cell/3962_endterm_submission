"""Unit tests for WP6B: ABI selectors/decoder, spender table, deadline, accepted kinds,
allowance, transferfrom, revoke_allowance, approve_permit2, sign_permit2_permit,
and get_permit2_allowance (FakeRpc only, no network).
"""
from __future__ import annotations

import time
from decimal import Decimal

import pytest

from access_layer.core import FakeRpc, ModuleError, ToolContext
from access_layer.core.abi import (
    MAX_UINT160,
    MAX_UINT256,
    MAX_UINT48,
    SELECTORS,
    dec_permit2_allowance,
    dec_uint,
    enc_address,
    enc_uint,
)
from access_layer.tools import TOOLS
from access_layer.tools.base import (
    DEFAULT_SPENDERS,
    PERMIT2,
    PERMIT_DEADLINE_SECONDS,
    SUSHISWAP_V2_ROUTER,
    SWAP_DEADLINE_SECONDS,
    UNISWAP_V2_ROUTER,
    deadline,
    resolve_spender,
)

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
ALICE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
BOB = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"
USDC = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
DAI = "0x6B175474E89094C44Da98b954EedeAC495271d0F"
AAVE = "0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2"
UNIVERSAL_ROUTER = "0x3fC91A3afd70395Cd496C647d5a6CC9D4B2b7FAD"


def ctx(handler=None, **kw) -> ToolContext:
    base_kw: dict = {
        "rpc": FakeRpc(handler) if handler else None,
        "chain_id": 1,
        "account": ACCOUNT,
        "config": {"deadline_ts": 2_000_000_000, "now_ts": 1_700_000_000},
    }
    base_kw.update(kw)
    return ToolContext(**base_kw)


def _decode_addr_word(word_hex: str) -> str:
    assert len(word_hex) == 64 and word_hex[:24] == "0" * 24
    return "0x" + word_hex[24:].lower()


def _permit2_rpc(amount: int = 0, expiration: int = 0, nonce: int = 7, fail: bool = False):
    def handler(method, params):
        if fail:
            raise ModuleError("core.rpc", "rpc_error", "simulated rpc error")
        return "0x" + enc_uint(amount) + enc_uint(expiration) + enc_uint(nonce)

    return handler


def _erc20_allowance_rpc(amount: int = 0, fail: bool = False):
    def handler(method, params):
        if method == "eth_getCode":
            return "0x6000"
        if fail:
            raise ModuleError("core.rpc", "rpc_error", "simulated rpc error")
        return "0x" + enc_uint(amount)

    return handler


# ---- Selectors & ABI decoder ----

def test_abi_selectors_and_permit2_decoder():
    assert SELECTORS["transferFrom(address,address,uint256)"] == "0x23b872dd"
    assert SELECTORS["allowance(address,address,address)"] == "0x927da105"

    raw = "0x" + enc_uint(123456) + enc_uint(1_800_000_000) + enc_uint(42)
    assert dec_permit2_allowance(raw) == (123456, 1_800_000_000, 42)

    with pytest.raises(ModuleError) as e_short:
        dec_permit2_allowance("0x" + enc_uint(1))
    assert e_short.value.module == "core.abi" and e_short.value.code == "bad_return"

    with pytest.raises(ModuleError) as e_hex:
        dec_permit2_allowance("0x" + "z" * 192)
    assert e_hex.value.code == "bad_return"

    with pytest.raises(ModuleError) as e_bound:
        dec_permit2_allowance("0x" + enc_uint(MAX_UINT160 + 1) + enc_uint(1) + enc_uint(1))
    assert e_bound.value.code == "bad_return"

    with pytest.raises(ModuleError) as e_exp:
        dec_permit2_allowance("0x" + enc_uint(1) + enc_uint(MAX_UINT48 + 1) + enc_uint(1))
    assert e_exp.value.code == "bad_return"


# ---- Spender table & resolve_spender ----

def test_spender_table_and_changed_uniswap_mapping():
    assert PERMIT2 == "0x000000000022D473030F116dDEE9F6B43aC78BA3"
    assert DEFAULT_SPENDERS == {
        "aave": AAVE,
        "uniswap": UNISWAP_V2_ROUTER,
        "uniswap_v2_router": UNISWAP_V2_ROUTER,
        "sushiswap": SUSHISWAP_V2_ROUTER,
        "permit2": PERMIT2,
        "uniswap_universal_router": UNIVERSAL_ROUTER,
    }
    assert DEFAULT_SPENDERS["uniswap"] == UNISWAP_V2_ROUTER
    assert DEFAULT_SPENDERS["uniswap"] != PERMIT2


def test_resolve_spender_allow_raw_and_allow_me():
    tool = TOOLS.get("approve")
    c = ctx()

    # allow_raw=False rejects 0x addresses
    with pytest.raises(ModuleError) as e_raw:
        resolve_spender(tool, BOB, c, allow_raw=False)
    assert e_raw.value.code == "raw_spender_rejected"

    # allow_raw=True accepts 0x addresses
    assert resolve_spender(tool, BOB, c, allow_raw=True) == (BOB, BOB)

    # allow_me=True resolves 'me' (any case) to ctx.account with label "you"
    assert resolve_spender(tool, "me", c, allow_me=True) == (ACCOUNT, "you")
    assert resolve_spender(tool, "ME", c, allow_me=True) == (ACCOUNT, "you")

    # allow_me=True without account -> missing_context
    with pytest.raises(ModuleError) as e_no_acct:
        resolve_spender(tool, "me", ctx(account=None), allow_me=True)
    assert e_no_acct.value.code == "missing_context"

    # allow_me=False treats 'me' as table lookup -> unknown_spender
    with pytest.raises(ModuleError) as e_me_off:
        resolve_spender(tool, "me", c, allow_me=False)
    assert e_me_off.value.code == "unknown_spender"

    # table lookup and ctx.spenders override
    assert resolve_spender(tool, "Uniswap_Universal_Router", c) == (UNIVERSAL_ROUTER, "uniswap_universal_router")
    assert resolve_spender(tool, "uniswap", ctx(spenders={"Uniswap": BOB})) == (BOB, "uniswap")


# ---- Deadline ----

def test_deadline_default_30min_override_and_swap_10min():
    assert PERMIT_DEADLINE_SECONDS == 1800
    assert SWAP_DEADLINE_SECONDS == 600

    before = int(time.time())
    d_default = deadline(ctx(config={}))
    after = int(time.time())
    assert before + 1800 <= d_default <= after + 1800

    assert deadline(ctx(config={"deadline_ts": 1_900_000_123})) == 1_900_000_123

    # Sign tools: sign_permit2_permit & permit use 30 min; swap keeps 10 min
    before = int(time.time())
    p2 = TOOLS.get("sign_permit2_permit").run(
        {"token": "USDC", "spender": "uniswap_universal_router", "amount": 5},
        ctx(_permit2_rpc(nonce=2), config={}),
    )
    sw = TOOLS.get("swap").run(
        {"from": "USDC", "to": "ETH", "amount": 100},
        ctx(lambda m, p: "0x" + enc_uint(32) + enc_uint(2) + enc_uint(100 * 10**6) + enc_uint(10**18), config={}),
    )
    after = int(time.time())
    assert before + 1800 <= p2.sign_request.display["expiration"] <= after + 1800
    assert before + 600 <= sw.sign_request.display["deadline"] <= after + 600


# ---- Accepted kinds (table-driven across sections 3, 5, 6) ----

@pytest.mark.parametrize(
    "tool_name,arg_name,expected_accepted",
    [
        # Section 3 & 6: approve, permit
        ("approve", "token", ["currency", "output:doc_search:currency"]),
        ("approve", "spender", ["string", "crypto_address", "output:websearch:address", "output:doc_search:address", "output:check_registry"]),
        ("approve", "amount", ["amount", "number", "output:math", "output:websearch:amount", "output:doc_search:amount", "output:get_bal"]),
        ("permit", "token", ["currency", "output:doc_search:currency"]),
        ("permit", "spender", ["string", "crypto_address", "output:websearch:address", "output:doc_search:address", "output:check_registry"]),
        ("permit", "amount", ["amount", "number", "output:math", "output:websearch:amount", "output:doc_search:amount", "output:get_bal"]),
        # Section 6: send, swap, swap_and_send, get_bal, get_exchange_Rate, math
        ("send", "to", ["string", "crypto_address", "output:check_registry", "output:websearch:address", "output:doc_search:address"]),
        ("send", "amount", ["amount", "number", "output:math", "output:get_bal", "output:websearch:amount", "output:doc_search:amount"]),
        ("send", "token", ["currency", "output:doc_search:currency"]),
        ("swap", "from", ["currency", "output:doc_search:currency"]),
        ("swap", "to", ["currency", "output:doc_search:currency"]),
        ("swap", "amount", ["amount", "number", "output:math", "output:get_bal", "output:websearch:amount", "output:doc_search:amount"]),
        ("swap_and_send", "from", ["currency", "output:doc_search:currency"]),
        ("swap_and_send", "to", ["currency", "output:doc_search:currency"]),
        ("swap_and_send", "amount", ["amount", "number", "output:math", "output:get_bal", "output:websearch:amount", "output:doc_search:amount"]),
        ("swap_and_send", "to_address", ["string", "crypto_address", "output:check_registry", "output:websearch:address", "output:doc_search:address"]),
        ("get_bal", "token", ["currency", "output:doc_search:currency"]),
        ("get_exchange_Rate", "base", ["currency", "output:doc_search:currency"]),
        ("get_exchange_Rate", "quote", ["currency", "output:doc_search:currency"]),
        ("get_exchange_Rate", "amount", ["amount", "number", "output:math", "output:get_bal", "output:websearch:amount", "output:doc_search:amount"]),
        ("math", "expression", ["amount", "number", "literal", "output:get_bal", "output:get_exchange_Rate", "output:math", "output:ask_user", "output:websearch:yes_no", "output:websearch:amount", "output:doc_search:amount", "output:doc_search:yes_no", "output:allowance", "output:get_permit2_allowance", "output:get_permit2_expiry_time"]),
        # Section 5: new tools
        ("allowance", "token", ["currency", "output:doc_search:currency"]),
        ("allowance", "owner", ["string", "crypto_address", "output:check_registry", "output:websearch:address", "output:doc_search:address"]),
        ("allowance", "spender", ["string", "crypto_address", "output:check_registry", "output:websearch:address", "output:doc_search:address"]),
        ("transferfrom", "token", ["currency", "output:doc_search:currency"]),
        ("transferfrom", "from", ["crypto_address", "output:check_registry", "output:websearch:address", "output:doc_search:address"]),
        ("transferfrom", "to", ["string", "crypto_address", "output:check_registry", "output:websearch:address", "output:doc_search:address"]),
        ("transferfrom", "amount", ["amount", "number", "output:math", "output:allowance", "output:get_bal", "output:websearch:amount", "output:doc_search:amount"]),
        ("revoke_allowance", "token", ["currency", "output:doc_search:currency"]),
        ("revoke_allowance", "spender", ["string", "crypto_address", "output:check_registry", "output:websearch:address", "output:doc_search:address"]),
        ("approve_permit2", "token", ["currency", "output:doc_search:currency"]),
        ("approve_permit2", "amount", ["amount", "number", "output:math", "output:websearch:amount", "output:doc_search:amount", "output:get_bal"]),
        ("sign_permit2_permit", "token", ["currency", "output:doc_search:currency"]),
        ("sign_permit2_permit", "spender", ["string", "crypto_address", "output:websearch:address", "output:doc_search:address", "output:check_registry"]),
        ("sign_permit2_permit", "amount", ["amount", "number", "output:math", "output:websearch:amount", "output:doc_search:amount", "output:get_bal"]),
        ("get_permit2_allowance", "token", ["currency", "output:doc_search:currency"]),
        ("get_permit2_allowance", "owner", ["string", "crypto_address", "output:check_registry", "output:websearch:address", "output:doc_search:address"]),
        ("get_permit2_allowance", "spender", ["string", "crypto_address", "output:check_registry", "output:websearch:address", "output:doc_search:address"]),
        ("get_permit2_expiry_time", "token", ["currency", "output:doc_search:currency"]),
        ("get_permit2_expiry_time", "owner", ["string", "crypto_address", "output:check_registry", "output:websearch:address", "output:doc_search:address"]),
        ("get_permit2_expiry_time", "spender", ["string", "crypto_address", "output:check_registry", "output:websearch:address", "output:doc_search:address"]),
        ("get_permit2_expiry_time", "display", ["string"]),
    ],
)
def test_accepted_kinds_table(tool_name: str, arg_name: str, expected_accepted: list[str]):
    args_by_name = {a.name: a for a in TOOLS.get(tool_name).spec.args}
    assert args_by_name[arg_name].accepted == expected_accepted


def test_every_transaction_and_allowance_tool_accepts_the_same_sources_as_send():
    # Addresses, amounts and tokens may come from a contact lookup, a balance, a document or a web page
    # exactly as for send (document and web values are shown UNTRUSTED and always need the user's click).
    send = {a.name: set(a.accepted) for a in TOOLS.get("send").spec.args}
    sources = {
        "address": {k for k in send["to"] if k.startswith("output:")},
        "amount": {k for k in send["amount"] if k.startswith("output:") and k != "output:math"},
        "token": {k for k in send["token"] if k.startswith("output:")},
    }
    arg_class = {"spender": "address", "owner": "address", "from": "address", "to": "address",
                 "to_address": "address", "amount": "amount", "token": "token"}
    for tool_name in ("approve", "permit", "approve_permit2", "sign_permit2_permit", "set_permit2_allowance",
                      "revoke_allowance", "allowance", "get_permit2_allowance", "get_permit2_expiry_time",
                      "transferfrom", "permit2_transferfrom", "swap_and_send"):
        for a in TOOLS.get(tool_name).spec.args:
            cls = arg_class.get(a.name)
            if cls is None or (tool_name == "swap_and_send" and a.name in ("from", "to")):
                continue
            assert sources[cls] <= set(a.accepted), (tool_name, a.name, sorted(sources[cls] - set(a.accepted)))


# ---- allowance(token, owner, spender) ----

def test_allowance_usdc_and_dai_and_me_resolution():
    # 6-decimal USDC with 'me' owner and table spender
    c_usdc = ctx(_erc20_allowance_rpc(25_500_000))
    r_usdc = TOOLS.get("allowance").run({"token": "USDC", "owner": "me", "spender": "aave"}, c_usdc)
    assert r_usdc.value == Decimal("25.5")
    assert r_usdc.trusted is False and r_usdc.origins == {"chain"}
    assert r_usdc.meta == {
        "owner": ACCOUNT,
        "spender": AAVE,
        "spender_label": "aave",
        "token": "USDC",
        "unlimited": False,
    }
    call_to = c_usdc.rpc.calls[0][1][0]["to"]
    call_data = c_usdc.rpc.calls[0][1][0]["data"]
    assert call_to == USDC
    assert call_data == "0xdd62ed3e" + enc_address(ACCOUNT) + enc_address(AAVE)

    # 18-decimal DAI with raw owner and 'ME' spender
    c_dai = ctx(_erc20_allowance_rpc(15 * 10**17))
    r_dai = TOOLS.get("allowance").run({"token": "DAI", "owner": ALICE, "spender": "ME"}, c_dai)
    assert r_dai.value == Decimal("1.5")
    assert r_dai.meta == {
        "owner": ALICE,
        "spender": ACCOUNT,
        "spender_label": "you",
        "token": "DAI",
        "unlimited": False,
    }
    assert c_dai.rpc.calls[0][1][0]["to"] == DAI


def test_allowance_unlimited_flagged_and_exact_value_kept():
    c = ctx(_erc20_allowance_rpc(MAX_UINT256))
    r = TOOLS.get("allowance").run({"token": "USDC", "owner": "me", "spender": BOB}, c)
    assert r.value == c.tokens.from_base_units(MAX_UINT256, c.tokens.get("USDC", 1))
    assert r.meta["unlimited"] is True

    c2 = ctx(_erc20_allowance_rpc(2**255))
    assert TOOLS.get("allowance").run({"token": "DAI", "owner": "me", "spender": BOB}, c2).meta["unlimited"] is True


def test_allowance_errors():
    with pytest.raises(ModuleError) as e_eth:
        TOOLS.get("allowance").run({"token": "ETH", "owner": "me", "spender": "aave"}, ctx(_erc20_allowance_rpc(0)))
    assert e_eth.value.module == "tool.allowance" and e_eth.value.code == "native_not_approvable"

    with pytest.raises(ModuleError) as e_acct:
        TOOLS.get("allowance").run({"token": "USDC", "owner": "me", "spender": "aave"}, ctx(_erc20_allowance_rpc(0), account=None))
    assert e_acct.value.code == "missing_context"

    with pytest.raises(ModuleError) as e_owner:
        TOOLS.get("allowance").run({"token": "USDC", "owner": "aave", "spender": "aave"}, ctx(_erc20_allowance_rpc(0)))
    assert e_owner.value.code == "bad_address"

    with pytest.raises(ModuleError) as e_rpc:
        TOOLS.get("allowance").run({"token": "USDC", "owner": "me", "spender": "aave"}, ctx(_erc20_allowance_rpc(fail=True)))
    assert e_rpc.value.code == "allowance_failed"


# ---- transferfrom(token, from, to, amount) ----

def test_transferfrom_usdc_and_dai_calldata_and_display():
    # 6-decimal USDC, to='me'
    c_usdc = ctx(_erc20_allowance_rpc(50 * 10**6))
    r = TOOLS.get("transferfrom").run({"token": "USDC", "from": ALICE, "to": "me", "amount": "12.50"}, c_usdc)
    assert r.origins == set()
    sr = r.sign_request
    assert sr.kind == "transaction" and sr.tx["to"] == USDC and sr.tx["value"] == "0x0"
    d = sr.tx["data"]
    assert d[:10] == "0x23b872dd"
    assert _decode_addr_word(d[10:74]) == ALICE.lower()
    assert _decode_addr_word(d[74:138]) == ACCOUNT.lower()
    assert dec_uint("0x" + d[138:202]) == 12_500_000
    assert sr.display == {
        "action": "transferfrom",
        "token": "USDC",
        "token_address": USDC,
        "from": ALICE,
        "to": ACCOUNT,
        "amount": "12.5",
        "amount_base_units": "12500000",
    }
    assert sr.summary == f"Pull 12.5 USDC from {ALICE} to {ACCOUNT}"
    # Pre-check read allowance(ALICE, ACCOUNT)
    assert c_usdc.rpc.calls[0][1][0]["data"] == "0xdd62ed3e" + enc_address(ALICE) + enc_address(ACCOUNT)

    # 18-decimal DAI, to=BOB
    c_dai = ctx(_erc20_allowance_rpc(5 * 10**18))
    r_dai = TOOLS.get("transferfrom").run({"token": "DAI", "from": ALICE, "to": BOB, "amount": "1.25"}, c_dai)
    d_dai = r_dai.sign_request.tx["data"]
    assert r_dai.sign_request.tx["to"] == DAI
    assert _decode_addr_word(d_dai[74:138]) == BOB.lower()
    assert dec_uint("0x" + d_dai[138:202]) == 125 * 10**16


def test_transferfrom_errors():
    # Insufficient allowance reports human-unit allowance in details, not message (F15)
    with pytest.raises(ModuleError) as e_low:
        TOOLS.get("transferfrom").run(
            {"token": "USDC", "from": ALICE, "to": BOB, "amount": 10},
            ctx(_erc20_allowance_rpc(2_500_000)),
        )
    assert e_low.value.module == "tool.transferfrom" and e_low.value.code == "insufficient_allowance"
    assert e_low.value.details["allowance"] == "2.5"
    assert e_low.value.details["required"] == "10"
    assert "2.5" not in e_low.value.message
    assert ALICE.lower() not in e_low.value.message.lower()
    assert ACCOUNT.lower() not in e_low.value.message.lower()

    # from == to (case-insensitive) -> bad_arguments (M7)
    with pytest.raises(ModuleError) as e_same:
        TOOLS.get("transferfrom").run(
            {"token": "USDC", "from": ALICE, "to": ALICE.lower(), "amount": 1},
            ctx(_erc20_allowance_rpc(10**9)),
        )
    assert e_same.value.module == "tool.transferfrom" and e_same.value.code == "bad_arguments"

    # from == ctx.account (case-insensitive) -> bad_arguments
    with pytest.raises(ModuleError) as e_self:
        TOOLS.get("transferfrom").run(
            {"token": "USDC", "from": ACCOUNT.lower(), "to": BOB, "amount": 1},
            ctx(_erc20_allowance_rpc(10**9)),
        )
    assert e_self.value.code == "bad_arguments"

    # ETH rejected
    with pytest.raises(ModuleError) as e_eth:
        TOOLS.get("transferfrom").run({"token": "ETH", "from": ALICE, "to": BOB, "amount": 1}, ctx(_erc20_allowance_rpc(10**18)))
    assert e_eth.value.code == "native_not_approvable"

    # 'me' without account -> missing_context
    with pytest.raises(ModuleError) as e_acct:
        TOOLS.get("transferfrom").run(
            {"token": "USDC", "from": ALICE, "to": "me", "amount": 1},
            ctx(_erc20_allowance_rpc(10**9), account=None),
        )
    assert e_acct.value.code == "missing_context"

    # RPC failure
    with pytest.raises(ModuleError) as e_rpc:
        TOOLS.get("transferfrom").run(
            {"token": "USDC", "from": ALICE, "to": BOB, "amount": 1},
            ctx(_erc20_allowance_rpc(fail=True)),
        )
    assert e_rpc.value.code == "allowance_failed"

    # Fix 8: amount >= 2**255 base units rejected as unlimited_rejected
    q, rem = divmod(2**255, 10**6)
    exact_2_255 = f"{q}.{rem:06d}"
    with pytest.raises(ModuleError) as e_unlim:
        TOOLS.get("transferfrom").run(
            {"token": "USDC", "from": ALICE, "to": BOB, "amount": exact_2_255},
            ctx(_erc20_allowance_rpc(2**255)),
        )
    assert e_unlim.value.module == "tool.transferfrom" and e_unlim.value.code == "unlimited_rejected"


# ---- revoke_allowance(token, spender) ----

def test_revoke_allowance_builds_zero_approve_for_table_and_raw():
    r_tbl = TOOLS.get("revoke_allowance").run({"token": "USDC", "spender": "uniswap_universal_router"}, ctx())
    sr = r_tbl.sign_request
    assert r_tbl.origins == set()
    assert sr.tx == {"to": USDC, "value": "0x0", "data": "0x095ea7b3" + enc_address(UNIVERSAL_ROUTER) + enc_uint(0)}
    assert sr.display["action"] == "revoke_allowance"
    assert sr.display["amount"] == "0"
    assert sr.display["spender"] == UNIVERSAL_ROUTER
    assert sr.display["spender_label"] == "uniswap_universal_router"
    assert r_tbl.value["amount"] == "0"

    r_raw = TOOLS.get("revoke_allowance").run({"token": "DAI", "spender": BOB}, ctx())
    assert r_raw.sign_request.tx == {"to": DAI, "value": "0x0", "data": "0x095ea7b3" + enc_address(BOB) + enc_uint(0)}

    with pytest.raises(ModuleError) as e_eth:
        TOOLS.get("revoke_allowance").run({"token": "ETH", "spender": "aave"}, ctx())
    assert e_eth.value.module == "tool.revoke_allowance" and e_eth.value.code == "native_not_approvable"


# ---- approve_permit2(token, amount) ----

def test_approve_permit2_usdc_dai_and_rejections():
    r_usdc = TOOLS.get("approve_permit2").run({"token": "USDC", "amount": "42.5"}, ctx())
    assert r_usdc.origins == set()
    assert r_usdc.sign_request.tx == {
        "to": USDC,
        "value": "0x0",
        "data": "0x095ea7b3" + enc_address(PERMIT2) + enc_uint(42_500_000),
    }
    assert r_usdc.sign_request.display["spender"] == PERMIT2
    assert r_usdc.sign_request.display["spender_label"] == "permit2"
    assert r_usdc.sign_request.display["amount"] == "42.5"

    r_dai = TOOLS.get("approve_permit2").run({"token": "DAI", "amount": "2.5"}, ctx())
    assert r_dai.sign_request.tx == {
        "to": DAI,
        "value": "0x0",
        "data": "0x095ea7b3" + enc_address(PERMIT2) + enc_uint(25 * 10**17),
    }

    with pytest.raises(ModuleError) as e_eth:
        TOOLS.get("approve_permit2").run({"token": "ETH", "amount": 1}, ctx())
    assert e_eth.value.module == "tool.approve_permit2" and e_eth.value.code == "native_not_approvable"

    for amt in ("max", "unlimited", str(2**255)):
        with pytest.raises(ModuleError) as e_unlim:
            TOOLS.get("approve_permit2").run({"token": "DAI", "amount": amt}, ctx())
        assert e_unlim.value.code == "unlimited_rejected"

    with pytest.raises(ModuleError) as e_zero:
        TOOLS.get("approve_permit2").run({"token": "USDC", "amount": 0}, ctx())
    assert e_zero.value.code == "bad_amount"


# ---- sign_permit2_permit(token, spender, amount) ----

def test_sign_permit2_permit_typed_data_usdc_and_dai():
    c = ctx(_permit2_rpc(amount=0, expiration=0, nonce=9))
    r = TOOLS.get("sign_permit2_permit").run(
        {"token": "USDC", "spender": "uniswap_universal_router", "amount": "15.25"},
        c,
    )
    assert r.origins == set()
    sr = r.sign_request
    assert sr.kind == "typed_data" and sr.tx is None
    td = sr.typed_data
    assert td["domain"] == {"name": "Permit2", "chainId": 1, "verifyingContract": PERMIT2}
    assert "version" not in td["domain"]
    assert td["primaryType"] == "PermitSingle"
    assert td["types"] == {
        "EIP712Domain": [
            {"name": "name", "type": "string"},
            {"name": "chainId", "type": "uint256"},
            {"name": "verifyingContract", "type": "address"},
        ],
        "PermitDetails": [
            {"name": "token", "type": "address"},
            {"name": "amount", "type": "uint160"},
            {"name": "expiration", "type": "uint48"},
            {"name": "nonce", "type": "uint48"},
        ],
        "PermitSingle": [
            {"name": "details", "type": "PermitDetails"},
            {"name": "spender", "type": "address"},
            {"name": "sigDeadline", "type": "uint256"},
        ],
    }
    assert td["message"] == {
        "details": {
            "token": USDC,
            "amount": "15250000",
            "expiration": "2000000000",
            "nonce": "9",
        },
        "spender": UNIVERSAL_ROUTER,
        "sigDeadline": "2000000000",
    }
    assert sr.display == {
        "action": "sign_permit2_permit",
        "token": "USDC",
        "token_address": USDC,
        "owner": ACCOUNT,
        "spender": UNIVERSAL_ROUTER,
        "spender_label": "uniswap_universal_router",
        "amount": "15.25",
        "expiration": 2_000_000_000,
        "nonce": 9,
    }
    # Nonce read called Permit2 allowance(owner, token, spender)
    assert c.rpc.calls[0][1][0]["to"] == PERMIT2
    assert c.rpc.calls[0][1][0]["data"] == (
        "0x927da105" + enc_address(ACCOUNT) + enc_address(USDC) + enc_address(UNIVERSAL_ROUTER)
    )

    # 18-decimal DAI
    r_dai = TOOLS.get("sign_permit2_permit").run(
        {"token": "DAI", "spender": "uniswap", "amount": "2.5"},
        ctx(_permit2_rpc(nonce=4)),
    )
    assert r_dai.sign_request.typed_data["message"]["details"]["amount"] == str(25 * 10**17)
    assert r_dai.sign_request.typed_data["message"]["spender"] == UNISWAP_V2_ROUTER


def test_sign_permit2_permit_rejections_and_nonce_failed():
    with pytest.raises(ModuleError) as e_eth:
        TOOLS.get("sign_permit2_permit").run({"token": "ETH", "spender": "uniswap", "amount": 1}, ctx(_permit2_rpc()))
    assert e_eth.value.module == "tool.sign_permit2_permit" and e_eth.value.code == "native_not_approvable"

    # R1: raw 0x spender now accepted directly on sign_permit2_permit
    r_raw = TOOLS.get("sign_permit2_permit").run({"token": "USDC", "spender": BOB, "amount": 1}, ctx(_permit2_rpc(nonce=9)))
    assert r_raw.sign_request.typed_data["message"]["spender"] == BOB
    assert r_raw.sign_request.display["spender"] == BOB
    assert r_raw.sign_request.display["spender_label"] == BOB

    with pytest.raises(ModuleError) as e_unk:
        TOOLS.get("sign_permit2_permit").run({"token": "USDC", "spender": "compound", "amount": 1}, ctx(_permit2_rpc()))
    assert e_unk.value.module == "tool.sign_permit2_permit" and e_unk.value.code == "unknown_spender"

    with pytest.raises(ModuleError) as e_2160:
        TOOLS.get("sign_permit2_permit").run(
            {"token": "DAI", "spender": "uniswap", "amount": str((2**160) // 10**18 + 1)},
            ctx(_permit2_rpc()),
        )
    assert e_2160.value.code == "unlimited_rejected"

    # Fix 7: exact 2**160 - 1 rejected; 2**160 - 2 accepted
    q_hi, rem_hi = divmod(2**160 - 1, 10**6)
    with pytest.raises(ModuleError) as e_max160:
        TOOLS.get("sign_permit2_permit").run(
            {"token": "USDC", "spender": "uniswap", "amount": f"{q_hi}.{rem_hi:06d}"},
            ctx(_permit2_rpc()),
        )
    assert e_max160.value.module == "tool.sign_permit2_permit" and e_max160.value.code == "unlimited_rejected"

    q_ok, rem_ok = divmod(2**160 - 2, 10**6)
    r_ok = TOOLS.get("sign_permit2_permit").run(
        {"token": "USDC", "spender": "uniswap", "amount": f"{q_ok}.{rem_ok:06d}"},
        ctx(_permit2_rpc()),
    )
    assert r_ok.sign_request.typed_data["message"]["details"]["amount"] == str(2**160 - 2)

    with pytest.raises(ModuleError) as e_word:
        TOOLS.get("sign_permit2_permit").run({"token": "USDC", "spender": "uniswap", "amount": "max"}, ctx(_permit2_rpc()))
    assert e_word.value.code == "unlimited_rejected"

    with pytest.raises(ModuleError) as e_acct:
        TOOLS.get("sign_permit2_permit").run(
            {"token": "USDC", "spender": "uniswap", "amount": 1},
            ctx(_permit2_rpc(), account=None),
        )
    assert e_acct.value.code == "missing_context"

    with pytest.raises(ModuleError) as e_rpc:
        TOOLS.get("sign_permit2_permit").run(
            {"token": "USDC", "spender": "uniswap", "amount": 1},
            ctx(_permit2_rpc(fail=True)),
        )
    assert e_rpc.value.code == "nonce_failed"


# ---- get_permit2_allowance(token, owner, spender) ----

def test_get_permit2_allowance_active_and_expired_keeps_stored_amount():
    # Active (expiration > now_ts), 6-decimal USDC, owner='me', table spender
    c_ok = ctx(_permit2_rpc(amount=12_500_000, expiration=1_700_001_000, nonce=5))
    r_ok = TOOLS.get("get_permit2_allowance").run(
        {"token": "USDC", "owner": "me", "spender": "uniswap_universal_router"},
        c_ok,
    )
    assert r_ok.value == Decimal("12.5")
    assert r_ok.trusted is False and r_ok.origins == {"chain"}
    assert r_ok.meta == {
        "expiration": 1_700_001_000,
        "expired": False,
        "nonce": 5,
        "owner": ACCOUNT,
        "spender": UNIVERSAL_ROUTER,
        "spender_label": "uniswap_universal_router",
    }

    # Expired (expiration < now_ts), 18-decimal DAI -> returns stored amount, meta["expired"] is True
    c_exp = ctx(_permit2_rpc(amount=35 * 10**17, expiration=1_699_999_999, nonce=11))
    r_exp = TOOLS.get("get_permit2_allowance").run(
        {"token": "DAI", "owner": ALICE, "spender": BOB},
        c_exp,
    )
    assert r_exp.value == Decimal("3.5")
    assert r_exp.meta["expired"] is True
    assert "stored_amount" not in r_exp.meta
    assert r_exp.meta["expiration"] == 1_699_999_999
    assert r_exp.meta["nonce"] == 11

    # Boundary (expiration == now_ts) -> expired is True, stored amount still returned
    c_eq = ctx(_permit2_rpc(amount=1_000_000, expiration=1_700_000_000, nonce=1))
    r_eq = TOOLS.get("get_permit2_allowance").run({"token": "USDC", "owner": "me", "spender": "permit2"}, c_eq)
    assert r_eq.value == Decimal("1")
    assert r_eq.meta["expired"] is True
    assert "stored_amount" not in r_eq.meta


def test_get_permit2_allowance_errors():
    with pytest.raises(ModuleError) as e_eth:
        TOOLS.get("get_permit2_allowance").run({"token": "ETH", "owner": "me", "spender": "uniswap"}, ctx(_permit2_rpc()))
    assert e_eth.value.module == "tool.get_permit2_allowance" and e_eth.value.code == "native_not_approvable"

    with pytest.raises(ModuleError) as e_acct:
        TOOLS.get("get_permit2_allowance").run(
            {"token": "USDC", "owner": "me", "spender": "uniswap"},
            ctx(_permit2_rpc(), account=None),
        )
    assert e_acct.value.code == "missing_context"

    with pytest.raises(ModuleError) as e_rpc:
        TOOLS.get("get_permit2_allowance").run(
            {"token": "USDC", "owner": "me", "spender": "uniswap"},
            ctx(_permit2_rpc(fail=True)),
        )
    assert e_rpc.value.code == "allowance_failed"


# ---- get_permit2_expiry_time(token, owner, spender, display) ----

def test_get_permit2_expiry_time_and_errors():
    tool = TOOLS.get("get_permit2_expiry_time")
    assert tool.spec.exec_class == "read"
    assert tool.spec.output_trusted is False
    assert [a.name for a in tool.spec.args] == ["token", "owner", "spender", "display"]
    assert tool.spec.args[3].accepted == ["string"]

    # Active (expiration > now_ts): value is signed seconds left
    r_ok = tool.run(
        {"token": "USDC", "owner": "me", "spender": "uniswap_universal_router", "display": "no"},
        ctx(_permit2_rpc(amount=12_500_000, expiration=1_700_001_000, nonce=5)),
    )
    assert r_ok.value == 1_000
    assert isinstance(r_ok.value, int)
    assert r_ok.trusted is False and r_ok.origins == {"chain"}
    assert r_ok.meta == {
        "expiration": 1_700_001_000,
        "expired": False,
        "seconds_left": 1_000,
        "nonce": 5,
        "owner": ACCOUNT,
        "spender": UNIVERSAL_ROUTER,
        "spender_label": "uniswap_universal_router",
    }

    # Expired (expiration < now_ts), raw spender: negative value, signed seconds_left
    r_exp = tool.run(
        {"token": "DAI", "owner": ALICE, "spender": BOB, "display": "no"},
        ctx(_permit2_rpc(amount=35 * 10**17, expiration=1_699_999_500, nonce=11)),
    )
    assert r_exp.value == -500
    assert r_exp.meta["expired"] is True
    assert r_exp.meta["seconds_left"] == -500
    assert r_exp.meta["spender"] == BOB and r_exp.meta["spender_label"] == BOB

    # Boundary (expiration == now_ts): zero means expired
    r_eq = tool.run(
        {"token": "USDC", "owner": "me", "spender": "permit2", "display": "no"},
        ctx(_permit2_rpc(amount=1_000_000, expiration=1_700_000_000, nonce=1)),
    )
    assert r_eq.value == 0
    assert r_eq.meta["expired"] is True
    assert r_eq.meta["seconds_left"] == 0

    # Unset (expiration == 0): large negative number, not clamped
    r_zero = tool.run(
        {"token": "USDC", "owner": "me", "spender": "aave", "display": "no"},
        ctx(_permit2_rpc(amount=0, expiration=0, nonce=0)),
    )
    assert r_zero.value == -1_700_000_000
    assert r_zero.meta["expired"] is True
    assert r_zero.meta["seconds_left"] == -1_700_000_000

    # Errors
    with pytest.raises(ModuleError) as e_eth:
        tool.run({"token": "ETH", "owner": "me", "spender": "uniswap", "display": "no"}, ctx(_permit2_rpc()))
    assert e_eth.value.module == "tool.get_permit2_expiry_time" and e_eth.value.code == "native_not_approvable"

    with pytest.raises(ModuleError) as e_acct:
        tool.run(
            {"token": "USDC", "owner": "me", "spender": "uniswap", "display": "no"},
            ctx(_permit2_rpc(), account=None),
        )
    assert e_acct.value.module == "tool.get_permit2_expiry_time" and e_acct.value.code == "missing_context"

    with pytest.raises(ModuleError) as e_rpc:
        tool.run(
            {"token": "USDC", "owner": "me", "spender": "uniswap", "display": "no"},
            ctx(_permit2_rpc(fail=True)),
        )
    assert e_rpc.value.module == "tool.get_permit2_expiry_time" and e_rpc.value.code == "allowance_failed"

    with pytest.raises(ModuleError) as e_missing:
        tool.run({"token": "USDC", "owner": "me", "spender": "uniswap"}, ctx(_permit2_rpc()))
    assert e_missing.value.code == "bad_arguments"


def test_fix5a_expiry_time_display_yes_returns_marker():
    tool = TOOLS.get("get_permit2_expiry_time")
    base = {"token": "USDC", "owner": "me", "spender": "uniswap"}

    r_pos = tool.run({**base, "display": "yes"}, ctx(_permit2_rpc(expiration=1_700_000_000 + 259_200)))
    assert r_pos.value == "<:days_until:259200>"
    assert r_pos.trusted is False and r_pos.origins == {"chain"}
    assert r_pos.meta["seconds_left"] == 259_200 and r_pos.meta["expired"] is False

    r_neg = tool.run({**base, "display": "yes"}, ctx(_permit2_rpc(expiration=1_700_000_000 - 45)))
    assert r_neg.value == "<:days_until:-45>"
    assert r_neg.meta["seconds_left"] == -45 and r_neg.meta["expired"] is True

    r_zero = tool.run({**base, "display": "yes"}, ctx(_permit2_rpc(expiration=0)))
    assert r_zero.value == "<:days_until:-1700000000>"

    # Same value as display 'no', only the form differs
    r_no = tool.run({**base, "display": "no"}, ctx(_permit2_rpc(expiration=1_700_000_000 - 45)))
    assert r_no.value == -45

    # Never-expiring uint48 (MAX_UINT48) fits inside the 15-digit marker
    big_yes = tool.run({**base, "display": "yes"}, ctx(_permit2_rpc(expiration=2**48 - 1)))
    assert big_yes.value == "<:days_until:281473276710655>"
    assert big_yes.meta["seconds_left"] == 2**48 - 1 - 1_700_000_000 and big_yes.meta["expired"] is False
    big_no = tool.run({**base, "display": "no"}, ctx(_permit2_rpc(expiration=2**48 - 1)))
    assert big_no.value == 2**48 - 1 - 1_700_000_000


def test_fix17_never_expiring_allowance_and_range():
    tool = TOOLS.get("get_permit2_expiry_time")
    base = {"token": "USDC", "owner": "me", "spender": "uniswap"}

    # MAX_UINT48 (15-digit seconds_left) works with display='yes'
    max_exp = 2**48 - 1
    r_max = tool.run({**base, "display": "yes"}, ctx(_permit2_rpc(expiration=max_exp)))
    assert r_max.value == f"<:days_until:{max_exp - 1_700_000_000}>"
    assert len(str(max_exp - 1_700_000_000)) == 15
    assert r_max.meta["expiration"] == max_exp
    assert r_max.meta["expired"] is False

    # Normal 30-day expiry still works
    thirty_days = 30 * 86_400
    r_30d = tool.run({**base, "display": "yes"}, ctx(_permit2_rpc(expiration=1_700_000_000 + thirty_days)))
    assert r_30d.value == f"<:days_until:{thirty_days}>"
    assert r_30d.meta["seconds_left"] == thirty_days and r_30d.meta["expired"] is False

    # Extreme now_ts pushing left beyond 15 digits still fails closed with expiry_out_of_range
    with pytest.raises(ModuleError) as e_over:
        tool.run({**base, "display": "yes"}, ctx(_permit2_rpc(expiration=max_exp), config={"now_ts": -(10**15)}))
    assert e_over.value.module == "tool.get_permit2_expiry_time" and e_over.value.code == "expiry_out_of_range"


@pytest.mark.parametrize("bad", ["", "YES", "No", "true", "maybe", " no", None, True, 1])
def test_fix5a_expiry_time_bad_display(bad):
    tool = TOOLS.get("get_permit2_expiry_time")
    with pytest.raises(ModuleError) as exc:
        tool.run({"token": "USDC", "owner": "me", "spender": "uniswap", "display": bad}, ctx(_permit2_rpc()))
    assert exc.value.module == "tool.get_permit2_expiry_time" and exc.value.code == "bad_display"


def test_fix7a_approve_permit2_usdt_resets_when_existing_allowance_nonzero():
    tool = TOOLS.get("approve_permit2")
    usdt = "0xdAC17F958D2ee523a2206206994597C13D831ec7"

    # Existing allowance > 0 -> two requests in order (0 first, then new amount)
    rpc_nz = FakeRpc(_erc20_allowance_rpc(5_000_000))
    res = tool.run({"token": "USDT", "amount": "25"}, ctx(rpc=rpc_nz))
    assert len(res.sign_requests) == 2
    reset_sr, main_sr = res.sign_requests
    assert reset_sr is res.reset_sign_request
    assert main_sr is res.sign_request
    assert reset_sr.tx["to"].lower() == usdt.lower()
    assert reset_sr.tx["data"] == "0x095ea7b3" + PERMIT2[2:].lower().rjust(64, "0") + enc_uint(0)
    assert reset_sr.display["action"] == "revoke_allowance"
    assert reset_sr.display["amount"] == "0"
    assert main_sr.tx["data"] == "0x095ea7b3" + PERMIT2[2:].lower().rjust(64, "0") + enc_uint(25_000_000)
    eth_calls = [c for c in rpc_nz.calls if c[0] == "eth_call"]
    assert len(eth_calls) == 1 and eth_calls[0][1][0]["to"].lower() == usdt.lower()

    # Existing allowance == 0 -> single request
    res_zero = tool.run({"token": "USDT", "amount": "25"}, ctx(_erc20_allowance_rpc(0)))
    assert res_zero.reset_sign_request is None
    assert len(res_zero.sign_requests) == 1

    # Non-approve_zero_first token (USDC) makes no extra allowance RPC call
    res_usdc = tool.run(
        {"token": "USDC", "amount": "25"},
        ctx(lambda m, p: "0x6000" if m == "eth_getCode" else (_ for _ in ()).throw(AssertionError(m))),
    )
    assert res_usdc.reset_sign_request is None
    assert len(res_usdc.sign_requests) == 1


def test_fix16_sign_permit2_permit_display_includes_nonce():
    res = TOOLS.get("sign_permit2_permit").run(
        {"token": "USDC", "spender": "uniswap", "amount": "10"},
        ctx(_permit2_rpc(nonce=42)),
    )
    sr = res.sign_request
    assert sr.display["nonce"] == 42
    assert isinstance(sr.display["nonce"], int)
    assert sr.typed_data["message"]["details"]["nonce"] == "42"


def test_new05_approval_requires_contract_code_on_token_and_permit2():
    def _code_rpc(codes: dict[str, str]):
        def handler(method: str, params: list[Any]) -> Any:
            if method == "eth_getCode":
                return codes.get(str(params[0]).lower(), "0x")
            if method == "eth_call":
                return "0x" + enc_uint(0)
            raise AssertionError(f"unexpected RPC method {method}")

        return handler

    # 1. approve refuses empty token code ("0x" and "0x0")
    for empty_code in ("0x", "0x0"):
        with pytest.raises(ModuleError) as e_app:
            TOOLS.get("approve").run(
                {"token": "USDC", "spender": "uniswap", "amount": "10"},
                ctx(_code_rpc({USDC.lower(): empty_code, UNISWAP_V2_ROUTER.lower(): "0x6000"})),
            )
        assert e_app.value.module == "tool.approve"
        assert e_app.value.code == "no_contract_code"

    # 2. approve allows EOA spender (empty code at spender, non-empty code at token)
    res_eoa = TOOLS.get("approve").run(
        {"token": "USDC", "spender": BOB, "amount": "10"},
        ctx(_code_rpc({USDC.lower(): "0x6000", BOB.lower(): "0x"})),
    )
    assert res_eoa.sign_request.display["spender"].lower() == BOB.lower()

    # 3. revoke_allowance refuses empty token code, allows EOA spender
    with pytest.raises(ModuleError) as e_rev:
        TOOLS.get("revoke_allowance").run(
            {"token": "USDC", "spender": "uniswap"},
            ctx(_code_rpc({USDC.lower(): "0x"})),
        )
    assert e_rev.value.module == "tool.revoke_allowance" and e_rev.value.code == "no_contract_code"

    res_rev_eoa = TOOLS.get("revoke_allowance").run(
        {"token": "USDC", "spender": BOB},
        ctx(_code_rpc({USDC.lower(): "0x6000", BOB.lower(): "0x"})),
    )
    assert res_rev_eoa.sign_request.display["amount"] == "0"

    # 4. approve_permit2 refuses empty token code OR empty PERMIT2 code
    with pytest.raises(ModuleError) as e_p2_tok:
        TOOLS.get("approve_permit2").run(
            {"token": "USDC", "amount": "10"},
            ctx(_code_rpc({USDC.lower(): "0x", PERMIT2.lower(): "0x6000"})),
        )
    assert e_p2_tok.value.module == "tool.approve_permit2" and e_p2_tok.value.code == "no_contract_code"

    with pytest.raises(ModuleError) as e_p2_p2:
        TOOLS.get("approve_permit2").run(
            {"token": "USDC", "amount": "10"},
            ctx(_code_rpc({USDC.lower(): "0x6000", PERMIT2.lower(): "0x"})),
        )
    assert e_p2_p2.value.module == "tool.approve_permit2" and e_p2_p2.value.code == "no_contract_code"


