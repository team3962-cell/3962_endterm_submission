"""Per-network address books, approve-then-swap counted once against caps, and one pasted block."""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from access_layer.app.__main__ import DEFAULT_SETTINGS
from access_layer.app.session import AppSession, load_settings
from access_layer.core import FakeRpc, ModuleError, PolicyConfig, TokenCap
from access_layer.dag import Node
from access_layer.front.llm import make_llm
from access_layer.policy import CapLedger, check_plan_against_request
from access_layer.dag.models import DictEntry

REPO = (Path(__file__).resolve().parents[2] / "source")
ROUTER = "0x7a250d5630B4cF539739dF2C5dAcb4c659F2488D"
OTHER = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
BOB = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"


# ---------- per-network address books ----------


def test_settings_have_a_book_per_network() -> None:
    s = load_settings(DEFAULT_SETTINGS)
    # Mainnet (1) always has its own book, empty when the settings list none for it.
    assert set(s.address_books) == {1, 31337, 11155111}
    data = json.loads(DEFAULT_SETTINGS.read_text(encoding="utf-8"))
    books = dict(data["address_books"])
    assert books.pop("1", "send_eth/address_book.mainnet.json") == "send_eth/address_book.mainnet.json"
    assert books == {
        "31337": "send_eth/address_book.anvil.json",
        "11155111": "send_eth/address_book.sepolia.json",
    }


class _Bridge:
    def __init__(self) -> None:
        self.runtime: dict[str, Any] = {}

    def set_cloud_reader_available(self, available: bool) -> None: ...
    def set_ask_before_every_signing(self, value: bool) -> None: ...
    def set_provider_options(self, **kwargs: Any) -> None: ...

    def set_runtime_setup(self, **kwargs: Any) -> None:
        self.runtime = kwargs


def _session(tmp_path: Path) -> tuple[AppSession, Path, _Bridge]:
    (tmp_path / "default.json").write_text(json.dumps({"Dee": OTHER}))
    (tmp_path / "anvil.json").write_text(json.dumps({"Alice": OTHER}))
    (tmp_path / "sepolia.json").write_text(json.dumps({"Sam": BOB}))
    (tmp_path / "policy.json").write_text(json.dumps({"caps": {"ETH": {"per_request": "1", "per_recipient": "1"}}}))
    sp = tmp_path / "app_settings.json"
    sp.write_text(json.dumps({
        "rpc": "http://127.0.0.1:8545",
        "address_book": "default.json",
        "address_books": {"31337": "anvil.json", "11155111": "sepolia.json"},
        "policy": "policy.json",
        "llm": {"base_url": "http://127.0.0.1:8080/v1", "model": "m"},
    }))
    settings = load_settings(sp)
    bridge = _Bridge()
    session = AppSession(
        bridge=bridge, tagger=lambda t, ab: (t, {}), planner=lambda *a, **k: None,
        llm=make_llm("http://127.0.0.1:8080/v1", "m", None), rpc=FakeRpc(lambda m, p: "0x1"),
        address_book=settings.address_book, address_books=settings.address_books, policy=settings.policy,
        settings_path=str(sp), env_path=str(tmp_path / ".env"),
    )
    return session, tmp_path, bridge


def test_each_run_uses_its_networks_book(tmp_path: Path) -> None:
    session, _, _ = _session(tmp_path)
    session._use_address_book_for(31337)
    assert session.address_book == {"Alice": OTHER}
    session._use_address_book_for(11155111)
    assert session.address_book == {"Sam": BOB}
    session._use_address_book_for(17000)  # no book of its own: the shared one
    assert session.address_book == {"Dee": OTHER}
    session._use_address_book_for(1)  # mainnet never uses the shared (test-key) book
    assert session.address_book == {}


def test_page_edits_and_saves_only_that_networks_book(tmp_path: Path) -> None:
    session, d, bridge = _session(tmp_path)
    session.apply_page_setup({"cloud_threshold": 10, "address_book": {"Sam": BOB, "Zed": OTHER}, "address_book_chain_id": 11155111})
    assert json.loads((d / "sepolia.json").read_text(encoding="utf-8")) == {"Sam": BOB, "Zed": OTHER}
    assert json.loads((d / "anvil.json").read_text(encoding="utf-8")) == {"Alice": OTHER}  # untouched
    assert json.loads((d / "default.json").read_text(encoding="utf-8")) == {"Dee": OTHER}
    session._use_address_book_for(31337)
    assert "Zed" not in session.address_book
    assert bridge.runtime["address_books"][11155111] == {"Sam": BOB, "Zed": OTHER}
    with pytest.raises(ModuleError):
        session.apply_page_setup({"cloud_threshold": 10, "address_book": {}, "address_book_chain_id": "sepolia"})


# ---------- approve + swap counted once ----------


def _ledger(cap: str = "10") -> CapLedger:
    return CapLedger(PolicyConfig(caps={"USDC": TokenCap(per_request=Decimal(cap), per_recipient=Decimal(cap))}))


def test_approve_then_swap_through_same_router_counts_once() -> None:
    led = _ledger("10")
    led.commit("USDC", Decimal(8), ROUTER)
    led.record_approval("USDC", Decimal(8), ROUTER)
    led.commit("USDC", Decimal(8), ROUTER, via=ROUTER)  # would be 16 > 10 without the credit
    led.check("USDC", Decimal(2), BOB)  # 2 left of the cap
    with pytest.raises(ModuleError):
        led.check("USDC", Decimal(3), BOB)


