"""Ethereum mainnet (chain 1) as the third network next to Anvil and Sepolia."""
from __future__ import annotations

from decimal import Decimal
import json
from pathlib import Path
import shutil

from access_layer.app.app_info import _network_type_text
from access_layer.app.display_names import explorer_tx_url
from access_layer.app.session import ExchangeOption, _build_exchange_choices, load_settings
from access_layer.core import PolicyConfig, TokenCap
from access_layer.core.tokens import MAINNET_CHAIN_ID, builtin_tokens, chain_name
from access_layer.policy import AutoApprover, Value
from access_layer.tools.base import (
    DEFAULT_SPENDERS,
    PERMIT2,
    SUSHISWAP_V2_ROUTER,
    UNISWAP_V2_ROUTER,
    default_spenders_for_chain,
)

REPO = Path(__file__).resolve().parents[2] / "source"
WEB = REPO / "web" / "src"
EXAMPLES = REPO / "examples"
ALICE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"


def test_mainnet_has_tokens_spenders_and_a_name() -> None:
    assert MAINNET_CHAIN_ID == 1
    assert chain_name(1) == "Mainnet"
    by_symbol = {t.symbol: t for t in builtin_tokens() if t.chain_id == 1}
    assert by_symbol["USDC"].address == "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
    assert by_symbol["USDC"].supports_permit and by_symbol["USDC"].permit_name == "USD Coin"
    assert by_symbol["USDT"].approve_zero_first
    assert default_spenders_for_chain(1) == DEFAULT_SPENDERS
    assert default_spenders_for_chain(1)["permit2"] == PERMIT2
    # No Sepolia contract leaks into the mainnet table.
    sepolia = set(default_spenders_for_chain(11155111).values()) - {PERMIT2, DEFAULT_SPENDERS["uniswap_universal_router"]}
    assert not sepolia & set(default_spenders_for_chain(1).values())
    assert explorer_tx_url("0x" + "ab" * 32, 1).startswith("https://etherscan.io/tx/")
    assert _network_type_text(1) == "Ethereum mainnet (real money)"


def test_mainnet_exchange_options_also_serve_the_anvil_fork() -> None:
    opts = [
        ExchangeOption(id="uniswap-v2", label="Uniswap V2", router=UNISWAP_V2_ROUTER, chain_id=1),
        ExchangeOption(id="sushiswap-v2", label="SushiSwap V2", router=SUSHISWAP_V2_ROUTER, chain_id=1),
    ]
    for cid in (1, 31337):
        choices, _labels = _build_exchange_choices(opts, cid)
        assert choices == {"uniswap": UNISWAP_V2_ROUTER, "sushiswap": SUSHISWAP_V2_ROUTER}, cid
    assert _build_exchange_choices(opts, 11155111)[0] == {}


def _policy() -> PolicyConfig:
    return PolicyConfig(
        caps={"ETH": TokenCap(per_request=Decimal("1"), per_recipient=Decimal("1"))},
        auto_approve_limit={"ETH": Decimal("0.05")},
    )


def _send_args() -> dict[str, Value]:
    return {
        "to": Value(ALICE, frozenset({"user"}), True),
        "amount": Value("0.01", frozenset({"user"}), True),
        "token": Value("ETH", frozenset({"user"}), True),
    }


def test_auto_approve_never_signs_on_mainnet() -> None:
    aa = AutoApprover(_policy())
    ok, _ = aa.eligible("send", _send_args(), "ETH", Decimal("0.01"), chain_id=31337)
    assert ok is True
    ok, reason = aa.eligible("send", _send_args(), "ETH", Decimal("0.01"), chain_id=1)
    assert ok is False and "mainnet" in reason


def _settings_copy(tmp_path: Path, mutate) -> Path:
    cfg = tmp_path / "cfg"
    shutil.copytree(EXAMPLES / "send_eth", cfg / "send_eth")
    data = json.loads((EXAMPLES / "app_settings.json").read_text(encoding="utf-8"))
    data.pop("custom_tokens", None)
    data.pop("listed_tokens", None)
    mutate(data)
    path = cfg / "app_settings.json"
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


