"""FIX35 tests: per-chain token and spender tables, Sepolia swaps, and no_liquidity handling."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from access_layer.app.session import AppSession, load_settings
from access_layer.bridge import BridgePrompt
from access_layer.core.abi import SELECTORS, enc_uint
from access_layer.core.contracts import SignRequest, ToolContext
from access_layer.core.errors import ModuleError
from access_layer.core.rpc import FakeRpc
from access_layer.core.tokens import Token, TokenList, default_token_list
from access_layer.dag import DictEntry, Node
from access_layer.tools import TOOLS
from access_layer.tools.base import (
    DEFAULT_SPENDERS,
    PERMIT2,
    SEPOLIA_AAVE_V3_POOL,
    SEPOLIA_SUSHISWAP_V2_FACTORY,
    SEPOLIA_SUSHISWAP_V2_ROUTER,
    SEPOLIA_UNISWAP_V2_FACTORY,
    SEPOLIA_UNISWAP_V2_ROUTER,
    UNISWAP_UNIVERSAL_ROUTER,
    SPENDER_METADATA_BY_CHAIN,
    SUSHISWAP_V2_ROUTER,
    UNISWAP_V2_ROUTER,
    default_spenders_for_chain,
)

ROOT = (Path(__file__).resolve().parents[2] / "source")
ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
ALICE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
SEPOLIA_WETH = "0xfFf9976782d46CC05630D1f6eBAb18b2324d6B14"
SEPOLIA_USDC = "0x1c7D4B196Cb0C7B01d743Fbc6116a902379C7238"


def _enc_amounts_out(amounts: list[int]) -> str:
    return "0x" + enc_uint(0x20) + enc_uint(len(amounts)) + "".join(enc_uint(a) for a in amounts)


def test_fix35_mainnet_anvil_unchanged_and_sepolia_tokens_added() -> None:
    tokens = default_token_list()
    for cid in (1, 31337):
        assert tokens.get("ETH", cid).is_native
        assert tokens.get("WETH", cid).address == "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"
        assert tokens.get("USDC", cid).decimals == 6
        assert tokens.get("USDT", cid).approve_zero_first is True
        assert tokens.get("DAI", cid).decimals == 18
        assert default_spenders_for_chain(cid) == DEFAULT_SPENDERS

    eth_sep = tokens.get("ETH", 11155111)
    weth_sep = tokens.get("WETH", 11155111)
    usdc_sep = tokens.get("USDC", 11155111)
    assert eth_sep.is_native and eth_sep.decimals == 18
    assert weth_sep.address == SEPOLIA_WETH and weth_sep.decimals == 18 and weth_sep.verified is True
    assert usdc_sep.address == SEPOLIA_USDC and usdc_sep.decimals == 6 and usdc_sep.verified is True


def test_fix35_missing_token_on_sepolia_refused_token_not_on_chain() -> None:
    tokens = default_token_list()
    # 30 Nov 2026: USDT and DAI exist on Sepolia as Aave V3 faucet test tokens (checked on chain).
    usdt = tokens.get("USDT", 11155111)
    dai = tokens.get("DAI", 11155111)
    assert usdt.address == "0xaA8E23Fb1079EA71e0a56F48a2aA51851D8433D0" and usdt.decimals == 6
    assert usdt.approve_zero_first is True
    assert dai.address == "0xFF34B3d4Aee8ddCd6F9AFFFB6Fe49bD371b8a357" and dai.decimals == 18

    # A token listed on another chain but not on this one is still refused as token_not_on_chain.
    for sym in ("USDT", "DAI", "USDC"):
        with pytest.raises(ModuleError) as exc:
            tokens.get(sym, 17000)
        assert exc.value.code == "token_not_on_chain"
        assert "Holesky" in exc.value.message

    with pytest.raises(ModuleError) as exc_unk:
        tokens.get("FOOBAR", 11155111)
    assert exc_unk.value.code == "unknown_token"

    ctx = ToolContext(rpc=FakeRpc(lambda _m, _p: "0x" + enc_uint(0)), chain_id=17000, account=ACCOUNT)
    with pytest.raises(ModuleError) as exc_swap:
        TOOLS.get("swap").run({"from": "USDT", "to": "ETH", "amount": "10"}, ctx)
    assert exc_swap.value.code == "token_not_on_chain"
    assert "Holesky" in exc_swap.value.message


def test_fix35_sepolia_spenders_and_refusals() -> None:
    sep_spenders = default_spenders_for_chain(11155111)
    assert sep_spenders == {
        "aave": SEPOLIA_AAVE_V3_POOL,
        "uniswap": SEPOLIA_UNISWAP_V2_ROUTER,
        "uniswap_v2_router": SEPOLIA_UNISWAP_V2_ROUTER,
        "sushiswap": SEPOLIA_SUSHISWAP_V2_ROUTER,
        "permit2": PERMIT2,
        "uniswap_universal_router": UNISWAP_UNIVERSAL_ROUTER,
    }
    assert SPENDER_METADATA_BY_CHAIN[11155111]["sushiswap"]["factory"] == SEPOLIA_SUSHISWAP_V2_FACTORY
    assert SPENDER_METADATA_BY_CHAIN[11155111]["uniswap"]["factory"] == SEPOLIA_UNISWAP_V2_FACTORY
    assert SPENDER_METADATA_BY_CHAIN[11155111]["uniswap"]["verified"] is True
    assert SPENDER_METADATA_BY_CHAIN[11155111]["permit2"]["verified"] is True

    ctx = ToolContext(rpc=FakeRpc(lambda _m, _p: "0x" + enc_uint(0)), chain_id=11155111, account=ACCOUNT)
    approve_tool = TOOLS.get("approve")

    r_uni = approve_tool.run({"token": "USDC", "spender": "uniswap", "amount": "5"}, ctx)
    assert r_uni.sign_request is not None
    assert r_uni.sign_request.display["spender"] == SEPOLIA_UNISWAP_V2_ROUTER
    assert r_uni.sign_request.tx["to"] == SEPOLIA_USDC

    r_p2 = approve_tool.run({"token": "USDC", "spender": "permit2", "amount": "5"}, ctx)
    assert r_p2.sign_request is not None
    assert r_p2.sign_request.display["spender"] == PERMIT2

    for spender, addr in (("sushiswap", SEPOLIA_SUSHISWAP_V2_ROUTER), ("aave", SEPOLIA_AAVE_V3_POOL),
                          ("uniswap_universal_router", UNISWAP_UNIVERSAL_ROUTER)):
        r = approve_tool.run({"token": "USDC", "spender": spender, "amount": "5"}, ctx)
        assert r.sign_request is not None
        assert r.sign_request.display["spender"].lower() == addr.lower()

    # A chain with the token but no built-in spender table still refuses a protocol name.
    holesky_tokens = TokenList([Token(symbol="USDC", chain_id=17000, address=SEPOLIA_USDC, decimals=6)])
    ctx_holesky = ToolContext(rpc=FakeRpc(lambda _m, _p: "0x" + enc_uint(0)), chain_id=17000,
                              account=ACCOUNT, tokens=holesky_tokens)
    with pytest.raises(ModuleError) as exc:
        approve_tool.run({"token": "USDC", "spender": "aave", "amount": "5"}, ctx_holesky)
    assert exc.value.code in ("spender_not_on_chain", "unknown_spender")

    with pytest.raises(ModuleError) as exc_unk:
        approve_tool.run({"token": "USDC", "spender": "curve", "amount": "5"}, ctx)
    assert exc_unk.value.code == "unknown_spender"


def test_fix35_zero_and_failed_quote_give_no_liquidity() -> None:
    def _zero_rpc(_method: str, _params: list[Any]) -> str:
        return _enc_amounts_out([10**6, 0])

    def _revert_rpc(_method: str, _params: list[Any]) -> str:
        raise ModuleError("core.rpc", "rpc_error", "execution reverted: UniswapV2Library: INSUFFICIENT_LIQUIDITY")

    def _empty_rpc(_method: str, _params: list[Any]) -> str:
        return "0x"

    def _unreachable_rpc(_method: str, _params: list[Any]) -> str:
        raise ModuleError("core.rpc", "rpc_unreachable", "connection refused")

    for handler in (_zero_rpc, _revert_rpc, _empty_rpc):
        ctx = ToolContext(rpc=FakeRpc(handler), chain_id=11155111, account=ACCOUNT)
        with pytest.raises(ModuleError) as exc_rate:
            TOOLS.get("get_exchange_Rate").run({"base": "USDC", "quote": "ETH"}, ctx)
        assert exc_rate.value.code == "no_liquidity"
        assert "No pool with enough liquidity for USDC to ETH on Sepolia" in exc_rate.value.message

        with pytest.raises(ModuleError) as exc_swap:
            TOOLS.get("swap").run({"from": "USDC", "to": "ETH", "amount": "1"}, ctx)
        assert exc_swap.value.code == "no_liquidity"
        assert "No pool with enough liquidity for USDC to ETH on Sepolia" in exc_swap.value.message

    ctx_down = ToolContext(rpc=FakeRpc(_unreachable_rpc), chain_id=11155111, account=ACCOUNT)
    with pytest.raises(ModuleError) as exc_down:
        TOOLS.get("swap").run({"from": "USDC", "to": "ETH", "amount": "1"}, ctx_down)
    assert exc_down.value.code == "rpc_unreachable"


def test_fix35_session_exchange_not_on_chain_and_stopgap_removed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ACCESS_LAYER_LLM_API_KEY", "test-key")
    for fname in ("app_settings.json", "app_settings.cloud.json"):
        loaded = load_settings(ROOT / "examples" / fname)
        by_id = {o.id: o for o in loaded.exchange_options}
        assert "uniswap-v2-sepolia" in by_id
        sep_opt = by_id["uniswap-v2-sepolia"]
        assert sep_opt.router == SEPOLIA_UNISWAP_V2_ROUTER
        assert sep_opt.chain_id == 11155111
        assert sep_opt.verified is True

    session_src = (ROOT / "src" / "access_layer" / "app" / "session.py").read_text(encoding="utf-8")
    assert "_session_token_list" not in session_src

    ab = tmp_path / "address_book.json"
    ab.write_text(json.dumps({"Alice": ALICE}), encoding="utf-8")
    pol = tmp_path / "policy.json"
    pol.write_text(
        json.dumps({"caps": {"USDC": {"per_request": "500", "per_recipient": "500"}, "ETH": {"per_request": "10", "per_recipient": "10"}}}),
        encoding="utf-8",
    )
    settings_path = tmp_path / "app_settings.json"
    settings_path.write_text(
        json.dumps(
            {
                "rpc": "http://127.0.0.1:8545",
                "address_book": "address_book.json",
                "policy": "policy.json",
                "llm": {"base_url": "http://127.0.0.1:8080/v1", "model": "local-model"},
                "exchange_options": [
                    {"id": "uniswap-v2", "label": "Uniswap V2", "router": UNISWAP_V2_ROUTER, "chain_id": 1},
                    {"id": "sushiswap-v2", "label": "SushiSwap V2", "router": SUSHISWAP_V2_ROUTER, "chain_id": 1},
                    {
                        "id": "uniswap-v2-sepolia",
                        "label": "Uniswap V2 (Sepolia)",
                        "router": SEPOLIA_UNISWAP_V2_ROUTER,
                        "chain_id": 11155111,
                        "verified": False,
                    },
                ],
                "exchange_default": "uniswap-v2",
            }
        ),
        encoding="utf-8",
    )
    settings = load_settings(settings_path)

    class _FakeBridge:
        def __init__(self, prompts: list[BridgePrompt]) -> None:
            self._prompts = list(prompts)
            self.statuses: list[tuple[str, str, dict[str, Any] | None]] = []
            self.submitted: list[tuple[str, str, SignRequest]] = []

        def set_cloud_reader_available(self, available: bool) -> None:
            pass

        def set_ask_before_every_signing(self, value: bool) -> None:
            pass

        def set_provider_options(self, **kwargs: Any) -> None:
            pass

        def start(self) -> None:
            pass

        def stop(self) -> None:
            pass

        def wait_connected(self, timeout: float = 60) -> str:
            return ACCOUNT

        def next_prompt(self, timeout: float | None = None) -> BridgePrompt:
            return self._prompts.pop(0)

        def begin_run(self, run_id: str, account: str | None = None, chain_id: int | None = None) -> None:
            pass

        def end_run(self, run_id: str) -> None:
            pass

        def cancel_reason(self, run_id: str) -> None:
            return None

        def send_status(self, run_id: str, phase: str, detail: dict[str, Any] | None = None) -> None:
            self.statuses.append((run_id, phase, detail))

        def submit(self, run_id: str, node_id: str, sign_request: SignRequest) -> dict[str, Any]:
            self.submitted.append((run_id, node_id, sign_request))
            return {"status": "success", "hash": f"0x{'ab' * 32}", "receipt": {"status": "0x1", "logs": []}, "error": None}

        def forget_run(self, run_id: str) -> None:
            pass

    def _tagger(text: str, ab_arg: dict[str, str], *args: Any, **kwargs: Any) -> Any:
        class _Tagged:
            text = "swap <amount_1> <currency_1> for <currency_2>"
            entries = [
                DictEntry(placeholder="<amount_1>", value="1", origins={"user"}),
                DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
                DictEntry(placeholder="<currency_2>", value="USDC", origins={"user"}),
            ]
            attachments: dict[str, str] = {}

        return _Tagged()

    def _planner(tagged: Any, book: Any, llm: Any, choose: Any = None, **kwargs: Any) -> Any:
        class _Plan:
            nodes = [Node(id="n1", type="tool", call="swap(<currency_1>, <currency_2>, <amount_1>)", parents=[])]
            entries = tagged.entries
            dag_text = ""
            transcript: list[dict[str, str]] = []
            used = "local"
            complexity = 0

        return _Plan()

    # 1. Explicitly choosing SushiSwap on Sepolia -> refused exchange_not_on_chain
    b_bad = _FakeBridge([BridgePrompt(id="p-bad", text="swap 1 ETH for USDC", account=ACCOUNT, chain_id=11155111, exchange="sushiswap-v2")])
    s_bad = AppSession(
        bridge=b_bad,
        tagger=_tagger,
        planner=_planner,
        llm=object(),
        rpc=FakeRpc(lambda m, _p: hex(11155111) if m == "eth_chainId" else "0x0"),
        address_book=settings.address_book,
        policy=settings.policy,
        exchange_options=settings.exchange_options,
        exchange_default=settings.exchange_default,
        write_line=lambda _s: None,
    )
    s_bad.run_once()
    errs = [d for _, ph, d in b_bad.statuses if ph == "error"]
    assert len(errs) == 1
    assert errs[0]["code"] == "exchange_not_on_chain"
    assert "Sepolia" in errs[0]["message"]

    # 2. Choosing Uniswap V2 (Sepolia) on Sepolia -> hits SEPOLIA_UNISWAP_V2_ROUTER and SEPOLIA_USDC
    router_calls: list[str] = []
    tx_by_hash: dict[str, dict[str, Any]] = {}

    class _SubmittingBridge(_FakeBridge):
        def submit(self, run_id: str, node_id: str, sign_request: SignRequest) -> dict[str, Any]:
            h = f"0x{len(self.submitted) + 1:064x}"
            tx_by_hash[h] = {
                "from": ACCOUNT,
                "to": sign_request.tx["to"],
                "value": sign_request.tx.get("value", "0x0"),
                "input": sign_request.tx.get("data", "0x"),
            }
            self.submitted.append((run_id, node_id, sign_request))
            return {"status": "success", "hash": h, "receipt": {"status": "0x1", "logs": []}, "error": None}

    def _sep_rpc(method: str, params: list[Any]) -> Any:
        if method == "eth_chainId":
            return hex(11155111)
        if method == "eth_getBalance":
            return hex(5 * 10**18)
        if method == "eth_call":
            call_obj = params[0]
            if str(call_obj["data"]).lower().startswith(SELECTORS["getAmountsOut(uint256,address[])"]):
                router_calls.append(str(call_obj["to"]))
                return _enc_amounts_out([10**18, 2000 * 10**6])
            return "0x" + enc_uint(0)
        if method == "eth_getTransactionReceipt":
            return {"status": "0x1", "logs": []}
        if method == "eth_getTransactionByHash":
            return tx_by_hash[params[0]]
        raise AssertionError(f"unexpected {method}")

    b_ok = _SubmittingBridge([BridgePrompt(id="p-ok", text="swap 1 ETH for USDC", account=ACCOUNT, chain_id=11155111, exchange="uniswap-v2-sepolia")])
    s_ok = AppSession(
        bridge=b_ok,
        tagger=_tagger,
        planner=_planner,
        llm=object(),
        rpc=FakeRpc(_sep_rpc),
        address_book=settings.address_book,
        policy=settings.policy,
        exchange_options=settings.exchange_options,
        exchange_default=settings.exchange_default,
        write_line=lambda _s: None,
    )
    s_ok.run_once()
    assert not [d for _, ph, d in b_ok.statuses if ph == "error"], b_ok.statuses
    assert router_calls == [SEPOLIA_UNISWAP_V2_ROUTER]
    assert b_ok.submitted[0][2].tx["to"] == SEPOLIA_UNISWAP_V2_ROUTER


def test_fix35_web_and_readme_contracts() -> None:
    state_ts = (ROOT / "web" / "src" / "state.ts").read_text(encoding="utf-8")
    assert "opt.chain_id === 1 && walletChainId === 31337" in state_ts

    readme = (ROOT.parent / "README.md").read_text(encoding="utf-8")
    assert "Supported chains, exchanges, and tokens" in readme
    assert "checked on chain" in readme
    assert SEPOLIA_UNISWAP_V2_ROUTER in readme
    assert SEPOLIA_USDC in readme
