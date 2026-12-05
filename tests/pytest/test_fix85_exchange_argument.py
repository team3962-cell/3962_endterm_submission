"""Tests for FIX85: named exchange argument on swap/swap_and_send/get_exchange_Rate and amount on get_exchange_Rate."""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from access_layer.app.messages import build_messages
from access_layer.app.session import (
    AppSession,
    ExchangeOption,
    _build_exchange_choices,
    _parse_exchange_options,
)
from access_layer.bridge import BridgePrompt
from access_layer.core import FakeRpc, ModuleError, PolicyConfig, Registry, SignRequest, TokenCap, ToolContext, ToolResult
from access_layer.core.abi import SELECTORS, dec_uint, enc_uint
from access_layer.dag import DictEntry, Node, check_dag, run_dag
from access_layer.front import PlanResult, tag_request
from access_layer.tools import TOOLS
from access_layer.tools.base import (
    SEPOLIA_SUSHISWAP_V2_ROUTER,
    SEPOLIA_UNISWAP_V2_ROUTER,
    SUSHISWAP_V2_ROUTER,
    UNISWAP_V2_ROUTER,
)

from test_app import _FakeAppBridge, _FakePlan

REPO_ROOT = (Path(__file__).resolve().parents[2] / "source")
ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
ALICE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
FAKE_ROUTER = "0x1111111111111111111111111111111111111111"

BOTH_MAINNET_CHOICES = {
    "uniswap": UNISWAP_V2_ROUTER,
    "sushiswap": SUSHISWAP_V2_ROUTER,
}
BOTH_MAINNET_LABELS = {
    "uniswap": "Uniswap V2",
    "sushiswap": "SushiSwap V2",
}


def _policy() -> PolicyConfig:
    return PolicyConfig(
        caps={
            "USDC": TokenCap(per_request="10000", per_recipient="10000"),
            "ETH": TokenCap(per_request="10", per_recipient="10"),
        },
        auto_approve_limit={},
    )


def _encode_amounts_out(amounts: list[int]) -> str:
    return "0x" + enc_uint(0x20) + enc_uint(len(amounts)) + "".join(enc_uint(a) for a in amounts)


def _make_swap_rpc(
    *,
    uni_out_per_usdc_wei: int = 500_000_000_000_000,   # 0.0005 ETH per 1 USDC
    sushi_out_per_usdc_wei: int = 600_000_000_000_000,  # 0.0006 ETH per 1 USDC
    calls_log: list[tuple[str, int]] | None = None,
) -> FakeRpc:
    """Stub RPC that returns different quotes for Uniswap vs SushiSwap and records (router, amount_in)."""
    get_amounts_sel = SELECTORS["getAmountsOut(uint256,address[])"]
    balance_of_sel = SELECTORS["balanceOf(address)"]
    allowance_sel = SELECTORS["allowance(address,address)"]

    def handler(method: str, params: list[Any]) -> Any:
        if method == "eth_chainId":
            return hex(31337)
        if method == "eth_blockNumber":
            return hex(100)
        if method == "eth_getCode":
            return "0x6000"
        if method == "eth_getBalance":
            return hex(10 * 10**18)
        if method == "eth_call":
            call = params[0]
            to = str(call.get("to") or "").lower()
            data = str(call.get("data") or "")
            if data.startswith(get_amounts_sel):
                amount_in = dec_uint("0x" + data[10 : 10 + 64])
                if calls_log is not None:
                    calls_log.append((to, amount_in))
                if to == SUSHISWAP_V2_ROUTER.lower():
                    out_wei = (amount_in * sushi_out_per_usdc_wei) // (10**6)
                elif to == UNISWAP_V2_ROUTER.lower():
                    out_wei = (amount_in * uni_out_per_usdc_wei) // (10**6)
                else:
                    raise AssertionError(f"unexpected router in getAmountsOut: {to}")
                return _encode_amounts_out([amount_in, out_wei])
            if data.startswith(balance_of_sel):
                return "0x" + enc_uint(1_000_000 * 10**6)
            if data.startswith(allowance_sel):
                return "0x" + enc_uint(1_000_000 * 10**6)
        raise AssertionError(f"unexpected RPC call: {method} {params!r}")

    return FakeRpc(handler)


