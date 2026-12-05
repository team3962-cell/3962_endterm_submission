"""set_permit2_allowance and permit2_transferfrom: build, verify, summarize, and refuse.

Sign tools only BUILD unsigned requests. No keys anywhere: the accounts are Anvil test addresses.
"""
from __future__ import annotations

import time
from decimal import Decimal

import pytest

from access_layer.core import FakeRpc, ModuleError, ToolContext
from access_layer.core.abi import SELECTORS, enc_address, enc_uint
from access_layer.dag import check_dag, parse_dag
from access_layer.front.tagger import DictEntry
from access_layer.policy import Value, spend_of, summarize
from access_layer.policy.auto_approve import _AUTO_APPROVE_TOOLS
from access_layer.tools import TOOLS
from access_layer.tools.base import PERMIT2

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
BOB = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
CAROL = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"
USDC = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
SEPOLIA_USDC = "0x1c7D4B196Cb0C7B01d743Fbc6116a902379C7238"
SEPOLIA_ROUTER = "0xeE567Fe1712Faf6149d80dA1E6934E354124CfE3"


def _rpc(*, p2_amount: int = 0, p2_expiration: int = 0, erc20_to_permit2: int = 10**12, code: str = "0x6000") -> FakeRpc:
    def handler(method: str, params: list):
        if method == "eth_getCode":
            return code
        if method == "eth_call":
            data = (params[0].get("data") or "").lower()
            if data.startswith(SELECTORS["allowance(address,address,address)"]):
                assert params[0]["to"] == PERMIT2
                return "0x" + enc_uint(p2_amount) + enc_uint(p2_expiration) + enc_uint(4)
            if data.startswith(SELECTORS["allowance(address,address)"]):
                return "0x" + enc_uint(erc20_to_permit2)
        raise AssertionError(f"unexpected RPC {method}: {params}")

    return FakeRpc(handler)


def _ctx(chain_id: int = 1, **rpc_kw) -> ToolContext:
    return ToolContext(rpc=_rpc(**rpc_kw), chain_id=chain_id, account=ACCOUNT)


def _u(val: object) -> Value:
    return Value(value=val, origins=frozenset({"user"}), trusted=True)


# ---------- registration ----------


def test_registered_as_sign_tools():
    for name in ("set_permit2_allowance", "permit2_transferfrom"):
        assert TOOLS.get(name).spec.exec_class == "sign"
    # FIX48 C8: set_permit2_allowance grants an allowance and is never auto-approved;
    # permit2_transferfrom remains eligible under strict origin checks.
    assert "set_permit2_allowance" not in _AUTO_APPROVE_TOOLS
    assert "permit2_transferfrom" in _AUTO_APPROVE_TOOLS


def test_selectors_match_permit2_abi():
    assert SELECTORS["approve(address,address,uint160,uint48)"] == "0x87517c45"
    assert SELECTORS["transferFrom(address,address,uint160,address)"] == "0x36c78516"


# ---------- set_permit2_allowance ----------


def test_set_permit2_allowance_builds_permit2_approve():
    before = int(time.time())
    r = TOOLS.get("set_permit2_allowance").run({"token": "USDC", "spender": BOB, "amount": "2"}, _ctx())
    sr = r.sign_request
    assert sr.kind == "transaction" and sr.tx["to"] == PERMIT2 and sr.tx["value"] == "0x0"
    exp = sr.display["expiration"]
    assert before + 1800 <= exp <= int(time.time()) + 1800
    assert sr.tx["data"] == (
        "0x87517c45" + enc_address(USDC) + enc_address(BOB) + enc_uint(2_000_000) + enc_uint(exp)
    )
    assert sr.display["spender"] == BOB and sr.display["amount"] == "2"


def test_set_permit2_allowance_protocol_name_on_sepolia():
    r = TOOLS.get("set_permit2_allowance").run(
        {"token": "USDC", "spender": "uniswap_v2_router", "amount": "1"}, _ctx(chain_id=11155111)
    )
    sr = r.sign_request
    data = sr.tx["data"]
    assert data[10:74] == enc_address(SEPOLIA_USDC)
    assert data[74:138] == enc_address(SEPOLIA_ROUTER)
    assert sr.display["spender_label"] == "uniswap_v2_router"


