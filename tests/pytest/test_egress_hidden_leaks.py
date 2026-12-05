"""Tests for FIX45: hidden leaks in 'What left this computer' (DNS, MetaMask, OA chat station)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import pytest

from access_layer.app import AppSession, EgressRecorder
from access_layer.app import oa_tickets
from access_layer.app.session import ModelOption
from access_layer.bridge import BridgePrompt
from access_layer.core import FakeRpc, ModuleError, PolicyConfig, SignRequest, TokenCap
from access_layer.front import make_llm, plan, tag_request
import access_layer.front.llm as front_llm

ACCOUNT = "0x1111111111111111111111111111111111111111"
ALICE = "0x2222222222222222222222222222222222222222"


class _FakeBridge:
    def __init__(
        self,
        prompts: list[BridgePrompt],
        *,
        submit_result: Optional[dict[str, Any]] = None,
    ) -> None:
        self._prompts = list(prompts)
        self._submit_result = submit_result or {
            "status": "success",
            "hash": "0x" + "aa" * 32,
            "receipt": {"status": "success", "blockNumber": "1", "gasUsed": "21000"},
        }
        self.statuses: list[tuple[str, str, dict[str, Any]]] = []
        self.run_records: list[tuple[str, dict[str, Any]]] = []

    def set_cloud_reader_available(self, available: bool) -> None:
        return None

    def next_prompt(self, timeout: Optional[float] = None) -> BridgePrompt:
        if not self._prompts:
            raise ModuleError("bridge", "stopped", "no more prompts")
        return self._prompts.pop(0)

    def begin_run(self, run_id: str, account: str, chain_id: int) -> None:
        return None

    def end_run(self, run_id: str) -> None:
        return None

    def forget_run(self, run_id: str) -> None:
        return None

    def cancel_reason(self, run_id: str) -> Optional[tuple[str, str]]:
        return None

    def send_status(self, run_id: str, phase: str, detail: dict[str, Any]) -> None:
        self.statuses.append((run_id, phase, detail))

    def send_run_record(self, run_id: str, record: dict[str, Any]) -> None:
        self.run_records.append((run_id, record))

    def ask_question(self, run_id: str, text: str, options: list[str]) -> Optional[str]:
        return "Approve" if "Approve" in options else (options[0] if options else None)

    def submit(self, run_id: str, node_id: str, sign_request: SignRequest) -> dict[str, Any]:
        return dict(self._submit_result)


def _base_policy() -> PolicyConfig:
    return PolicyConfig(
        caps={"ETH": TokenCap(per_request="5.0", per_recipient="5.0")},
        auto_approve_limit={},
        enabled_tools={"get_bal", "websearch", "doc_search", "check_registry", "send"},
    )


def _rpc_handler(method: str, params: list[Any]) -> Any:
    if method == "eth_chainId":
        return "0x7a69"
    if method == "eth_getBalance":
        return hex(2 * 10**18)
    if method == "eth_call":
        return "0x" + ("00" * 12) + ALICE[2:]
    if method == "eth_getTransactionCount":
        return "0x0"
    if method == "eth_gasPrice":
        return "0x3b9aca00"
    if method == "eth_estimateGas":
        return "0x5208"
    if method == "eth_blockNumber":
        return "0x1"
    if method == "eth_getTransactionReceipt":
        return {"status": "0x1", "blockNumber": "0x2", "gasUsed": "0x5208"}
    if method == "eth_getTransactionByHash":
        return {"from": ACCOUNT, "to": ALICE, "value": hex(10**17), "input": "0x"}
    raise AssertionError(f"unexpected RPC method {method}")


class _FakeHttpResponse:
    def __init__(self, body: str) -> None:
        self._data = body.encode("utf-8")
        self.status = 200

    def read(self) -> bytes:
        return self._data

    def __enter__(self) -> "_FakeHttpResponse":
        return self

    def __exit__(self, *args: Any) -> None:
        return None


def _patch_llm_http(monkeypatch: pytest.MonkeyPatch, responder: Any) -> None:
    def fake_open(req: Any, timeout: float = 0.0) -> _FakeHttpResponse:
        body = req.data.decode("utf-8") if req.data else "{}"
        parsed = json.loads(body)
        content = responder(req.full_url, parsed["messages"])
        return _FakeHttpResponse(json.dumps({"choices": [{"message": {"content": content}}]}))

    monkeypatch.setattr(front_llm._NO_REDIRECT_OPENER, "open", fake_open)


# ---------------------------------------------------------------------------
# 1. EgressRecorder.record_dns
# ---------------------------------------------------------------------------


def test_record_dns_dedupes_skips_loopback_and_scrubs() -> None:
    secret = "secret-token-xyz"
    rec = EgressRecorder(secrets=(secret,))

    # Loopback hosts never get a DNS row.
    rec.record_dns("127.0.0.1")
    rec.record_dns("localhost")
    rec.record_dns("[::1]")
    rec.record_dns("http://localhost:8080/v1")
    rec.record_dns("")
    assert rec.records == []

    # Distinct remote hosts get one row each (case-insensitive deduplication).
    rec.record_dns("api.example.com")
    rec.record_dns("API.EXAMPLE.COM")
    rec.record_dns("https://api.example.com/v1/chat")
    rec.record_dns(f"https://{secret}.host.example.org/path")

    dns_rows = [r for r in rec.to_dict()["records"] if r["kind"] == "dns"]
    assert len(dns_rows) == 2

    first = dns_rows[0]
    assert first["kind"] == "dns"
    assert first["host"] == "api.example.com"
    assert first["label"] == "DNS lookup (your DNS server)"
    assert first["disclosed"] == (
        "The site name, from your IP address (your DNS server, usually your router or internet provider)"
    )

    second = dns_rows[1]
    assert secret not in json.dumps(second)
    assert "[REDACTED]" in second["host"]
    assert "[REDACTED]" in second["sent"]


# ---------------------------------------------------------------------------
# 2. Cloud-model, search, and web-page runs produce DNS rows
# ---------------------------------------------------------------------------


def test_cloud_model_run_produces_dns_row(monkeypatch: pytest.MonkeyPatch) -> None:
    def responder(_url: str, _messages: list[dict[str, str]]) -> str:
        return (
            "action: dag\n"
            "thought: check balance\n"
            "nodes:\n"
            "  - id: n1\n"
            "    type: tool\n"
            "    call: \"get_bal(<currency_1>)\"\n"
            "    parents: []\n"
        )

    _patch_llm_http(monkeypatch, responder)
    local_llm = make_llm("http://127.0.0.1:8080/v1", "local-model", None)
    cloud_llm = make_llm("https://cloud.example.com/v1", "cloud-model", "sk-cloud-1")

    bridge = _FakeBridge(
        [BridgePrompt(id="p-cloud", text="check my ETH balance", account=ACCOUNT, chain_id=31337)]
    )
    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=plan,
        llm=local_llm,
        rpc=FakeRpc(_rpc_handler),
        address_book={},
        policy=_base_policy(),
        cloud_llm=cloud_llm,
        cloud_threshold=1,
        cloud_planner_ask=False,
        llm_is_local=True,
        secret_values=("sk-cloud-1",),
    )
    run_id = session.run_once()

    done_details = [d for rid, phase, d in bridge.statuses if rid == run_id and phase == "done"]
    assert len(done_details) == 1, bridge.statuses[-1]
    records = done_details[0]["egress"]["records"]
    dns_hosts = [r["host"] for r in records if r["kind"] == "dns"]
    assert "cloud.example.com" in dns_hosts
    # Run record also carries the DNS row.
    assert session.last_run_record is not None
    rr_dns = [r["host"] for r in session.last_run_record["external"]["egress"]["records"] if r["kind"] == "dns"]
    assert "cloud.example.com" in rr_dns


def test_search_and_web_page_runs_produce_dns_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    def responder(_url: str, messages: list[dict[str, str]]) -> str:
        joined = "\n".join(m["content"] for m in messages)
        if "find WETH address" in joined or "find token" in joined:
            return ALICE
        return (
            "action: dag\n"
            "thought: search and fetch\n"
            "nodes:\n"
            "  - id: n1\n"
            "    type: tool\n"
            "    call: \"websearch('weth mainnet', 'address', 'find WETH address')\"\n"
            "    parents: []\n"
            "  - id: n2\n"
            "    type: tool\n"
            "    call: \"websearch('https://etherscan.io/token/0x1', 'address', 'find token')\"\n"
            "    parents: []\n"
        )

    _patch_llm_http(monkeypatch, responder)
    local_llm = make_llm("http://127.0.0.1:8080/v1", "local-model", None)

    def fake_search(query: str) -> str:
        return f"WETH is {ALICE}"

    fake_search.endpoint = "https://html.duckduckgo.com/html/"  # type: ignore[attr-defined]

    def fake_fetch(url: str) -> str:
        return f"Token address is {ALICE}"

    bridge = _FakeBridge(
        [BridgePrompt(id="p-web", text="find weth address", account=ACCOUNT, chain_id=31337)]
    )
    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=plan,
        llm=local_llm,
        rpc=FakeRpc(_rpc_handler),
        address_book={},
        policy=_base_policy(),
        llm_is_local=True,
        search=fake_search,
        fetch_url=fake_fetch,
    )
    run_id = session.run_once()

    done_details = [d for rid, phase, d in bridge.statuses if rid == run_id and phase == "done"]
    assert len(done_details) == 1, bridge.statuses[-1]
    records = done_details[0]["egress"]["records"]
    dns_hosts = [r["host"] for r in records if r["kind"] == "dns"]
    assert "html.duckduckgo.com" in dns_hosts
    assert "etherscan.io" in dns_hosts
    # No loopback DNS rows.
    assert "127.0.0.1" not in dns_hosts


# ---------------------------------------------------------------------------
# 3. MetaMask wallet_rpc on rejection, none when no signing, receipt_source
# ---------------------------------------------------------------------------


def _send_eth_responder(_url: str, messages: list[dict[str, str]]) -> str:
    has_lookup = any(m["role"] == "user" and "<registry>" in m["content"] for m in messages)
    if not has_lookup:
        return 'action: lookup\ncalls: ["check_registry(<name_1>)"]\n'
    return (
        "action: dag\n"
        "thought: send eth\n"
        "nodes:\n"
        "  - id: n1\n"
        "    type: tool\n"
        "    call: \"send(<crypto_address_1>, <amount_1>, <currency_1>)\"\n"
        "    parents: []\n"
    )


def test_metamask_rejection_still_records_wallet_rpc(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_llm_http(monkeypatch, _send_eth_responder)
    local_llm = make_llm("http://127.0.0.1:8080/v1", "local-model", None)
    bridge = _FakeBridge(
        [BridgePrompt(id="p-rej", text="send 0.1 ETH to Alice", account=ACCOUNT, chain_id=31337)],
        submit_result={"status": "rejected", "error": "User rejected the request"},
    )
    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=plan,
        llm=local_llm,
        rpc=FakeRpc(_rpc_handler),
        address_book={"Alice": ALICE},
        policy=_base_policy(),
        llm_is_local=True,
    )
    run_id = session.run_once()

    err_details = [d for rid, phase, d in bridge.statuses if rid == run_id and phase == "error"]
    assert len(err_details) == 1
    records = err_details[0]["egress"]["records"]
    wallet_rpc_rows = [r for r in records if r["kind"] == "wallet_rpc"]
    assert len(wallet_rpc_rows) == 1
    assert "This app cannot route or hide this traffic." in wallet_rpc_rows[0]["disclosed"]
    assert "Infura" in wallet_rpc_rows[0]["disclosed"]
    # Rejected tx must not have a broadcast row.
    assert not any(r["kind"] == "wallet_broadcast" for r in records)


def test_run_without_signing_records_no_wallet_rpc(monkeypatch: pytest.MonkeyPatch) -> None:
    def responder(_url: str, _messages: list[dict[str, str]]) -> str:
        return (
            "action: dag\n"
            "thought: balance\n"
            "nodes:\n"
            "  - id: n1\n"
            "    type: tool\n"
            "    call: \"get_bal(<currency_1>)\"\n"
            "    parents: []\n"
        )

    _patch_llm_http(monkeypatch, responder)
    local_llm = make_llm("http://127.0.0.1:8080/v1", "local-model", None)
    bridge = _FakeBridge(
        [BridgePrompt(id="p-nosign", text="check my ETH balance", account=ACCOUNT, chain_id=31337)]
    )
    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=plan,
        llm=local_llm,
        rpc=FakeRpc(_rpc_handler),
        address_book={},
        policy=_base_policy(),
        llm_is_local=True,
    )
    run_id = session.run_once()

    done_details = [d for rid, phase, d in bridge.statuses if rid == run_id and phase == "done"]
    assert len(done_details) == 1
    records = done_details[0]["egress"]["records"]
    assert not any(r["kind"] == "wallet_rpc" for r in records)


def test_receipt_source_wallet_adds_receipt_watching_row_public_does_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_llm_http(monkeypatch, _send_eth_responder)
    local_llm = make_llm("http://127.0.0.1:8080/v1", "local-model", None)

    # receipt_source="wallet": signing wallet_rpc + receipt-watching wallet_rpc
    bridge_wallet = _FakeBridge(
        [BridgePrompt(id="p-rw", text="send 0.1 ETH to Alice", account=ACCOUNT, chain_id=31337)]
    )
    session_wallet = AppSession(
        bridge=bridge_wallet,
        tagger=tag_request,
        planner=plan,
        llm=local_llm,
        rpc=FakeRpc(_rpc_handler),
        address_book={"Alice": ALICE},
        policy=_base_policy(),
        llm_is_local=True,
        receipt_source="wallet",
    )
    run_id_w = session_wallet.run_once()
    done_w = [d for rid, phase, d in bridge_wallet.statuses if rid == run_id_w and phase == "done"][0]
    wallet_rows_w = [r for r in done_w["egress"]["records"] if r["kind"] == "wallet_rpc"]
    assert len(wallet_rows_w) == 2
    assert any("receipt" in r["purpose"].lower() for r in wallet_rows_w)
    assert any(r["kind"] == "wallet_broadcast" for r in done_w["egress"]["records"])

    # receipt_source="public": only signing wallet_rpc, no receipt-watching row
    bridge_pub = _FakeBridge(
        [BridgePrompt(id="p-rp", text="send 0.1 ETH to Alice", account=ACCOUNT, chain_id=31337)]
    )
    session_pub = AppSession(
        bridge=bridge_pub,
        tagger=tag_request,
        planner=plan,
        llm=local_llm,
        rpc=FakeRpc(_rpc_handler),
        address_book={"Alice": ALICE},
        policy=_base_policy(),
        llm_is_local=True,
        receipt_source="public",
    )
    run_id_p = session_pub.run_once()
    done_p = [d for rid, phase, d in bridge_pub.statuses if rid == run_id_p and phase == "done"][0]
    wallet_rows_p = [r for r in done_p["egress"]["records"] if r["kind"] == "wallet_rpc"]
    assert len(wallet_rows_p) == 1
    assert not any("receipt" in r["purpose"].lower() for r in wallet_rows_p)
    assert any(r["kind"] == "wallet_broadcast" for r in done_p["egress"]["records"])


# ---------------------------------------------------------------------------
# 4. OA chat station recording
# ---------------------------------------------------------------------------


def test_oa_request_key_records_station_host_and_dns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tickets_file = tmp_path / "tickets.json"
    tickets_file.write_text(
        json.dumps(
            {
                "data": {
                    "tickets": {
                        "active": [{"finalized_ticket": "tk_secret_one_12345", "status": "active"}],
                        "archived": [],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("OA_TICKETS_FILE", str(tickets_file))

    def fake_http(method: str, url: str, body: Any, timeout: float) -> tuple[int, Any]:
        return 200, {"key": "sk-or-ephemeral-999", "expires_at_unix": 9999999999}

    rec = EgressRecorder(secrets=("tk_secret_one_12345", "sk-or-ephemeral-999"))
    with oa_tickets.observe_station_calls(
        lambda url, purpose: rec.record_oa_station(url=url, purpose=purpose)
    ):
        lease = oa_tickets.request_unlinkable_key(tickets_file, http=fake_http)

    assert lease["key"] == "sk-or-ephemeral-999"
    records = rec.to_dict()["records"]
    station_rows = [r for r in records if r["kind"] == "oa_station"]
    assert len(station_rows) == 1
    assert station_rows[0]["host"] == "org.openanonymity.ai"
    assert station_rows[0]["disclosed"] == (
        "User IP address and a one-time payment ticket (not linked to your payment)"
    )
    assert "tk_secret_one_12345" not in json.dumps(records)
    assert "sk-or-ephemeral-999" not in json.dumps(records)
    assert any(r["kind"] == "dns" and r["host"] == "org.openanonymity.ai" for r in records)


def test_oa_session_run_records_station_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tickets_file = tmp_path / "tickets.json"
    tickets_file.write_text(
        json.dumps(
            {
                "data": {
                    "tickets": {
                        "active": [{"finalized_ticket": "tk_session_secret_999", "status": "active"}],
                        "archived": [],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("OA_TICKETS_FILE", str(tickets_file))
    monkeypatch.setattr(oa_tickets, "fetch_model_ticket_cost", lambda model, **kw: 1)
    monkeypatch.setattr(
        oa_tickets,
        "request_unlinkable_key",
        lambda ticket_file, **kw: {"key": "sk-or-session-key", "expires_at_unix": 9999999999},
    )

    def responder(_url: str, _messages: list[dict[str, str]]) -> str:
        return (
            "action: dag\n"
            "thought: balance\n"
            "nodes:\n"
            "  - id: n1\n"
            "    type: tool\n"
            "    call: \"get_bal(<currency_1>)\"\n"
            "    parents: []\n"
        )

    _patch_llm_http(monkeypatch, responder)
    local_opt = ModelOption(
        id="local",
        label="Local",
        kind="local",
        base_url="http://127.0.0.1:8080/v1",
        model="local-model",
    )
    zk_opt = ModelOption(
        id="zkapi-gemini",
        label="Gemini via OA chat",
        kind="oa",
        base_url="https://openrouter.ai/api/v1",
        model="google/gemini-2.5-flash",
        tickets_env="OA_TICKETS_FILE",
    )
    bridge = _FakeBridge(
        [BridgePrompt(id="p-zk", text="check my ETH balance", account=ACCOUNT, chain_id=31337)]
    )
    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=plan,
        llm=make_llm("http://127.0.0.1:8080/v1", "local-model", None),
        rpc=FakeRpc(_rpc_handler),
        address_book={},
        policy=_base_policy(),
        model_options=(local_opt, zk_opt),
        model_default="local",
        cloud_model_default="zkapi-gemini",
        cloud_threshold=1,
        cloud_planner_ask=False,
        llm_is_local=True,
    )
    run_id = session.run_once()

    done_details = [d for rid, phase, d in bridge.statuses if rid == run_id and phase == "done"]
    assert len(done_details) == 1, bridge.statuses[-1]
    records = done_details[0]["egress"]["records"]
    assert any(r["kind"] == "oa_station" and r["host"] == "org.openanonymity.ai" for r in records)
    assert any(r["kind"] == "dns" and r["host"] == "org.openanonymity.ai" for r in records)
    assert any(r["kind"] == "dns" and r["host"] == "openrouter.ai" for r in records)


# ---------------------------------------------------------------------------
# 5. Panel & state contract for new kinds and "not controlled by this app" tag
# ---------------------------------------------------------------------------


def test_panel_shows_new_kinds_and_not_controlled_tag() -> None:
    root = (Path(__file__).resolve().parents[2] / "source")
    panel_src = (root / "web" / "src" / "components" / "WhatLeftPanel.tsx").read_text(encoding="utf-8")
    state_src = (root / "web" / "src" / "state.ts").read_text(encoding="utf-8")
    types_src = (root / "web" / "src" / "types.ts").read_text(encoding="utf-8")

    assert "not controlled by this app" in panel_src
    assert '"dns"' in types_src
    assert '"oa_station"' in types_src
    assert 'kind === "dns"' in state_src
    assert 'kind === "oa_station"' in state_src


# ---------------------------------------------------------------------------
# FIX44 x FIX45: DNS rows and MetaMask rows when Tor is on
# ---------------------------------------------------------------------------


@pytest.fixture
def tor_mode():
    from access_layer.net import transport

    before = transport.current_settings()
    transport.configure(transport.NetworkSettings(mode="tor"))
    yield
    transport.configure(before)


def _kinds_hosts(rec: EgressRecorder) -> list[tuple[str, str]]:
    return [(r["kind"], r["host"]) for r in rec.to_dict()["records"]]


def test_dns_row_dropped_for_host_reached_through_tor(tor_mode: None) -> None:
    rec = EgressRecorder()
    rec.record_search(url="https://api.tavily.com/search", query="eth price")
    rec.note_route("api.tavily.com", "tor")
    rows = _kinds_hosts(rec)
    assert ("search", "api.tavily.com") in rows
    assert ("dns", "api.tavily.com") not in rows
    search = next(r for r in rec.to_dict()["records"] if r["kind"] == "search")
    assert search["route"] == "tor"
    assert "not yours" in search["disclosed"]


def test_dns_row_kept_when_any_request_to_host_used_own_ip(tor_mode: None) -> None:
    rec = EgressRecorder()
    rec.record_web_page(url="https://blocked.example.com/page")
    rec.note_route("blocked.example.com", "tor")
    rec.note_route("blocked.example.com", "own_ip")  # user said "Use my IP once"
    rec.note_route("blocked.example.com", "tor")  # a later Tor request does not hide it
    records = rec.to_dict()["records"]
    dns = [r for r in records if r["kind"] == "dns"]
    assert len(dns) == 1 and dns[0]["host"] == "blocked.example.com"
    assert dns[0]["route"] == "own_ip"


def test_dns_rows_kept_in_direct_mode() -> None:
    rec = EgressRecorder()
    rec.record_search(url="https://api.tavily.com/search", query="q")
    assert ("dns", "api.tavily.com") in _kinds_hosts(rec)


def test_metamask_row_says_not_routed_through_tor(tor_mode: None) -> None:
    rec = EgressRecorder()
    rec.record_wallet_rpc()
    row = rec.to_dict()["records"][0]
    assert row["not_routed_through_tor"] is True
    assert "Not routed through Tor" in row["disclosed"]
    assert "route" not in row
    # Calling to_dict twice must not repeat the sentence (records are copied, not mutated).
    again = rec.to_dict()["records"][0]
    assert again["disclosed"].count("Not routed through Tor") == 1


def test_metamask_row_has_no_tor_note_in_direct_mode() -> None:
    rec = EgressRecorder()
    rec.record_wallet_rpc()
    row = rec.to_dict()["records"][0]
    assert "not_routed_through_tor" not in row
    assert "Tor" not in row["disclosed"]