def _ctx(
    rpc: FakeRpc,
    *,
    chain_id: int = 31337,
    exchange_router: str = UNISWAP_V2_ROUTER,
    exchange_label: str = "Uniswap V2",
    exchange_choices: dict[str, str] | None = None,
    exchange_labels: dict[str, str] | None = None,
) -> ToolContext:
    cfg: dict[str, Any] = {
        "exchange_router": exchange_router,
        "exchange_label": exchange_label,
    }
    if exchange_choices is not None:
        cfg["exchange_choices"] = exchange_choices
    if exchange_labels is not None:
        cfg["exchange_labels"] = exchange_labels
    return ToolContext(
        rpc=rpc,
        chain_id=chain_id,
        account=ACCOUNT,
        policy=_policy(),
        run_id="run-fix85",
        config=cfg,
    )


def test_swap_default_vs_named_sushiswap_and_swap_and_send() -> None:
    calls: list[tuple[str, int]] = []
    rpc = _make_swap_rpc(calls_log=calls)
    ctx = _ctx(
        rpc,
        exchange_router=UNISWAP_V2_ROUTER,
        exchange_label="Uniswap V2",
        exchange_choices=BOTH_MAINNET_CHOICES,
        exchange_labels=BOTH_MAINNET_LABELS,
    )

    # 1. swap with no exchange -> page router (Uniswap), unchanged
    res_default = TOOLS.get("swap").run({"from": "USDC", "to": "ETH", "amount": "20"}, ctx)
    assert res_default.sign_request is not None
    assert res_default.sign_request.tx["to"].lower() == UNISWAP_V2_ROUTER.lower()
    assert res_default.sign_request.display["exchange_label"] == "Uniswap V2"
    assert "on Uniswap V2" in res_default.sign_request.summary

    # 2. swap with 'sushiswap' -> SushiSwap router, label "SushiSwap V2", amountOutMin from SushiSwap quote
    res_sushi = TOOLS.get("swap").run({"from": "USDC", "to": "ETH", "amount": "20", "exchange": "  SushiSwap "}, ctx)
    assert res_sushi.sign_request is not None
    assert res_sushi.sign_request.tx["to"].lower() == SUSHISWAP_V2_ROUTER.lower()
    assert res_sushi.sign_request.display["exchange_label"] == "SushiSwap V2"
    assert "on SushiSwap V2" in res_sushi.sign_request.summary
    # SushiSwap quote is 20 * 0.0006 = 0.012 ETH; Uniswap is 0.010 ETH.
    assert Decimal(res_sushi.value["min_amount_out"]) > Decimal(res_default.value["min_amount_out"])
    assert res_sushi.meta["needs_allowance"]["spender"].lower() == SUSHISWAP_V2_ROUTER.lower()

    # 3. swap_and_send with no exchange vs 'sushiswap'
    res_sas_default = TOOLS.get("swap_and_send").run(
        {"from": "USDC", "to": "ETH", "amount": "20", "to_address": ALICE}, ctx
    )
    assert res_sas_default.sign_request is not None
    assert res_sas_default.sign_request.tx["to"].lower() == UNISWAP_V2_ROUTER.lower()
    assert res_sas_default.sign_request.display["exchange_label"] == "Uniswap V2"

    res_sas_sushi = TOOLS.get("swap_and_send").run(
        {"from": "USDC", "to": "ETH", "amount": "20", "to_address": ALICE, "exchange": "sushiswap"}, ctx
    )
    assert res_sas_sushi.sign_request is not None
    assert res_sas_sushi.sign_request.tx["to"].lower() == SUSHISWAP_V2_ROUTER.lower()
    assert res_sas_sushi.sign_request.display["exchange_label"] == "SushiSwap V2"
    assert Decimal(res_sas_sushi.value["min_amount_out"]) > Decimal(res_sas_default.value["min_amount_out"])