@pytest.mark.parametrize(
    "args, code",
    [
        ({"token": "ETH", "spender": BOB, "amount": "1"}, "native_not_approvable"),
        ({"token": "USDC", "spender": ACCOUNT, "amount": "1"}, "bad_arguments"),
        ({"token": "USDC", "spender": BOB, "amount": str(2**160)}, "unlimited_rejected"),
        ({"token": "USDC", "spender": "aave", "amount": "1"}, "spender_not_on_chain"),
    ],
)
def test_set_permit2_allowance_refusals(args, code):
    ctx = _ctx()
    if args["spender"] == "aave":
        # Every built-in chain now has Aave (Sepolia since 30 Nov 2026), so use a chain with USDC but no spender table.
        from access_layer.core.tokens import Token, TokenList
        ctx = ToolContext(rpc=_rpc(), chain_id=17000, account=ACCOUNT,
                          tokens=TokenList([Token(symbol="USDC", chain_id=17000,
                                                  address="0x1c7D4B196Cb0C7B01d743Fbc6116a902379C7238", decimals=6)]))
    with pytest.raises(ModuleError) as e:
        TOOLS.get("set_permit2_allowance").run(args, ctx)
    assert e.value.module == "tool.set_permit2_allowance" and e.value.code == code


def test_set_permit2_allowance_verify_and_summary():
    sr = TOOLS.get("set_permit2_allowance").run({"token": "USDC", "spender": BOB, "amount": "2"}, _ctx()).sign_request
    sym, amt, rec = spend_of("set_permit2_allowance", {"token": "USDC", "spender": BOB, "amount": "2"}, sr, account=ACCOUNT)
    assert (sym, amt, rec) == ("USDC", Decimal("2"), BOB)

    s = summarize("set_permit2_allowance", {"token": _u("USDC"), "spender": _u(BOB), "amount": _u("2")}, sr)
    assert s["title"] == "Permit2 allowance: 2 USDC"
    assert BOB in "\n".join(s["lines"]) and "through Permit2" in s["authorises"]


def test_set_permit2_allowance_verify_catches_tampering():
    sr = TOOLS.get("set_permit2_allowance").run({"token": "USDC", "spender": BOB, "amount": "2"}, _ctx()).sign_request
    exp = sr.display["expiration"]
    tampered = [
        # a different spender in the calldata
        "0x87517c45" + enc_address(USDC) + enc_address(CAROL) + enc_uint(2_000_000) + enc_uint(exp),
        # a bigger amount
        "0x87517c45" + enc_address(USDC) + enc_address(BOB) + enc_uint(9_000_000) + enc_uint(exp),
        # an expiry far beyond the policy window
        "0x87517c45" + enc_address(USDC) + enc_address(BOB) + enc_uint(2_000_000) + enc_uint(exp + 2**47),
    ]
    for data in tampered:
        bad = sr.model_copy(update={"tx": {**sr.tx, "data": data}, "display": {**sr.display, "expiration": None}})
        with pytest.raises(ModuleError) as e:
            spend_of("set_permit2_allowance", {"token": "USDC", "spender": BOB, "amount": "2"}, bad, account=ACCOUNT)
        assert e.value.code in ("request_mismatch", "bad_deadline")
    # the transaction must go to Permit2, not the token
    wrong_to = sr.model_copy(update={"tx": {**sr.tx, "to": USDC}})
    with pytest.raises(ModuleError) as e:
        spend_of("set_permit2_allowance", {"token": "USDC", "spender": BOB, "amount": "2"}, wrong_to, account=ACCOUNT)
    assert e.value.code == "request_mismatch"


# ---------- permit2_transferfrom ----------


def _live_allowance(amount: int) -> dict:
    return {"p2_amount": amount, "p2_expiration": int(time.time()) + 600}


def test_permit2_transferfrom_builds_permit2_transferfrom():
    r = TOOLS.get("permit2_transferfrom").run(
        {"token": "USDC", "from": BOB, "to": "me", "amount": "0.5"}, _ctx(**_live_allowance(1_000_000))
    )
    sr = r.sign_request
    assert sr.tx["to"] == PERMIT2 and sr.tx["value"] == "0x0"
    assert sr.tx["data"] == (
        "0x36c78516" + enc_address(BOB) + enc_address(ACCOUNT) + enc_uint(500_000) + enc_address(USDC)
    )
    assert sr.display["from"] == BOB and sr.display["to"] == ACCOUNT


def test_permit2_transferfrom_refusals():
    tool = TOOLS.get("permit2_transferfrom")
    args = {"token": "USDC", "from": BOB, "to": "me", "amount": "1"}
    # Permit2 allowance too small
    with pytest.raises(ModuleError) as e:
        tool.run(args, _ctx(**_live_allowance(500_000)))
    assert e.value.code == "insufficient_allowance" and e.value.details["via"] == "permit2"
    # Permit2 allowance expired
    with pytest.raises(ModuleError) as e:
        tool.run(args, _ctx(p2_amount=10**7, p2_expiration=int(time.time()) - 5))
    assert e.value.code == "permit2_allowance_expired"
    # Owner never let Permit2 move the token
    with pytest.raises(ModuleError) as e:
        tool.run(args, _ctx(erc20_to_permit2=0, **_live_allowance(10**7)))
    assert e.value.code == "insufficient_allowance" and e.value.details["via"] == "erc20_to_permit2"
    # Pulling from yourself is a send
    with pytest.raises(ModuleError) as e:
        tool.run({**args, "from": ACCOUNT}, _ctx(**_live_allowance(10**7)))
    assert e.value.code == "bad_arguments"
    # ETH cannot move through Permit2
    with pytest.raises(ModuleError) as e:
        tool.run({**args, "token": "ETH"}, _ctx(**_live_allowance(10**7)))
    assert e.value.code == "native_not_approvable"