def test_mainnet_never_uses_the_anvil_test_key_book(tmp_path: Path) -> None:
    def drop_mainnet(data: dict) -> None:
        data["address_books"].pop("1", None)

    s = load_settings(_settings_copy(tmp_path, drop_mainnet))
    assert "Alice" in s.address_book  # the default book holds Anvil's public test accounts
    assert s.address_books[1] == {}


def test_settings_with_mainnet_wire_rpc_book_exchange_and_helios(tmp_path: Path) -> None:
    def add_mainnet(data: dict) -> None:
        data["rpc_options"] = [o for o in data["rpc_options"] if o.get("chain_id") != 1] + [
            {"id": "pn-main", "label": "PublicNode (Mainnet)", "kind": "remote", "chain_id": 1,
             "url": "https://ethereum-rpc.publicnode.com"},
        ]
        data["address_books"]["1"] = "send_eth/address_book.mainnet.json"
        data["helios"]["consensus_rpc"]["1"] = "http://testing.mainnet.beacon-api.nimbus.team"
        for o in data["exchange_options"]:
            if o["chain_id"] == 31337:
                o["chain_id"] = 1

    path = _settings_copy(tmp_path, add_mainnet)
    (path.parent / "send_eth" / "address_book.mainnet.json").unlink(missing_ok=True)
    s = load_settings(path)
    assert any(o.chain_id == 1 for o in s.rpc_options)
    assert s.address_books[1] == {}
    assert (path.parent / "send_eth" / "address_book.mainnet.json").read_text().strip() == "{}"
    assert s.helios is not None and s.helios.consensus_rpc[1].startswith("http")
    for cid in (1, 31337):
        assert _build_exchange_choices(s.exchange_options, cid)[0]["uniswap"] == UNISWAP_V2_ROUTER


def test_shipped_settings_cover_anvil_and_sepolia_and_mainnet_when_listed() -> None:
    s = load_settings(EXAMPLES / "app_settings.json")
    rpc_chains = {o.chain_id for o in s.rpc_options}
    assert {31337, 11155111} <= rpc_chains
    assert 1 in s.address_books
    if 1 in rpc_chains:
        assert s.helios is not None and 1 in s.helios.consensus_rpc
        assert _build_exchange_choices(s.exchange_options, 1)[0]


def test_page_offers_a_three_way_network_choice() -> None:
    toggle = (WEB / "components" / "NetworkToggle.tsx").read_text(encoding="utf-8")
    for needle in ("chainId: 31337", "chainId: 11155111", 'chainId: 1, label: "Mainnet"', "planner-mode-switch-3"):
        assert needle in toggle
    wizard = (WEB / "components" / "WelcomeWizard.tsx").read_text(encoding="utf-8")
    assert "chainId: 31337 | 11155111 | 1;" in wizard
    assert 'label: "Mainnet"' in wizard and 'tag: "Real money"' in wizard
    assert "kibo-onboard-options-3" in wizard
    styles = (WEB / "styles.css").read_text(encoding="utf-8")
    assert ".planner-mode-switch-3 {" in styles and ".kibo-onboard-options-3 {" in styles
    bridge = (WEB / "bridge.ts").read_text(encoding="utf-8")
    assert "chainId !== foundry.id && chainId !== sepolia.id && chainId !== mainnet.id" in bridge
    state = (WEB / "state.ts").read_text(encoding="utf-8")
    assert "SUPPORTED_CHAIN_IDS: readonly number[] = [31337, 11155111, 1];" in state
    app = (WEB / "App.tsx").read_text(encoding="utf-8")
    assert "c === 31337 || c === 11155111 || c === 1" in app


def test_session_without_a_mainnet_book_uses_none_on_mainnet() -> None:
    from access_layer.app.session import AppSession

    s = AppSession.__new__(AppSession)
    s._address_books = {31337: {"Alice": ALICE}}
    s._fallback_address_book = {"Alice": ALICE}
    assert s._address_book_for(1) == {}
    assert s._address_book_for(17000) == {"Alice": ALICE}


