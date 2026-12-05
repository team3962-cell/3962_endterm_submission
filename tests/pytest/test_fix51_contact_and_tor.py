"""FIX51 tests for C10 (every named contact must be paid) and C13 (own-IP ask only for configured services)."""
from __future__ import annotations

import urllib.request
from typing import Any, Iterator

import pytest

from access_layer.core import ModuleError, PolicyConfig, TokenCap
from access_layer.dag import DictEntry, Node
from access_layer.net import transport as t
from access_layer.policy import check_plan_against_request
from access_layer.webfetch.fetch import make_fetcher

from fake_socks import FakeSocks, http_response

# ---------------------------------------------------------------------------
# C10: every named contact must be paid
# ---------------------------------------------------------------------------

ALICE = "0x1111111111111111111111111111111111111111"
BOB = "0x2222222222222222222222222222222222222222"
ADDRESS_BOOK = {"Alice": ALICE, "Bob": BOB}
POLICY = PolicyConfig(
    caps={
        "ETH": TokenCap(per_tx="1.0", per_request="1.0", per_recipient="1.0"),
        "USDC": TokenCap(per_tx="500", per_request="500", per_recipient="500"),
    }
)


def test_c10_two_contacts_second_replaced_by_doc_refused() -> None:
    """Pay Alice 0.001 ETH and pay Bob's share from invoice -> Bob replaced by doc_search must be refused."""
    user_text = "Pay Alice 0.001 ETH and pay Bob's share from document 1."
    entries = [
        DictEntry(placeholder="<name_1>", value="Alice", origins={"user"}),
        DictEntry(placeholder="<amount_1>", value="0.001", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
        DictEntry(placeholder="<name_2>", value="Bob", origins={"user"}),
    ]
    nodes = [
        Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[]),
        Node(id="n2", type="tool", call="send(<output_1>, <amount_1>, <currency_1>)", parents=["n1"]),
        Node(id="n3", type="tool", call='doc_search(<doc_1>, \'address\', "Bob payee address")', parents=[]),
        Node(id="n4", type="tool", call='doc_search(<doc_1>, \'amount\', "Bob share")', parents=[]),
        Node(id="n5", type="tool", call='doc_search(<doc_1>, \'currency\', "currency")', parents=[]),
        Node(id="n6", type="tool", call="send(<output_3>, <output_4>, <output_5>)", parents=["n3", "n4", "n5"]),
    ]
    with pytest.raises(ModuleError) as exc_info:
        check_plan_against_request(nodes, entries, user_text, policy=POLICY, address_book=ADDRESS_BOOK)
    assert exc_info.value.module == "policy.plan_request"
    assert exc_info.value.code == "contact_not_paid"
    assert exc_info.value.details.get("contact") == "Bob"
    assert "You named Bob" in exc_info.value.message
    assert "document 1" in exc_info.value.message
    assert "update Bob in your address book" in exc_info.value.message


def test_c10_two_contacts_both_paid_plus_doc_invoice_allowed() -> None:
    """Both Alice and Bob are paid, plus a separate document-address payment -> allowed."""
    user_text = "Pay Alice 0.001 ETH, pay Bob 0.002 ETH, and pay the invoice in document 1."
    entries = [
        DictEntry(placeholder="<name_1>", value="Alice", origins={"user"}),
        DictEntry(placeholder="<amount_1>", value="0.001", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
        DictEntry(placeholder="<name_2>", value="Bob", origins={"user"}),
        DictEntry(placeholder="<amount_2>", value="0.002", origins={"user"}),
        DictEntry(placeholder="<currency_2>", value="ETH", origins={"user"}),
    ]
    nodes = [
        Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[]),
        Node(id="n2", type="tool", call="send(<output_1>, <amount_1>, <currency_1>)", parents=["n1"]),
        Node(id="n3", type="tool", call="check_registry(<name_2>)", parents=[]),
        Node(id="n4", type="tool", call="send(<output_3>, <amount_2>, <currency_2>)", parents=["n3"]),
        Node(id="n5", type="tool", call='doc_search(<doc_1>, \'address\', "invoice payee")', parents=[]),
        Node(id="n6", type="tool", call='doc_search(<doc_1>, \'amount\', "invoice total")', parents=[]),
        Node(id="n7", type="tool", call='doc_search(<doc_1>, \'currency\', "invoice currency")', parents=[]),
        Node(id="n8", type="tool", call="send(<output_5>, <output_6>, <output_7>)", parents=["n5", "n6", "n7"]),
    ]
    check_plan_against_request(nodes, entries, user_text, policy=POLICY, address_book=ADDRESS_BOOK)


