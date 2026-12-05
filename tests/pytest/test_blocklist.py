"""Settings -> Blocklist (addresses only). The list is checked only on what a signing step would sign
(dag/executor.py _check_blocklist, tests/pytest/test_blocklist_signing.py), never on the typed request, so
"is <blocked address> valid?" or a balance check of it runs normally."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from access_layer.app.blocklist import blocklist_hit, parse_blocklist
from access_layer.app.session import AppSession, load_settings
from access_layer.bridge.server import BridgePrompt
from access_layer.core import FakeRpc, ModuleError
from access_layer.front.llm import make_llm

REPO = Path(__file__).resolve().parents[2]
WEB = REPO / "source" / "web" / "src"
ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
BOB = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
MALLORY = "0x9965507D1a55bcC2695C58ba16FB37d819B0A4dc"
BLOCK = [MALLORY]


@pytest.mark.parametrize(
    "text",
    [
        f"send 0.1 ETH to {MALLORY}",
        f"send 0.1 ETH to {MALLORY.lower()}",
        f"pay ({MALLORY}) now",
        f"send 0.1 ETH to {MALLORY.upper().replace('0X', '0x')}",
    ],
)
def test_blocked_addresses_are_found_in_any_letter_case(text: str) -> None:
    assert blocklist_hit(text, BLOCK) == MALLORY


@pytest.mark.parametrize("text", ["send 1 ETH to Mallory", f"send to {BOB}", f"send to {MALLORY}ab", f"send to 0xff{MALLORY[2:]}"])
def test_names_other_and_longer_addresses_pass(text: str) -> None:
    assert blocklist_hit(text, BLOCK) is None


def test_bad_entries_are_refused() -> None:
    for bad in (["0x123"], ["Mallory"], [MALLORY, MALLORY.lower()], {"Mallory": MALLORY}, [1]):
        with pytest.raises(ModuleError):
            parse_blocklist(bad)
    assert parse_blocklist([f" {MALLORY} "]) == [MALLORY]


def _settings(tmp_path: Path, extra: dict[str, Any]) -> Path:
    (tmp_path / "address_book.json").write_text(json.dumps({"Bob": BOB}))
    (tmp_path / "policy.json").write_text(json.dumps({"caps": {}}))
    sp = tmp_path / "app_settings.json"
    sp.write_text(
        json.dumps(
            {
                "rpc": "http://127.0.0.1:8545",
                "address_book": "address_book.json",
                "policy": "policy.json",
                "llm": {"base_url": "http://127.0.0.1:8080/v1", "model": "local-model"},
                **extra,
            }
        )
    )
    return sp


class _Bridge:
    def __init__(self) -> None:
        self.runtime_setup: dict[str, Any] = {}

    def set_cloud_reader_available(self, available: bool) -> None:
        pass

    def set_ask_before_every_signing(self, value: bool) -> None:
        pass

    def set_provider_options(self, **kwargs: Any) -> None:
        pass

    def set_runtime_setup(self, **kwargs: Any) -> None:
        self.runtime_setup = dict(kwargs)

    def cancel_reason(self, *a: Any) -> None:
        return None

    def send_status(self, *a: Any, **k: Any) -> None:
        pass

    def __getattr__(self, name: str) -> Any:  # other bridge calls made while a run starts: ignored
        return lambda *a, **k: None


def _session(tmp_path: Path, sp: Path) -> tuple[AppSession, _Bridge]:
    settings = load_settings(sp)
    bridge = _Bridge()
    planned: list[str] = []

    def planner(*a: Any, **k: Any) -> None:
        planned.append("called")
        raise AssertionError("the planner must not run for a blocked request")

    session = AppSession(
        bridge=bridge,
        tagger=lambda text, ab: (_ for _ in ()).throw(AssertionError("the tagger must not run")),
        planner=planner,
        llm=make_llm("http://127.0.0.1:8080/v1", "local-model", None),
        rpc=FakeRpc(lambda m, p: "0x7a69"),
        address_book=settings.address_book,
        blocklist=settings.blocklist,
        policy=settings.policy,
        settings_path=str(sp),
        env_path=str(tmp_path / ".env"),
    )
    return session, bridge


class _Planned(Exception):
    """Raised by the test planner: the request got past the start and reached planning."""


def test_a_request_that_only_mentions_a_blocked_address_is_not_stopped_at_the_start(tmp_path: Path) -> None:
    from access_layer.front.tagger import tag_request

    sp = _settings(tmp_path, {"blocklist": BLOCK})
    assert load_settings(sp).blocklist == BLOCK
    session, _ = _session(tmp_path, sp)
    session.tagger = tag_request

    def planner(*a: Any, **k: Any) -> None:
        raise _Planned()

    session.planner = planner
    for text in (f"check if {MALLORY.lower()} is a valid address", f"send 0.1 ETH to {MALLORY}"):
        prompt = BridgePrompt(id="p", text=text, account=ACCOUNT, chain_id=31337)
        with pytest.raises(_Planned):
            session._execute_prompt("run-1", prompt)


def test_page_saves_the_blocklist_and_shows_it(tmp_path: Path) -> None:
    sp = _settings(tmp_path, {})
    session, bridge = _session(tmp_path, sp)
    session.apply_page_setup({"cloud_threshold": 10, "blocklist": BLOCK})
    assert session.blocklist == BLOCK
    assert bridge.runtime_setup["blocklist"] == BLOCK
    assert json.loads(sp.read_text())["blocklist"] == BLOCK
    with pytest.raises(ModuleError) as exc:
        session.apply_page_setup({"cloud_threshold": 10, "blocklist": ["not an address"]})
    assert exc.value.code == "bad_setup"
    assert session.blocklist == BLOCK


def test_settings_has_a_blocklist_tab_like_the_address_book() -> None:
    center = (WEB / "components" / "SettingsCenter.tsx").read_text(encoding="utf-8")
    assert '{ id: "blocklist", label: "Blocklist"' in center and 'showModule("blocklist")' in center
    panel = (WEB / "components" / "BlocklistPanel.tsx").read_text(encoding="utf-8")
    book = (WEB / "components" / "AddressBookPanel.tsx").read_text(encoding="utf-8")
    assert "Contact name" not in panel and "bl-new-name" not in panel  # addresses only, no names
    for cls in ("card setup-card", "kibo-inline-form kibo-add-token-form", "kibo-inline-field", "kibo-unsaved-badge"):
        assert cls in panel and cls in book  # the same design as the address book
    app = (WEB / "App.tsx").read_text(encoding="utf-8")
    assert "blocklistSlot={blocklistElement}" in app and "blocklistSectionRef" in app


def test_a_contact_whose_address_is_blocked_is_not_stopped_at_the_start(tmp_path: Path) -> None:
    """'what is nikhil's balance': Nikhil's address is blocked, but nothing is signed, so the run goes ahead.
    A send to Nikhil is stopped later, at the signing step, once the name is resolved to the address."""
    from access_layer.front.tagger import tag_request

    sp = _settings(tmp_path, {"blocklist": [MALLORY]})
    (tmp_path / "address_book.json").write_text(json.dumps({"Bob": BOB, "Nikhil": MALLORY}))
    settings = load_settings(sp)

    def planner(*a: Any, **k: Any) -> None:
        raise _Planned()

    session = AppSession(
        bridge=_Bridge(),
        tagger=tag_request,
        planner=planner,
        llm=lambda msgs: "",
        rpc=FakeRpc(lambda m, p: "0x7a69"),
        address_book=settings.address_book,
        blocklist=settings.blocklist,
        policy=settings.policy,
        settings_path=str(sp),
        env_path=str(tmp_path / ".env"),
    )
    assert not hasattr(session, "_refuse_blocklisted_contacts")
    for text in ("what is nikhil's balance", "pay 10 USDC to nikhil"):
        prompt = BridgePrompt(id="p", text=text, account=ACCOUNT, chain_id=31337)
        with pytest.raises(_Planned):
            session._execute_prompt("run-1", prompt)


def test_help_and_app_info_explain_the_blocklist_and_link_to_settings() -> None:
    from access_layer.app.app_info import build_static_app_info, help_link
    from access_layer.core.help_topics import HELP_TOPIC_IDS

    for topic in ("blocklist", "block-address", "blocklist-when"):
        assert topic in HELP_TOPIC_IDS
    doc = build_static_app_info()
    line = next(ln for ln in doc.splitlines() if ln.startswith("Blocklist:"))
    assert "Settings -> Blocklist" in line and help_link("blocklist") in line
    assert "valid" in line and MALLORY not in doc  # blocked addresses themselves are never listed
    help_ts = (WEB / "helpContent.ts").read_text(encoding="utf-8")
    assert 'const OPEN_BLOCKLIST: HelpLink = { category: "blocklist", label: "Open Blocklist" };' in help_ts
    assert help_ts.count("link: OPEN_BLOCKLIST") >= 3  # two answers and the blocklisted message
    result = (WEB / "components" / "ResultPanel.tsx").read_text(encoding="utf-8")
    assert 'error.code === "blocklisted" && onOpenBlocklistSettings' in result
    app = (WEB / "App.tsx").read_text(encoding="utf-8")
    assert 'onOpenBlocklistSettings={() => openSettingsCategory("blocklist")}' in app