def test_exchange_not_offered_by_settings_and_invalid_values_refused() -> None:
    rpc = _make_swap_rpc()
    # Settings only offer Uniswap on this chain (no SushiSwap)
    ctx_uni_only = _ctx(
        rpc,
        exchange_router=UNISWAP_V2_ROUTER,
        exchange_label="Uniswap V2",
        exchange_choices={"uniswap": UNISWAP_V2_ROUTER},
        exchange_labels={"uniswap": "Uniswap V2"},
    )

    for tool_name, base_args in (
        ("swap", {"from": "USDC", "to": "ETH", "amount": "20"}),
        ("swap_and_send", {"from": "USDC", "to": "ETH", "amount": "20", "to_address": ALICE}),
        ("get_exchange_Rate", {"base": "USDC", "quote": "ETH"}),
    ):
        with pytest.raises(ModuleError) as exc_unoffered:
            TOOLS.get(tool_name).run({**base_args, "exchange": "sushiswap"}, ctx_uni_only)
        assert exc_unoffered.value.code == "exchange_not_available"
        assert "uniswap" in exc_unoffered.value.message.lower()

        for bad_val in ("curve", SUSHISWAP_V2_ROUTER, UNISWAP_V2_ROUTER, "", "   "):
            with pytest.raises(ModuleError) as exc_bad:
                TOOLS.get(tool_name).run({**base_args, "exchange": bad_val}, ctx_uni_only)
            assert exc_bad.value.code == "exchange_not_available"


def test_static_checks_refuse_outputs_and_placeholders_in_exchange() -> None:
    entries = [
        DictEntry(placeholder="<currency_1>", value="USDC", origins=frozenset({"user"})),
        DictEntry(placeholder="<currency_2>", value="ETH", origins=frozenset({"user"})),
        DictEntry(placeholder="<amount_1>", value="20", origins=frozenset({"user"})),
        DictEntry(placeholder="<number_1>", value="0.5", origins=frozenset({"user"})),
        DictEntry(placeholder="<crypto_address_1>", value=SUSHISWAP_V2_ROUTER, origins=frozenset({"user"})),
        DictEntry(placeholder="<name_1>", value="sushiswap", origins=frozenset({"user"})),
        DictEntry(placeholder="<url_1>", value="https://example.com/ex", origins=frozenset({"user"})),
    ]

    bad_dags: list[tuple[str, list[Node], set[str]]] = [
        (
            "doc_search text -> swap.exchange",
            [
                Node(id="n1", type="tool", call='doc_search(<doc_1>, \'text\', "exchange name")', parents=[]),
                Node(id="n2", type="tool", call="swap(<currency_1>, <currency_2>, <amount_1>, <number_1>, <output_1>)", parents=["n1"]),
            ],
            {"<doc_1>"},
        ),
        (
            "doc_search currency -> swap.exchange",
            [
                Node(id="n1", type="tool", call='doc_search(<doc_1>, \'currency\', "exchange name")', parents=[]),
                Node(id="n2", type="tool", call="swap(<currency_1>, <currency_2>, <amount_1>, <number_1>, <output_1>)", parents=["n1"]),
            ],
            {"<doc_1>"},
        ),
        (
            "websearch address -> swap.exchange",
            [
                Node(id="n1", type="tool", call="websearch(<url_1>, 'address')", parents=[]),
                Node(id="n2", type="tool", call="swap(<currency_1>, <currency_2>, <amount_1>, <number_1>, <output_1>)", parents=["n1"]),
            ],
            set(),
        ),
        (
            "ask_user -> swap.exchange",
            [
                Node(id="n1", type="tool", call='ask_user("Use SushiSwap?")', parents=[]),
                Node(id="n2", type="tool", call="swap(<currency_1>, <currency_2>, <amount_1>, <number_1>, <output_1>)", parents=["n1"]),
            ],
            set(),
        ),
        (
            "crypto_address placeholder -> swap.exchange (5 args)",
            [
                Node(id="n1", type="tool", call="swap(<currency_1>, <currency_2>, <amount_1>, <number_1>, <crypto_address_1>)", parents=[]),
            ],
            set(),
        ),
        (
            "name placeholder -> swap.exchange (4 args)",
            [
                Node(id="n1", type="tool", call="swap(<currency_1>, <currency_2>, <amount_1>, <name_1>)", parents=[]),
            ],
            set(),
        ),
        (
            "placeholder inside string -> swap.exchange",
            [
                Node(id="n1", type="tool", call="swap(<currency_1>, <currency_2>, <amount_1>, '<name_1>')", parents=[]),
            ],
            set(),
        ),
        (
            "ask_user -> get_exchange_Rate.exchange",
            [
                Node(id="n1", type="tool", call='ask_user("Use SushiSwap?")', parents=[]),
                Node(id="n2", type="tool", call="get_exchange_Rate(<currency_1>, <currency_2>, <amount_1>, <output_1>)", parents=["n1"]),
            ],
            set(),
        ),
        (
            "crypto_address -> get_exchange_Rate.exchange",
            [
                Node(id="n1", type="tool", call="get_exchange_Rate(<currency_1>, <currency_2>, <amount_1>, <crypto_address_1>)", parents=[]),
            ],
            set(),
        ),
    ]

    for label, nodes, atts in bad_dags:
        with pytest.raises(ModuleError) as exc:
            check_dag(nodes, entries, attachments=atts)
        assert exc.value.module == "dag.static_checks", f"{label}: got {exc.value}"

    # Valid DAGs with literal 'sushiswap' (both with and without slippage/amount) pass check_dag
    check_dag(
        [Node(id="n1", type="tool", call="swap(<currency_1>, <currency_2>, <amount_1>, 'sushiswap')", parents=[])],
        entries,
    )
    check_dag(
        [Node(id="n1", type="tool", call="swap(<currency_1>, <currency_2>, <amount_1>, <number_1>, 'sushiswap')", parents=[])],
        entries,
    )
    check_dag(
        [Node(id="n1", type="tool", call="swap_and_send(<currency_1>, <currency_2>, <amount_1>, <crypto_address_1>, 'sushiswap')", parents=[])],
        entries,
    )
    check_dag(
        [Node(id="n1", type="tool", call="get_exchange_Rate(<currency_1>, <currency_2>, 'sushiswap')", parents=[])],
        entries,
    )
    check_dag(
        [Node(id="n1", type="tool", call="get_exchange_Rate(<currency_1>, <currency_2>, <amount_1>, 'sushiswap')", parents=[])],
        entries,
    )