def test_permit2_transferfrom_verify_summary_and_tampering():
    args = {"token": "USDC", "from": BOB, "to": CAROL, "amount": "0.5"}
    sr = TOOLS.get("permit2_transferfrom").run(args, _ctx(**_live_allowance(10**7))).sign_request
    assert spend_of("permit2_transferfrom", args, sr, account=ACCOUNT) == ("USDC", Decimal("0.5"), CAROL)

    s = summarize("permit2_transferfrom", {k: _u(v) for k, v in args.items()}, sr)
    assert s["title"] == f"Pull 0.5 USDC from {BOB} through Permit2"
    assert "Permit2 allowance" in s["authorises"]

    for data in (
        "0x36c78516" + enc_address(BOB) + enc_address(BOB.replace("7", "8")) + enc_uint(500_000) + enc_address(USDC),
        "0x36c78516" + enc_address(BOB) + enc_address(CAROL) + enc_uint(5_000_000) + enc_address(USDC),
        "0x36c78516" + enc_address(BOB) + enc_address(CAROL) + enc_uint(500_000) + enc_address(BOB),
    ):
        bad = sr.model_copy(update={"tx": {**sr.tx, "data": data}, "display": {**sr.display, "to": None}})
        with pytest.raises(ModuleError) as e:
            spend_of("permit2_transferfrom", args, bad, account=ACCOUNT)
        assert e.value.code == "request_mismatch"


def test_permit2_transferfrom_to_me_charges_zero():
    args = {"token": "USDC", "from": BOB, "to": "me", "amount": "0.5"}
    sr = TOOLS.get("permit2_transferfrom").run(args, _ctx(**_live_allowance(10**7))).sign_request
    sym, amt, rec = spend_of("permit2_transferfrom", args, sr, account=ACCOUNT)
    assert sym == "USDC" and rec.lower() == ACCOUNT.lower()


# ---------- planner-side checks ----------


def _entries(origin: str = "user") -> list[DictEntry]:
    return [
        DictEntry(placeholder="<currency_1>", value="USDC", origins={"user"}),
        DictEntry(placeholder="<amount_1>", value="1", origins={"user"}),
        DictEntry(placeholder="<crypto_address_1>", value=BOB, origins={origin}),
    ]


def test_dag_accepts_both_tools():
    yaml_text = (
        "action: dag\nthought: \"x\"\nnodes:\n"
        "  - {id: n1, type: tool, call: \"set_permit2_allowance(<currency_1>, <crypto_address_1>, <amount_1>)\", parents: []}\n"
        "  - {id: n2, type: tool, call: \"permit2_transferfrom(<currency_1>, <crypto_address_1>, 'me', <amount_1>)\", parents: [n1]}\n"
    )
    check_dag(parse_dag(yaml_text), _entries())


def test_dag_accepts_document_from_and_spender():
    # The "from" of a Permit2 transfer and the spender of a Permit2 allowance may come from a document,
    # like a send's recipient (shown UNTRUSTED on the card, always needing the user's click).
    def _yaml(call: str) -> str:
        return f"action: dag\nthought: \"x\"\nnodes:\n  - {{id: n1, type: tool, call: \"{call}\", parents: []}}\n"

    check_dag(parse_dag(_yaml("permit2_transferfrom(<currency_1>, <crypto_address_1>, 'me', <amount_1>)")), _entries(origin="doc"))
    check_dag(parse_dag(_yaml("set_permit2_allowance(<currency_1>, <crypto_address_1>, <amount_1>)")), _entries(origin="doc"))


def test_planner_prompt_documents_both_tools():
    from pathlib import Path

    root = (Path(__file__).resolve().parents[2] / "source")
    prompt = (root / "prompts" / "one_model.txt").read_text(encoding="utf-8")
    assert "set_permit2_allowance(token, spender, amount) [sign]" in prompt
    assert "permit2_transferfrom(token, from, to, amount) [sign]" in prompt
    assert prompt == (root / "prompts" / "parts" / "one_head.txt").read_text(encoding="utf-8") + (
        root / "prompts" / "parts" / "one_dag_rules.txt"
    ).read_text(encoding="utf-8")