def test_prompt_with_a_node_for_another_chain_uses_the_wallet_chains_node() -> None:
    """The wallet switched to Mainnet but the page still sent the Sepolia node: the run uses the Mainnet node."""
    from access_layer.app.session import AppSession, RpcOption
    from access_layer.bridge import BridgePrompt
    from access_layer.front import PlanResult
    from test_fix31 import ACCOUNT, _FakeBridge, _FakeRpc, _policy_cfg, _simple_tagger

    rpc_sep, rpc_main = _FakeRpc(11155111), _FakeRpc(1)

    def planner(tagged, ab, llm, choose, **kw):
        return PlanResult(nodes=[], entries=list(tagged.entries), used="local", complexity=1)

    bridge = _FakeBridge([BridgePrompt(id="p1", text="hi", account=ACCOUNT, chain_id=1, rpc="sep", rpc_verify=False)])
    sess = AppSession(
        bridge=bridge,
        tagger=_simple_tagger,
        planner=planner,
        llm=lambda m: "",
        rpc=rpc_sep,
        address_book={},
        policy=_policy_cfg(),
        rpc_options=[
            RpcOption(id="sep", label="PublicNode (Sepolia)", url="https://sep.example", chain_id=11155111, kind="remote"),
            RpcOption(id="main", label="PublicNode (Mainnet)", url="https://main.example", chain_id=1, kind="remote"),
        ],
        rpc_default="sep",
        rpc_clients={"sep": rpc_sep, "main": rpc_main},
    )
    rid = sess.run_once()
    errors = [d for r, ph, d in bridge.statuses if r == rid and ph == "error"]
    assert not [e for e in errors if e.get("code") == "rpc_chain_mismatch"], errors
    assert rpc_main.calls and not rpc_sep.calls


def test_page_sends_the_wallet_chains_node() -> None:
    app = (WEB / "App.tsx").read_text(encoding="utf-8")
    assert "subRpcOpt.chain_id !== walletCid" in app and "pickAvailableRpcId(" in app


def test_settings_without_mainnet_get_built_in_mainnet_defaults(tmp_path: Path) -> None:
    """A settings vault saved before Mainnet existed still runs on Mainnet."""
    def strip_mainnet(data: dict) -> None:
        data["rpc_options"] = [o for o in data["rpc_options"] if o.get("chain_id") != 1]
        data["helios"]["consensus_rpc"].pop("1", None)
        data["helios"]["checkpoint"].pop("1", None)
        data["address_books"].pop("1", None)
        for o in data["exchange_options"]:
            if o["chain_id"] == 1:
                o["chain_id"] = 31337

    s = load_settings(_settings_copy(tmp_path, strip_mainnet))
    mainnet = [o for o in s.rpc_options if o.chain_id == 1]
    assert [o.id for o in mainnet] == ["publicnode-mainnet"] and mainnet[0].url.startswith("https://")
    for cid in (1, 31337):
        assert _build_exchange_choices(s.exchange_options, cid)[0]["uniswap"] == UNISWAP_V2_ROUTER
    assert s.helios is not None and s.helios.allow_http and 1 in s.helios.consensus_rpc
    assert s.address_books[1] == {}


def test_mainnet_defaults_keep_the_settings_own_mainnet_entries(tmp_path: Path) -> None:
    def own_node(data: dict) -> None:
        data["rpc_options"] = [o for o in data["rpc_options"] if o.get("chain_id") != 1] + [
            {"id": "my-main", "label": "My node", "kind": "remote", "chain_id": 1, "url": "https://node.example"},
        ]
        data["helios"]["allow_http"] = False
        data["helios"]["consensus_rpc"] = {
            k: v.replace("http://", "https://") for k, v in data["helios"]["consensus_rpc"].items() if k != "1"
        }

    s = load_settings(_settings_copy(tmp_path, own_node))
    assert [o.id for o in s.rpc_options if o.chain_id == 1] == ["my-main"]
    assert s.helios is not None and 1 not in s.helios.consensus_rpc  # the HTTP default needs allow_http