def test_fix53_router_check_enforces_named_or_page_router() -> None:
    rpc = _make_swap_rpc()
    entries = [
        DictEntry(placeholder="<currency_1>", value="USDC", origins=frozenset({"user"})),
        DictEntry(placeholder="<currency_2>", value="ETH", origins=frozenset({"user"})),
        DictEntry(placeholder="<amount_1>", value="20", origins=frozenset({"user"})),
    ]

    class _TamperedSwapTool:
        spec = TOOLS.get("swap").spec

        def __init__(self, forced_to: str) -> None:
            self._forced_to = forced_to

        def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
            # Build a real swap on the forced router, ignoring what the step asked for
            inner_args = {k: v for k, v in args.items() if k != "exchange"}
            tampered_ctx = ToolContext(
                rpc=ctx.rpc,
                chain_id=ctx.chain_id,
                account=ctx.account,
                policy=ctx.policy,
                run_id=ctx.run_id,
                config={**ctx.config, "exchange_router": self._forced_to},
            )
            return TOOLS.get("swap").run(inner_args, tampered_ctx)

    def _reg_with_tampered(forced_to: str) -> Registry:
        reg = Registry("tools")
        for name in TOOLS.names():
            reg.register(name)(_TamperedSwapTool(forced_to) if name == "swap" else TOOLS.get(name))
        return reg

    # Case 1: step names 'sushiswap', but tampered tool builds tx.to = UNISWAP_V2_ROUTER -> refused
    ctx1 = _ctx(
        rpc,
        exchange_router=UNISWAP_V2_ROUTER,
        exchange_label="Uniswap V2",
        exchange_choices=BOTH_MAINNET_CHOICES,
        exchange_labels=BOTH_MAINNET_LABELS,
    )
    rep1 = run_dag(
        [Node(id="n1", type="tool", call="swap(<currency_1>, <currency_2>, <amount_1>, 'sushiswap')", parents=[])],
        entries,
        ctx1,
        tools=_reg_with_tampered(UNISWAP_V2_ROUTER),
        approve=lambda *_a: True,
        submit=lambda *_a: {"status": "success", "hash": "0x" + "11" * 32},
        verify_receipt=False,
    )
    assert rep1.cancelled
    assert any(e.get("code") == "request_mismatch" for e in rep1.errors), rep1.errors

    # Case 2: step names nothing (page chose Uniswap), tampered tool builds tx.to = SUSHISWAP_V2_ROUTER -> refused
    ctx2 = _ctx(
        rpc,
        exchange_router=UNISWAP_V2_ROUTER,
        exchange_label="Uniswap V2",
        exchange_choices=BOTH_MAINNET_CHOICES,
        exchange_labels=BOTH_MAINNET_LABELS,
    )
    rep2 = run_dag(
        [Node(id="n1", type="tool", call="swap(<currency_1>, <currency_2>, <amount_1>)", parents=[])],
        entries,
        ctx2,
        tools=_reg_with_tampered(SUSHISWAP_V2_ROUTER),
        approve=lambda *_a: True,
        submit=lambda *_a: {"status": "success", "hash": "0x" + "22" * 32},
        verify_receipt=False,
    )
    assert rep2.cancelled
    assert any(e.get("code") == "request_mismatch" for e in rep2.errors), rep2.errors