def test_approval_for_another_spender_still_counts() -> None:
    led = _ledger("10")
    led.commit("USDC", Decimal(8), OTHER)
    led.record_approval("USDC", Decimal(8), OTHER)
    with pytest.raises(ModuleError) as e:
        led.check("USDC", Decimal(8), ROUTER, via=ROUTER)
    assert e.value.code == "over_request_cap"


def test_swap_above_the_approved_amount_counts_the_extra() -> None:
    led = _ledger("10")
    led.commit("USDC", Decimal(4), ROUTER)
    led.record_approval("USDC", Decimal(4), ROUTER)
    led.commit("USDC", Decimal(6), ROUTER, via=ROUTER)  # 4 covered + 2 extra = 6 total
    led.check("USDC", Decimal(4), BOB)
    with pytest.raises(ModuleError):
        led.check("USDC", Decimal(5), BOB)


def test_swap_and_send_moves_the_amount_to_the_real_recipient() -> None:
    led = _ledger("10")
    led.commit("USDC", Decimal(5), ROUTER)
    led.record_approval("USDC", Decimal(5), ROUTER)
    led.commit("USDC", Decimal(5), BOB, via=ROUTER)
    led.check("USDC", Decimal(5), ROUTER)  # the router's total was given back
    with pytest.raises(ModuleError) as e:
        _ledger("5").check("USDC", Decimal(6), BOB)
    assert e.value.code == "over_request_cap"


def _plan(calls: list[str]) -> list[Node]:
    return [Node(id=f"n{i}", type="tool", call=c, parents=[]) for i, c in enumerate(calls, 1)]


ENTRIES = [
    DictEntry(placeholder="<amount_1>", value="8", origins={"user"}),
    DictEntry(placeholder="<currency_1>", value="USDC", origins={"user"}),
    DictEntry(placeholder="<currency_2>", value="ETH", origins={"user"}),
]
POLICY = PolicyConfig(caps={"USDC": TokenCap(per_request=Decimal(10), per_recipient=Decimal(10))})


def test_plan_check_counts_router_approval_and_swap_once() -> None:
    nodes = _plan([
        "approve(<currency_1>, 'uniswap_v2_router', <amount_1>)",
        "swap(<currency_1>, <currency_2>, <amount_1>)",
    ])
    check_plan_against_request(nodes, ENTRIES, "approve uniswap for 8 USDC and swap 8 USDC to ETH", policy=POLICY)


def test_plan_check_counts_two_real_spends_twice() -> None:
    nodes = _plan([
        "swap(<currency_1>, <currency_2>, <amount_1>)",
        "swap(<currency_1>, <currency_2>, <amount_1>)",
    ])
    with pytest.raises(ModuleError) as e:
        check_plan_against_request(nodes, ENTRIES, "swap 8 USDC to ETH twice", policy=POLICY)
    assert e.value.code == "over_request_cap_total"


# ---------- one pasted block ----------


def test_paste_inside_paste_joins_one_block() -> None:
    state = (REPO / "web" / "src" / "state.ts").read_text(encoding="utf-8")
    composer = (REPO / "web" / "src" / "components" / "ComposerPanel.tsx").read_text(encoding="utf-8")
    assert "Cannot paste inside existing pasted text" not in state + composer
    assert "joins it all into one" in state and "pasted blocks are never nested" in state


def test_executor_swap_with_auto_approve_counts_once_against_the_cap() -> None:
    from access_layer.core import ToolContext
    from access_layer.dag import parse_dag, run_dag
    from test_dag import ACCOUNT as DAG_ACCOUNT, D, make_tools, y

    from access_layer.core import FakeRpc as _Rpc

    def handler(method: str, params: list) -> Any:
        if method == "eth_getCode":
            return "0x6000"
        if method == "eth_call" and params[0]["data"].startswith("0xdd62ed3e"):
            return "0x" + format(0, "064x")  # no allowance yet: the run adds n1.approve
        raise AssertionError(f"unexpected {method}")

    nodes = parse_dag(y('{id: n1, type: tool, call: "swap(<currency_1>, <currency_2>, <amount_5>)", parents: []}'))
    submitted: list[str] = []
    ctx = ToolContext(
        run_id="swap-cap-once",
        rpc=_Rpc(handler),
        account=DAG_ACCOUNT,
        # Exactly the swap amount: approve (10) + swap (10) used to count 20 and fail.
        policy=PolicyConfig(caps={
            "USDC": TokenCap(per_request=Decimal(10), per_recipient=Decimal(10)),
            "ETH": TokenCap(per_request=Decimal(10), per_recipient=Decimal(10)),
        }),
    )
    rep = run_dag(
        nodes, D, ctx, make_tools(Decimal(100), swap_needs_allowance=True),
        approve=lambda n, s, r: True,
        submit=lambda nid, sr: submitted.append(nid) or {"status": "success"},
        verify_receipt=False,
    )
    assert submitted == ["n1.approve", "n1"], rep.errors
    assert rep.status == {"n1": "ok", "n1.approve": "ok"}
