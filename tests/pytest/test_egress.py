"""Tests for FIX19 outbound egress recording and "What left this computer" reporting."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Optional

import pytest

from access_layer.app import (
    MAX_RECORDS,
    MAX_SENT_CHARS,
    AppSession,
    EgressRecorder,
    extract_host,
    is_loopback_host,
)
from access_layer.bridge import BridgeAttachment, BridgePrompt
from access_layer.core import FakeRpc, ModuleError, PolicyConfig, SignRequest, TokenCap
from access_layer.front import make_llm, observe_llm_calls, plan, tag_request
import access_layer.front.llm as front_llm

ACCOUNT = "0x1111111111111111111111111111111111111111"
ALICE = "0x2222222222222222222222222222222222222222"


class _FakeBridge:
    def __init__(self, prompts: list[BridgePrompt]) -> None:
        self._prompts = list(prompts)
        self.statuses: list[tuple[str, str, dict[str, Any]]] = []
        self.cloud_reader_available: Optional[bool] = None

    def set_cloud_reader_available(self, available: bool) -> None:
        self.cloud_reader_available = available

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

    def ask_question(self, run_id: str, text: str, options: list[str]) -> Optional[str]:
        return "Approve" if "Approve" in options else (options[0] if options else None)

    def submit(self, run_id: str, node_id: str, sign_request: SignRequest) -> dict[str, Any]:
        return {
            "status": "success",
            "hash": "0x" + "aa" * 32,
            "receipt": {"status": "success", "blockNumber": "1", "gasUsed": "21000"},
        }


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


def _patch_llm_http(monkeypatch: pytest.MonkeyPatch, responder: Any) -> list[dict[str, Any]]:
    seen_requests: list[dict[str, Any]] = []

    def fake_open(req: Any, timeout: float = 0.0) -> _FakeHttpResponse:
        body = req.data.decode("utf-8") if req.data else "{}"
        parsed = json.loads(body)
        seen_requests.append(
            {
                "url": req.full_url,
                "headers": dict(req.header_items()),
                "body": parsed,
            }
        )
        content = responder(req.full_url, parsed["messages"])
        return _FakeHttpResponse(json.dumps({"choices": [{"message": {"content": content}}]}))

    monkeypatch.setattr(front_llm._NO_REDIRECT_OPENER, "open", fake_open)
    return seen_requests


def test_recorder_all_kinds_loopback_and_host_formats() -> None:
    rec = EgressRecorder(secrets=("sk-secret-value-1234",))

    assert is_loopback_host("127.0.0.1")
    assert is_loopback_host("localhost")
    assert is_loopback_host("[::1]")
    assert not is_loopback_host("generativelanguage.googleapis.com")
    assert extract_host("https://api.example.com:8443/v1/chat?foo=bar") == "api.example.com"

    # Loopback calls never add records; local models increment local_model_calls.
    rec.record_model(
        url="http://127.0.0.1:8080/v1",
        purpose="planning",
        messages=[{"role": "user", "content": "hi"}],
    )
    rec.record_model(
        url="http://[::1]:11434/v1",
        purpose="reading a document",
        messages=[{"role": "user", "content": "doc"}],
    )
    rec.record_web_page(url="http://localhost:8000/page")
    rec.record_rpc(url="http://127.0.0.1:8545", method="eth_chainId")
    assert rec.records == []
    assert rec.local_model_calls == 2

    # FL-085: a local search server (SearXNG) still sends the query on, so it IS recorded, with no DNS line.
    rec.record_search(url="http://127.0.0.1:9999/search", query="local search")
    assert len(rec.records) == 1
    local = rec.records[0]
    assert local["kind"] == "search" and "public search engines" in local["host"]
    assert "Search query" in local["disclosed"] and "User IP address" not in local["disclosed"]
    rec.records.clear()

    # Non-loopback entries for each kind.
    rec.record_model(
        url="https://generativelanguage.googleapis.com/v1beta/openai?secret=sk-secret-value-1234",
        purpose="planning",
        messages=[{"role": "user", "content": "send <amount_1> ETH to <name_1>"}],
    )
    rec.record_search(url="https://html.duckduckgo.com/html/", query="weth contract mainnet")
    rec.record_web_page(url="https://etherscan.io/token/0xabc?tab=code")
    rec.record_rpc(url="https://rpc.example.org/v1/secretpath", method="eth_chainId")
    rec.record_rpc(url="https://rpc.example.org/v1/secretpath", method="eth_getBalance")
    rec.record_rpc(url="https://rpc.example.org/v1/secretpath", method="eth_getBalance")

    payload = rec.to_dict()
    assert payload["local_model_calls"] == 2
    records = payload["records"]
    non_dns = [r for r in records if r["kind"] != "dns"]
    dns_rows = [r for r in records if r["kind"] == "dns"]
    assert len(non_dns) == 4
    assert [r["host"] for r in dns_rows] == [
        "generativelanguage.googleapis.com",
        "html.duckduckgo.com",
        "etherscan.io",
        "rpc.example.org",
    ]

    assert non_dns[0]["kind"] == "cloud_model"
    assert non_dns[0]["host"] == "generativelanguage.googleapis.com"
    assert non_dns[0]["purpose"] == "planning"
    assert "<name_1>" in non_dns[0]["sent"]
    assert "<amount_1>" in non_dns[0]["sent"]
    assert "Alice" not in non_dns[0]["sent"]
    assert "sk-secret-value-1234" not in json.dumps(records)

    assert non_dns[1] == {
        "kind": "search",
        "host": "html.duckduckgo.com",
        "purpose": "search",
        "sent": "weth contract mainnet",
        "source": "access_layer",
        "disclosed": "User IP address and search query",
    }
    assert non_dns[2] == {
        "kind": "web_page",
        "host": "https://etherscan.io/token/0xabc?tab=code",
        "purpose": "reading a web page",
        "sent": "https://etherscan.io/token/0xabc?tab=code",
        "source": "access_layer",
        "disclosed": "User IP address and requested URL",
    }
    assert non_dns[3] == {
        "kind": "rpc",
        "host": "rpc.example.org",
        "purpose": "chain",
        "sent": "3 calls: eth_chainId, eth_getBalance",
        "source": "access_layer",
        "disclosed": "User IP address, account address, and RPC read calls",
    }

    log_info = rec.log_summary()
    assert log_info == {
        "record_count": 8,
        "local_model_calls": 2,
        "hosts": [
            "generativelanguage.googleapis.com",
            "html.duckduckgo.com",
            "etherscan.io",
            "rpc.example.org",
        ],
    }
    assert "weth contract mainnet" not in json.dumps(log_info)
    assert "tab=code" not in json.dumps(log_info)


def test_recorder_truncation_at_20k_and_50_record_cap() -> None:
    rec = EgressRecorder()
    long_text = "x" * (MAX_SENT_CHARS + 345)
    rec.record_search(url="https://html.duckduckgo.com/html/", query=long_text)

    first = rec.records[0]
    assert len(first["sent"]) == MAX_SENT_CHARS
    assert first["truncated"] is True
    assert first["original_length"] == MAX_SENT_CHARS + 345

    for idx in range(MAX_RECORDS + 10):
        rec.record_web_page(url=f"https://example.org/p/{idx}")

    assert len(rec.records) == MAX_RECORDS


def test_make_llm_egress_observer_excludes_api_key_and_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    secret_key = "sk-live-do-not-record-999"
    seen_http = _patch_llm_http(monkeypatch, lambda _url, _msgs: "ok")
    llm = make_llm("https://api.example.com/v1", "gpt-test", secret_key)

    rec = EgressRecorder(secrets=(secret_key,))
    with observe_llm_calls(
        lambda *, url, messages, slot=None, purpose=None: rec.record_model(
            url=url, purpose=purpose or "planning", messages=messages
        )
    ):
        reply = llm([{"role": "user", "content": "check balance of <name_1>"}])

    assert reply == "ok"
    assert len(seen_http) == 1
    assert seen_http[0]["headers"]["Authorization"] == f"Bearer {secret_key}"

    serialized = json.dumps(rec.to_dict())
    assert secret_key not in serialized
    assert "Authorization" not in serialized
    assert "Bearer" not in serialized
    assert rec.records[0]["host"] == "api.example.com"
    assert "<name_1>" in rec.records[0]["sent"]


def test_app_cloud_planner_done_carries_masked_messages_and_safe_log(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    secret_key = "sk-cloud-key-secret-111"

    def responder(url: str, messages: list[dict[str, str]]) -> str:
        if "127.0.0.1" in url:
            return "not valid yaml"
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

    _patch_llm_http(monkeypatch, responder)
    local_llm = make_llm("http://127.0.0.1:8080/v1", "local-model", None)
    cloud_llm = make_llm("https://cloud.example.com/v1", "cloud-model", secret_key)

    bridge = _FakeBridge(
        [BridgePrompt(id="p1", text="send 0.1 ETH to Alice", account=ACCOUNT, chain_id=31337)]
    )
    caplog.set_level(logging.INFO, logger="access_layer.app")

    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=plan,
        llm=local_llm,
        rpc=FakeRpc(_rpc_handler),
        address_book={"Alice": ALICE},
        policy=_base_policy(),
        cloud_llm=cloud_llm,
        # The cloud model plans because the score reaches the threshold (Local planner mode no
        # longer switches to the cloud when the local model fails).
        cloud_threshold=1,
        cloud_planner_ask=False,
        llm_is_local=True,
        secret_values=(secret_key,),
    )
    run_id = session.run_once()

    done_details = [d for rid, phase, d in bridge.statuses if rid == run_id and phase == "done"]
    assert len(done_details) == 1, bridge.statuses[-1]
    egress = done_details[0]["egress"]
    assert egress["local_model_calls"] == 0  # at the threshold the request goes straight to the cloud
    assert any(r["kind"] == "cloud_model" for r in egress["records"])

    cloud_rec = next(r for r in egress["records"] if r["kind"] == "cloud_model")
    assert cloud_rec["host"] == "cloud.example.com"
    assert cloud_rec["purpose"] == "planning"
    assert "<name_1>" in cloud_rec["sent"]
    assert "Alice" not in cloud_rec["sent"]
    assert ALICE not in cloud_rec["sent"]
    assert secret_key not in json.dumps(egress)

    app_logs = "\n".join(r.getMessage() for r in caplog.records if "egress:" in r.getMessage())
    assert "records=" in app_logs
    assert "cloud.example.com" in app_logs
    assert "local_model_calls=" in app_logs
    assert "check balance of" not in app_logs
    assert secret_key not in app_logs


def test_app_local_only_run_done_has_empty_records_and_local_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def responder(_url: str, messages: list[dict[str, str]]) -> str:
        has_lookup = any(m["role"] == "user" and "<registry>" in m["content"] for m in messages)
        if not has_lookup:
            return 'action: lookup\ncalls: ["check_registry(<name_1>)"]\n'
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
        [BridgePrompt(id="p1", text="check Alice ETH balance", account=ACCOUNT, chain_id=31337)]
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

    done_details = [d for rid, phase, d in bridge.statuses if rid == run_id and phase == "done"]
    assert len(done_details) == 1, bridge.statuses[-1]
    assert done_details[0]["egress"]["records"] == []
    assert done_details[0]["egress"]["local_model_calls"] == 2


def test_app_error_run_carries_pre_failure_records(monkeypatch: pytest.MonkeyPatch) -> None:
    def responder(_url: str, _messages: list[dict[str, str]]) -> str:
        return (
            "action: dag\n"
            "thought: fail on search\n"
            "nodes:\n"
            "  - id: n1\n"
            "    type: tool\n"
            "    call: \"websearch('https://etherscan.io/token/0x1', 'address', 'find token')\"\n"
            "    parents: []\n"
        )

    _patch_llm_http(monkeypatch, responder)
    cloud_llm = make_llm("https://planner.example.com/v1", "cloud-model", "sk-planner-1")

    def failing_fetch(url: str) -> str:
        raise ModuleError("webfetch", "fetch_failed", f"blocked fetch of {url}")

    bridge = _FakeBridge(
        [BridgePrompt(id="p1", text="look up token", account=ACCOUNT, chain_id=31337)]
    )
    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=plan,
        llm=cloud_llm,
        rpc=FakeRpc(_rpc_handler),
        address_book={},
        policy=_base_policy(),
        llm_is_local=False,
        allow_remote_extractor=True,
        fetch_url=failing_fetch,
        secret_values=("sk-planner-1",),
    )
    run_id = session.run_once()

    err_details = [d for rid, phase, d in bridge.statuses if rid == run_id and phase == "error"]
    assert len(err_details) == 1
    egress = err_details[0]["egress"]
    non_dns = [r for r in egress["records"] if r["kind"] != "dns"]
    assert [r["kind"] for r in non_dns] == ["cloud_model", "web_page"]
    assert non_dns[0]["host"] == "planner.example.com"
    assert non_dns[1]["host"] == "https://etherscan.io/token/0x1"
    assert [r["host"] for r in egress["records"] if r["kind"] == "dns"] == [
        "planner.example.com",
        "etherscan.io",
    ]


def test_app_search_web_page_cloud_reader_and_remote_rpc(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def responder(url: str, messages: list[dict[str, str]]) -> str:
        if "127.0.0.1" in url:
            return (
                "action: dag\n"
                "thought: search web and read doc\n"
                "nodes:\n"
                "  - id: n1\n"
                "    type: tool\n"
                "    call: \"websearch('weth mainnet', 'address', 'find WETH address')\"\n"
                "    parents: []\n"
                "  - id: n2\n"
                "    type: tool\n"
                "    call: \"doc_search(<doc_1>, 'text', 'who is payee')\"\n"
                "    parents: []\n"
            )
        joined = "\n".join(m["content"] for m in messages)
        if "find WETH address" in joined:
            return ALICE
        return "Alice"

    _patch_llm_http(monkeypatch, responder)
    local_llm = make_llm("http://127.0.0.1:8080/v1", "local-model", None)
    cloud_llm = make_llm("https://reader.example.org/v1", "cloud-reader", "sk-reader-key")

    def fake_search(query: str) -> str:
        return f"WETH token contract is {ALICE} on mainnet."

    fake_search.endpoint = "https://html.duckduckgo.com/html/"  # type: ignore[attr-defined]

    prompt = BridgePrompt(
        id="p1",
        text="find weth address, read doc, resolve alice.eth",
        account=ACCOUNT,
        chain_id=31337,
        reader="cloud",
        attachments=(BridgeAttachment(kind="doc", mime="text/plain", data=b"Payee is Alice"),),
    )
    bridge = _FakeBridge([prompt])
    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=plan,
        llm=local_llm,
        rpc=FakeRpc(_rpc_handler),
        rpc_url="https://eth-rpc.example.net/v1/my-key",
        address_book={},
        policy=_base_policy(),
        cloud_llm=cloud_llm,
        llm_is_local=True,
        search=fake_search,
        secret_values=("sk-reader-key",),
    )
    run_id = session.run_once()

    done_details = [d for rid, phase, d in bridge.statuses if rid == run_id and phase == "done"]
    assert len(done_details) == 1, bridge.statuses[-1]
    egress = done_details[0]["egress"]
    assert egress["local_model_calls"] == 1

    records = egress["records"]
    kinds_and_purposes = [(r["kind"], r["purpose"]) for r in records]
    assert ("rpc", "chain") in kinds_and_purposes
    assert ("search", "search") in kinds_and_purposes
    assert ("cloud_model", "reading a web page") in kinds_and_purposes
    assert ("cloud_model", "reading a document") in kinds_and_purposes

    rpc_rec = next(r for r in records if r["kind"] == "rpc")
    assert rpc_rec["host"] == "eth-rpc.example.net"
    assert "eth_chainId" in rpc_rec["sent"]
    assert "eth_call" in rpc_rec["sent"]
    assert "my-key" not in rpc_rec["host"]


def test_web_what_left_panel_contract_and_plain_text_rendering() -> None:
    root = (Path(__file__).resolve().parents[2] / "source")
    panel_src = (root / "web" / "src" / "components" / "WhatLeftPanel.tsx").read_text(encoding="utf-8")
    state_src = (root / "web" / "src" / "state.ts").read_text(encoding="utf-8")

    assert "dangerouslySetInnerHTML" not in panel_src
    assert "innerHTML" not in panel_src
    assert "What left this computer" in panel_src
    assert "Available when the run finishes." in state_src
    assert "Nothing left this computer. Planning ran on this computer's model" in state_src
    assert "Sent to:" in state_src
    # 051fe1f/5a851a5 (teammate): the panel is an outbound-log table; each row shows the exact text sent.
    assert "<th>Payload / Sent</th>" in panel_src and "Exact text sent to" in panel_src
    assert "This includes the text of your document or the web page." in panel_src
    assert "useState(false)" in panel_src


def test_recorder_preserves_30k_cloud_prompt_with_user_block() -> None:
    rec = EgressRecorder()
    sys_prompt = "s" * 30_000
    rec.record_model(
        url="https://api.example.com/v1/chat/completions",
        purpose="planning",
        messages=[
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": "<user>send <amount_1> ETH to <name_1></user>"},
        ],
    )
    model_records = [r for r in rec.records if r["kind"] == "cloud_model"]
    assert len(model_records) == 1
    entry = model_records[0]
    assert "truncated" not in entry
    assert "<user>send <amount_1> ETH to <name_1></user>" in entry["sent"]


def test_egress_log_lines_use_the_tor_wording(caplog):
    # 5 Dec: the app log printed the raw records ("User IP address", plus a local DNS line) for pages fetched over
    # Tor; it now logs what the egress panel shows.
    from access_layer.app.session import AppSession

    rec = EgressRecorder()
    rec.record_web_page(url="https://onramp.money/")
    rec.record_dns("onramp.money")
    rec.note_route("onramp.money", "tor")
    with caplog.at_level(logging.INFO, logger="access_layer.app"):
        AppSession._log_egress_summary(None, "run-x", "done", rec)  # type: ignore[arg-type]
    lines = [r.getMessage() for r in caplog.records if "egress item" in r.getMessage()]
    assert lines and all("route=tor" in ln and "Tor exit IP address" in ln for ln in lines)
    assert not any("User IP address" in ln or " dns " in ln for ln in lines)