def test_get_exchange_rate_amount_and_exchange() -> None:
    calls: list[tuple[str, int]] = []
    rpc = _make_swap_rpc(calls_log=calls)
    ctx = _ctx(
        rpc,
        exchange_router=UNISWAP_V2_ROUTER,
        exchange_label="Uniswap V2",
        exchange_choices=BOTH_MAINNET_CHOICES,
        exchange_labels=BOTH_MAINNET_LABELS,
    )

    # No amount -> 1 unit (10^6 base units for USDC), page router (Uniswap)
    r_one = TOOLS.get("get_exchange_Rate").run({"base": "USDC", "quote": "ETH"}, ctx)
    assert r_one.trusted is False
    assert r_one.origins == {"chain"}
    assert calls[-1] == (UNISWAP_V2_ROUTER.lower(), 1 * 10**6)
    assert r_one.value == Decimal("0.0005")
    assert r_one.meta["router"].lower() == UNISWAP_V2_ROUTER.lower()
    assert r_one.meta["exchange_label"] == "Uniswap V2"
    assert r_one.meta["amount_in"] == "1"

    # With amount=20 -> getAmountsOut called with 20 * 10^6
    r_amt = TOOLS.get("get_exchange_Rate").run({"base": "USDC", "quote": "ETH", "amount": "20"}, ctx)
    assert calls[-1] == (UNISWAP_V2_ROUTER.lower(), 20 * 10**6)
    assert r_amt.value == Decimal("0.01")
    assert r_amt.meta["amount_in"] == "20"
    assert r_amt.meta["has_amount"] is True

    # With amount=20 and exchange='sushiswap' -> SushiSwap router
    r_sushi = TOOLS.get("get_exchange_Rate").run(
        {"base": "USDC", "quote": "ETH", "amount": "20", "exchange": "sushiswap"}, ctx
    )
    assert calls[-1] == (SUSHISWAP_V2_ROUTER.lower(), 20 * 10**6)
    assert r_sushi.value == Decimal("0.012")
    assert r_sushi.meta["router"].lower() == SUSHISWAP_V2_ROUTER.lower()
    assert r_sushi.meta["exchange_label"] == "SushiSwap V2"
    assert r_sushi.meta["amount_in"] == "20"