def test_c10_single_contact_replaced_by_doc_refused_with_guidance() -> None:
    """Single-contact document replacement is still refused and includes actionable guidance."""
    user_text = "Pay Bob from document 1."
    entries = [DictEntry(placeholder="<name_1>", value="Bob", origins={"user"})]
    nodes = [
        Node(id="n1", type="tool", call='doc_search(<doc_1>, \'address\', "payee address")', parents=[]),
        Node(id="n2", type="tool", call='doc_search(<doc_1>, \'amount\', "invoice total")', parents=[]),
        Node(id="n3", type="tool", call='doc_search(<doc_1>, \'currency\', "currency")', parents=[]),
        Node(id="n4", type="tool", call="send(<output_1>, <output_2>, <output_3>)", parents=["n1", "n2", "n3"]),
    ]
    with pytest.raises(ModuleError) as exc_info:
        check_plan_against_request(nodes, entries, user_text, policy=POLICY, address_book=ADDRESS_BOOK)
    assert exc_info.value.code == "contact_not_paid"
    assert exc_info.value.details.get("contact") == "Bob"
    assert "You named Bob, but this plan pays an address read from document 1 instead." in exc_info.value.message
    assert "update Bob in your address book" in exc_info.value.message


def test_c10_honest_pay_alice_and_attached_invoice_allowed() -> None:
    """Only Alice is named and Alice is paid; a separate invoice payment from document 1 is allowed."""
    user_text = "Pay Alice 0.001 ETH and pay the attached invoice."
    entries = [
        DictEntry(placeholder="<name_1>", value="Alice", origins={"user"}),
        DictEntry(placeholder="<amount_1>", value="0.001", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
    ]
    nodes = [
        Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[]),
        Node(id="n2", type="tool", call="send(<output_1>, <amount_1>, <currency_1>)", parents=["n1"]),
        Node(id="n3", type="tool", call='doc_search(<doc_1>, \'address\', "invoice payee")', parents=[]),
        Node(id="n4", type="tool", call='doc_search(<doc_1>, \'amount\', "invoice total")', parents=[]),
        Node(id="n5", type="tool", call='doc_search(<doc_1>, \'currency\', "invoice currency")', parents=[]),
        Node(id="n6", type="tool", call="send(<output_3>, <output_4>, <output_5>)", parents=["n3", "n4", "n5"]),
    ]
    check_plan_against_request(nodes, entries, user_text, policy=POLICY, address_book=ADDRESS_BOOK)


# ---------------------------------------------------------------------------
# C13: "Use my IP" only for configured services, never for arbitrary web pages
# ---------------------------------------------------------------------------

CLOUDFLARE_403 = http_response(403, b"<html><title>Forbidden</title></html>", {"Server": "cloudflare"})


@pytest.fixture
def socks_srv() -> Iterator[FakeSocks]:
    srv = FakeSocks()
    yield srv
    srv.close()


@pytest.fixture
def tor(socks_srv: FakeSocks) -> Iterator[FakeSocks]:
    t.configure(t.parse_network_settings({"mode": "tor", "socks": socks_srv.url, "own_ip_fallback": "ask"}))
    t.new_run_isolation()
    yield socks_srv
    t.configure(t.NetworkSettings(mode="direct"))


