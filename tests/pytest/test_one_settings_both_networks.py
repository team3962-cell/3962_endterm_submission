"""One settings file and one command for Anvil and Sepolia; the page switches networks."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from access_layer.app.__main__ import DEFAULT_SETTINGS, _build_parser
from access_layer.app.session import AppSession, RpcOption, load_settings
from access_layer.core import FakeRpc, ModuleError, PolicyConfig
from access_layer.front.llm import make_llm

REPO = (Path(__file__).resolve().parents[2] / "source")
WEB = REPO / "web" / "src"


def test_default_settings_is_the_main_file() -> None:
    assert DEFAULT_SETTINGS == REPO / "examples" / "app_settings.json"
    args = _build_parser().parse_args([])
    assert Path(args.settings) == DEFAULT_SETTINGS
    assert args.connect_timeout is None


def test_no_separate_network_settings_files() -> None:
    assert not (REPO / "examples" / "app_settings.sepolia.json").exists()
    assert not (REPO / "examples" / "app_settings.gemma.json").exists()


def test_main_file_covers_both_networks() -> None:
    s = load_settings(DEFAULT_SETTINGS)
    rpc_chains = {o.chain_id for o in s.rpc_options}
    assert {31337, 11155111} <= rpc_chains
    exchange_chains = {o.chain_id for o in s.exchange_options}
    # Anvil forks mainnet, so its routers are listed under 31337 or under 1 (which also serves mainnet).
    assert 11155111 in exchange_chains and exchange_chains & {1, 31337}
    assert exchange_chains <= {1, 31337, 11155111}
    assert s.search_options  # web search settings are in the one file


class _Bridge:
    def __init__(self) -> None:
        self.chain_id = 11155111

    def start(self) -> None:
        pass

    def page_url(self) -> str:
        return "http://127.0.0.1:5173"

    def wait_connected(self, timeout: float) -> str:
        return "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"

    def set_cloud_reader_available(self, available: bool) -> None:
        pass

    def set_ask_before_every_signing(self, value: bool) -> None:
        pass

    def set_provider_options(self, **kwargs: Any) -> None:
        pass

    def set_runtime_setup(self, **kwargs: Any) -> None:
        pass


def _dead(method: str, params: list) -> Any:
    raise OSError("connection refused")


def _session(options: list[RpcOption], clients: dict[str, FakeRpc], out: list[str]) -> AppSession:
    return AppSession(
        bridge=_Bridge(),
        tagger=lambda text, ab: (text, {}),
        planner=lambda *a, **k: None,
        llm=make_llm("http://127.0.0.1:8080/v1", "local-model", None),
        rpc=clients[options[0].id],
        address_book={},
        policy=PolicyConfig(),
        rpc_options=options,
        rpc_default=options[0].id,
        rpc_clients=clients,
        write_line=out.append,
    )


ANVIL = RpcOption(id="anvil", label="Local Anvil", url="http://127.0.0.1:8545", chain_id=31337)
SEPOLIA = RpcOption(id="sep", label="Sepolia node", url="https://sepolia.example", chain_id=11155111, kind="remote")


def test_starts_on_sepolia_when_anvil_is_not_running() -> None:
    out: list[str] = []
    clients = {"anvil": FakeRpc(_dead), "sep": FakeRpc(lambda m, p: "0xaa36a7")}
    s = _session([ANVIL, SEPOLIA], clients, out)
    s.start()
    text = "\n".join(out)
    assert "Open the page:" in text
    assert "Local Anvil is not answering" in text
    assert "Sepolia node chain_id=11155111" in text


def test_starts_when_no_node_answers_yet_if_there_are_several() -> None:
    out: list[str] = []
    s = _session([ANVIL, SEPOLIA], {"anvil": FakeRpc(_dead), "sep": FakeRpc(_dead)}, out)
    s.start()
    assert "none answering yet" in "\n".join(out)


def test_single_node_settings_still_fail_fast() -> None:
    with pytest.raises(ModuleError) as e:
        _session([ANVIL], {"anvil": FakeRpc(_dead)}, []).start()
    assert e.value.code == "rpc_unreachable"


def test_page_has_network_toggle() -> None:
    toggle = (WEB / "components" / "NetworkToggle.tsx").read_text(encoding="utf-8")
    assert "31337" in toggle and "11155111" in toggle and 'label: "Mainnet"' in toggle
    bridge = (WEB / "bridge.ts").read_text(encoding="utf-8")
    assert "switchNetwork" in bridge and "switchChain(config" in bridge
    assert "<NetworkToggle" in (WEB / "App.tsx").read_text(encoding="utf-8")