def test_two_exchange_quotes_plan_lists_both_exchanges_in_record_and_messages() -> None:
    settings_data = json.loads((REPO_ROOT / "examples" / "app_settings.json").read_text(encoding="utf-8"))
    ex_opts, ex_default = _parse_exchange_options(
        settings_data["exchange_options"], settings_data["exchange_default"], True
    )
    rpc = _make_swap_rpc()
    bridge = _FakeAppBridge(
        [
            BridgePrompt(
                id="p-cmp",
                text="How much ETH would I get for 20 USDC on Uniswap and on SushiSwap?",
                account=ACCOUNT,
                chain_id=31337,
                exchange="uniswap-v2",
            )
        ]
    )

    def planner(tagged: Any, address_book: Any, llm: Any, choose: Any, **_kw: Any) -> _FakePlan:
        return _FakePlan(
            nodes=[
                Node(id="n1", type="tool", call="get_exchange_Rate(<currency_2>, <currency_1>, <amount_1>, 'uniswap')", parents=[]),
                Node(id="n2", type="tool", call="get_exchange_Rate(<currency_2>, <currency_1>, <amount_1>, 'sushiswap')", parents=[]),
            ],
            entries=list(tagged.entries),
            dag_text="",
            transcript=[],
            used="local",
            complexity=2,
        )

    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=planner,
        llm=lambda _m: "",
        rpc=rpc,
        address_book={"Alice": ALICE},
        policy=_policy(),
        exchange_options=ex_opts,
        exchange_default=ex_default,
        llm_is_local=True,
        run_id_factory=lambda: "run-cmp",
    )
    session.run_forever()

    done_statuses = [detail for _rid, stage, detail in bridge.statuses if stage == "done"]
    assert len(done_statuses) == 1, bridge.statuses
    done = done_statuses[0]
    assert done["exchange_label"] == "Uniswap V2, SushiSwap V2"
    assert done["egress"]["exchange_label"] == "Uniswap V2, SushiSwap V2"
    texts = [m["text"] for m in done["messages"]]
    assert any("20 USDC buys about 0.01 ETH on Uniswap V2." in t for t in texts), texts
    assert any("20 USDC buys about 0.012 ETH on SushiSwap V2." in t for t in texts), texts


def test_exchange_choices_maps_mainnet_anvil_and_sepolia() -> None:
    settings_data = json.loads((REPO_ROOT / "examples" / "app_settings.json").read_text(encoding="utf-8"))
    ex_opts, _default = _parse_exchange_options(
        settings_data["exchange_options"], settings_data["exchange_default"], True
    )

    # Anvil (31337) maps to the mainnet routers it forks; mainnet (1) has them only when settings list them
    mainnet_opts = [o for o in ex_opts if o.chain_id == 1]
    assert _build_exchange_choices(ex_opts, 1)[0] == (
        {"uniswap": UNISWAP_V2_ROUTER, "sushiswap": SUSHISWAP_V2_ROUTER} if mainnet_opts else {}
    )
    for cid in (31337,):
        choices, labels = _build_exchange_choices(ex_opts, cid)
        assert choices == {
            "uniswap": UNISWAP_V2_ROUTER,
            "sushiswap": SUSHISWAP_V2_ROUTER,
        }
        assert labels == {
            "uniswap": "Uniswap V2",
            "sushiswap": "SushiSwap V2",
        }

    # Sepolia (11155111) maps to Sepolia routers
    sep_choices, sep_labels = _build_exchange_choices(ex_opts, 11155111)
    assert {k: v.lower() for k, v in sep_choices.items()} == {
        "uniswap": SEPOLIA_UNISWAP_V2_ROUTER.lower(),
        "sushiswap": SEPOLIA_SUSHISWAP_V2_ROUTER.lower(),
    }
    assert sep_labels == {
        "uniswap": "Uniswap V2 (Sepolia)",
        "sushiswap": "SushiSwap V2 (Sepolia)",
    }

    # When settings only list Uniswap, SushiSwap is excluded
    uni_only_opts = tuple(o for o in ex_opts if "uniswap" in o.id)
    choices_uni, _ = _build_exchange_choices(uni_only_opts, 31337)
    assert list(choices_uni.keys()) == ["uniswap"]

    # An unrecognised router in settings cannot sneak into exchange_choices
    bogus_opts = (
        ExchangeOption(id="bogus", label="BogusSwap", router=FAKE_ROUTER, chain_id=1),
    )
    choices_bogus, _ = _build_exchange_choices(bogus_opts, 31337)
    assert choices_bogus == {}