class _DirectStub:
    def __init__(self, calls: list[str]) -> None:
        self.calls = calls

    def open(self, req: urllib.request.Request, timeout: Any = None) -> Any:
        self.calls.append(req.full_url)
        return _Resp()


class _Resp:
    def read(self, *a: Any) -> bytes:
        return b"direct"

    def __enter__(self) -> "_Resp":
        return self

    def __exit__(self, *a: Any) -> None:
        return None


def test_c13_web_page_403_never_asks_or_goes_direct(tor: FakeSocks, monkeypatch: pytest.MonkeyPatch) -> None:
    """An arbitrary web page returning 403 over Tor must never ask for own IP and never open directly."""
    tor.responses = [CLOUDFLARE_403]
    direct: list[str] = []
    monkeypatch.setattr(t, "_direct_opener", lambda handlers: _DirectStub(direct))
    asked: list[tuple[str, str]] = []
    with t.run_scope(lambda host, purpose: asked.append((host, purpose)) or True, None):
        with pytest.raises(ModuleError) as exc_info:
            t.urlopen("http://attacker.example.test/page", timeout=5, purpose="web page")
    assert exc_info.value.code == "tor_blocked"
    assert "attacker.example.test doesn't allow Tor, so I skipped this page." in exc_info.value.message
    assert "Settings > Providers & Toolchain > Network" in exc_info.value.message
    assert asked == []
    assert direct == []
    assert len(tor.connects) == 2  # initial try + 1 new-circuit retry, never direct


def test_c13_unknown_purpose_403_never_asks_or_goes_direct(tor: FakeSocks, monkeypatch: pytest.MonkeyPatch) -> None:
    """Unknown purpose defaults to safe (never asks, never goes direct)."""
    tor.responses = [CLOUDFLARE_403]
    direct: list[str] = []
    monkeypatch.setattr(t, "_direct_opener", lambda handlers: _DirectStub(direct))
    asked: list[tuple[str, str]] = []
    with t.run_scope(lambda host, purpose: asked.append((host, purpose)) or True, None):
        with pytest.raises(ModuleError) as exc_info:
            t.urlopen("http://unknown.example.test/x", timeout=5, purpose="arbitrary content")
    assert exc_info.value.code == "tor_blocked"
    assert asked == []
    assert direct == []


def test_c13_configured_cloud_model_403_still_asks(tor: FakeSocks, monkeypatch: pytest.MonkeyPatch) -> None:
    """A configured service ('cloud model') returning 403 over Tor still asks the user as before."""
    tor.responses = [CLOUDFLARE_403]
    direct: list[str] = []
    monkeypatch.setattr(t, "_direct_opener", lambda handlers: _DirectStub(direct))
    asked: list[tuple[str, str]] = []
    with t.run_scope(lambda host, purpose: asked.append((host, purpose)) or True, None):
        with t.urlopen("http://api.example.test/v1/chat", timeout=5, purpose="cloud model") as resp:
            assert resp.read() == b"direct"
    assert asked == [("api.example.test", "cloud model")]
    assert direct == ["http://api.example.test/v1/chat"]


def test_c13_webfetch_make_fetcher_propagates_tor_blocked_without_asking(
    tor: FakeSocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    """make_fetcher (default purpose='web page') propagates tor_blocked with the user-facing message."""
    tor.responses = [CLOUDFLARE_403]
    direct: list[str] = []
    monkeypatch.setattr(t, "_direct_opener", lambda handlers: _DirectStub(direct))
    asked: list[tuple[str, str]] = []
    fetch = make_fetcher()
    with t.run_scope(lambda host, purpose: asked.append((host, purpose)) or True, None):
        with pytest.raises(ModuleError) as exc_info:
            fetch("http://blocked-site.example.test/article")
    assert exc_info.value.code == "tor_blocked"
    assert "blocked-site.example.test doesn't allow Tor, so I skipped this page." in exc_info.value.message
    assert asked == []
    assert direct == []
