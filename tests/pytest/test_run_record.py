"""Tests for F4 run record recording, redaction, egress disclosures, and settings."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Optional

import pytest

from access_layer.app import AppSession, EgressRecorder, load_settings
from access_layer.bridge import BridgePrompt
from access_layer.core import FakeRpc, ModuleError, PolicyConfig, SignRequest, TokenCap
from access_layer.dag import DictEntry, Node
from access_layer.front import plan, tag_request

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
ALICE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"


class _FakeBridge:
    def __init__(
        self,
        prompts: list[BridgePrompt],
        *,
        on_submit: Optional[Callable[[str, str, SignRequest], dict[str, Any]]] = None,
        on_question: Optional[Callable[[str, str, list[str]], Optional[str]]] = None,
    ) -> None:
        self._prompts = list(prompts)
        self.on_submit = on_submit
        self.on_question = on_question
        self.statuses: list[tuple[str, str, dict[str, Any]]] = []
        self.previews: list[tuple[str, str, Any]] = []
        self.run_records: list[tuple[str, dict[str, Any]]] = []
        self._cancel_reasons: dict[str, tuple[str, str]] = {}

    def next_prompt(self, timeout: Optional[float] = None) -> BridgePrompt:
        if not self._prompts:
            raise ModuleError("bridge", "stopped", "no more prompts")
        return self._prompts.pop(0)

    def begin_run(self, run_id: str, account: Optional[str] = None, chain_id: Optional[int] = None) -> None:
        pass

    def end_run(self, run_id: str) -> None:
        pass

    def forget_run(self, run_id: str) -> None:
        pass

    def cancel_reason(self, run_id: str) -> Optional[tuple[str, str]]:
        return self._cancel_reasons.get(run_id)

    def set_cancelled(self, run_id: str, code: str, msg: str) -> None:
        self._cancel_reasons[run_id] = (code, msg)

    def send_status(self, run_id: str, phase: str, detail: Optional[dict[str, Any]] = None) -> None:
        self.statuses.append((run_id, phase, detail or {}))

    def ask_question(self, run_id: str, text: str, options: list[str]) -> Optional[str]:
        if self.on_question:
            return self.on_question(run_id, text, options)
        return options[0] if options else None

    def submit(self, run_id: str, node_id: str, sign_request: SignRequest) -> dict[str, Any]:
        if self.on_submit:
            return self.on_submit(run_id, node_id, sign_request)
        tx_hash = "0x" + "bb" * 32
        if sign_request.tx is not None:
            _TX_STORE[tx_hash] = {
                "from": ACCOUNT,
                "to": sign_request.tx["to"],
                "value": sign_request.tx["value"],
                "input": sign_request.tx["data"],
            }
        return {
            "status": "success",
            "hash": tx_hash,
            "receipt": {"status": "success", "blockNumber": "1", "gasUsed": "21000"},
        }

    def send_preview_card(self, run_id: str, step_id: str, sign_request: SignRequest, step_num: int) -> None:
        self.previews.append((run_id, "card", {"step_id": step_id, "step_num": step_num}))

    def send_preview_totals(self, run_id: str, totals: list[str]) -> None:
        self.previews.append((run_id, "totals", totals))

    def send_run_record(self, run_id: str, record: dict[str, Any]) -> None:
        self.run_records.append((run_id, record))


_TX_STORE: dict[str, Any] = {}


def _rpc_handler(method: str, params: list[Any]) -> Any:
    if method == "eth_chainId":
        return "0x7a69"  # 31337
    if method == "eth_getBalance":
        return hex(10 * 10**18)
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
        stored = _TX_STORE.get(params[0])
        if stored is not None:
            return stored
        return {"from": ACCOUNT, "to": ALICE, "value": hex(10**16), "input": "0x"}
    if method == "eth_call":
        return "0x" + "00" * 32
    raise AssertionError(f"unexpected RPC method {method}")


def _test_policy() -> PolicyConfig:
    return PolicyConfig(
        caps={"ETH": TokenCap(per_request="5.0", per_recipient="5.0")},
        auto_approve_limit={},
        enabled_tools={"get_bal", "websearch", "doc_search", "check_registry", "send"},
    )


def _make_send_plan(tagged: Any, book: dict[str, str], *args: Any, **kwargs: Any) -> Any:
    from dataclasses import dataclass
    crypto_ph = "<crypto_address_1>"
    contact_name = next((e.value for e in tagged.entries if e.placeholder == "<name_1>"), "Alice")
    addr = book.get(contact_name, ALICE)
    entries = list(tagged.entries) + [
        DictEntry(placeholder=crypto_ph, value=addr, origins={"address_book"})
    ]
    nodes = [
        Node(id="n1", type="tool", call=f"send({crypto_ph}, <amount_1>, <currency_1>)", parents=[])
    ]
    @dataclass
    class _PlanRes:
        nodes: list[Node]
        entries: list[DictEntry]
        transcript: list[dict[str, str]]
        used: str = "local"
        complexity: int = 0
    return _PlanRes(nodes=nodes, entries=entries, transcript=[])


def test_settings_run_record_dir_opt_in(tmp_path: Path) -> None:
    """run_record_dir is an opt-in setting that rejects non-string/unknown keys."""
    settings_file = tmp_path / "app_settings.json"
    book_file = tmp_path / "address_book.json"
    book_file.write_text(json.dumps({"Alice": ALICE}), encoding="utf-8")
    policy_file = tmp_path / "policy.json"
    policy_file.write_text(json.dumps({"caps": {"ETH": {"per_request": "5.0", "per_recipient": "5.0"}}}), encoding="utf-8")

    # Default is None
    settings_file.write_text(
        json.dumps({
            "rpc": "http://127.0.0.1:8545",
            "address_book": "address_book.json",
            "policy": "policy.json",
            "llm": {"base_url": "http://127.0.0.1:8080/v1", "model": "local-model"},
        }),
        encoding="utf-8",
    )
    loaded = load_settings(settings_file)
    assert getattr(loaded, "run_record_dir", None) is None

    # Opt-in with relative path resolves
    records_dir = tmp_path / "my_records"
    settings_file.write_text(
        json.dumps({
            "rpc": "http://127.0.0.1:8545",
            "address_book": "address_book.json",
            "policy": "policy.json",
            "llm": {"base_url": "http://127.0.0.1:8080/v1", "model": "local-model"},
            "run_record_dir": "my_records",
        }),
        encoding="utf-8",
    )
    loaded2 = load_settings(settings_file)
    assert getattr(loaded2, "run_record_dir", None) == str(records_dir)

    # Bad type is rejected
    settings_file.write_text(
        json.dumps({
            "rpc": "http://127.0.0.1:8545",
            "address_book": "address_book.json",
            "policy": "policy.json",
            "llm": {"base_url": "http://127.0.0.1:8080/v1", "model": "local-model"},
            "run_record_dir": 123,
        }),
        encoding="utf-8",
    )
    with pytest.raises(ModuleError) as exc_info:
        load_settings(settings_file)
    assert exc_info.value.code == "bad_settings"


def test_records_written_for_all_five_outcomes_and_schema(tmp_path: Path) -> None:
    """One record written per outcome type (done, error, denied, cancelled, preview) matching RUN_RECORD.md."""
    records_dir = tmp_path / "runs"
    records_dir.mkdir()
    rpc = FakeRpc(_rpc_handler)
    address_book = {"Alice": ALICE}
    policy = _test_policy()

    def make_session(bridge: _FakeBridge) -> AppSession:
        return AppSession(
            bridge=bridge,
            tagger=tag_request,
            planner=_make_send_plan,
            llm=lambda msgs: "",
            rpc=rpc,
            address_book=address_book,
            policy=policy,
            run_record_dir=str(records_dir),
            ask_before_every_signing=True,
        )

    # 1. Done (signed)
    bridge_done = _FakeBridge([BridgePrompt(id="p1", text="send 0.01 ETH to Alice", account=ACCOUNT, chain_id=31337)])
    sess_done = make_session(bridge_done)
    run_id_done = sess_done.run_once()

    done_file = records_dir / f"{run_id_done}.json"
    assert done_file.is_file(), f"Expected run record file {done_file} to exist"
    rec_done = json.loads(done_file.read_text(encoding="utf-8"))
    assert rec_done["schema"] == "run_record/1"
    assert rec_done["id"] == run_id_done
    assert rec_done["observed"]["outcome"] in ("done", "signed")
    assert len(rec_done["signed"]) == 1

    # Check required RUN_RECORD.md schema keys
    required_keys = {
        "schema", "id", "started_at", "duration_ms", "request", "model_inputs",
        "proposed", "reader_inputs", "authorised", "signed", "external",
        "logs", "warnings", "observed", "statuses",
    }
    assert required_keys.issubset(set(rec_done.keys()))

    # 2. Preview
    bridge_prev = _FakeBridge([BridgePrompt(id="p2", text="send 0.01 ETH to Alice", account=ACCOUNT, chain_id=31337, preview=True)])
    sess_prev = make_session(bridge_prev)
    run_id_prev = sess_prev.run_once()

    prev_file = records_dir / f"{run_id_prev}.json"
    assert prev_file.is_file()
    rec_prev = json.loads(prev_file.read_text(encoding="utf-8"))
    assert rec_prev["schema"] == "run_record/1"
    assert rec_prev["observed"]["outcome"] in ("preview", "previewed")
    assert rec_prev["signed"] == []  # Preview has nothing signed
    assert len(rec_prev["previews"]) > 0

    # 3. Denied
    bridge_denied = _FakeBridge(
        [BridgePrompt(id="p3", text="send 0.01 ETH to Alice", account=ACCOUNT, chain_id=31337)],
        on_submit=lambda _r, _n, _sr: {"status": "denied", "error": "user denied"},
    )
    sess_denied = AppSession(
        bridge=bridge_denied,
        tagger=tag_request,
        planner=_make_send_plan,
        llm=lambda msgs: "",
        rpc=rpc,
        address_book=address_book,
        policy=policy,
        run_record_dir=str(records_dir),
    )
    # Simulate step denial
    bridge_denied.on_submit = lambda r, n, sr: {"status": "denied", "error": "user rejected"}
    run_id_denied = sess_denied.run_once()
    denied_file = records_dir / f"{run_id_denied}.json"
    assert denied_file.is_file()
    rec_denied = json.loads(denied_file.read_text(encoding="utf-8"))
    assert rec_denied["schema"] == "run_record/1"
    assert rec_denied["observed"]["outcome"] in ("denied", "error", "refused")

    # 4. Error (e.g. static check / plan failure)
    bridge_err = _FakeBridge([BridgePrompt(id="p4", text="send 0.01 ETH to Alice", account=ACCOUNT, chain_id=31337)])
    sess_err = AppSession(
        bridge=bridge_err,
        tagger=tag_request,
        planner=lambda *args, **kwargs: (_ for _ in ()).throw(ModuleError("front.planner", "plan_failed", "failed to plan")),
        llm=lambda msgs: "",
        rpc=rpc,
        address_book=address_book,
        policy=policy,
        run_record_dir=str(records_dir),
    )
    run_id_err = sess_err.run_once()
    err_file = records_dir / f"{run_id_err}.json"
    assert err_file.is_file()
    rec_err = json.loads(err_file.read_text(encoding="utf-8"))
    assert rec_err["schema"] == "run_record/1"
    assert rec_err["observed"]["outcome"] in ("error", "refused")

    # 5. Cancelled
    bridge_cancel = _FakeBridge([BridgePrompt(id="p5", text="send 0.01 ETH to Alice", account=ACCOUNT, chain_id=31337)])
    sess_cancel = AppSession(
        bridge=bridge_cancel,
        tagger=tag_request,
        planner=_make_send_plan,
        llm=lambda msgs: "",
        rpc=rpc,
        address_book=address_book,
        policy=policy,
        run_record_dir=str(records_dir),
    )
    # Set cancel reason before submit
    def cancel_on_submit(r: str, n: str, sr: SignRequest) -> dict[str, Any]:
        bridge_cancel.set_cancelled(r, "user_cancelled", "User clicked cancel")
        raise ModuleError("app", "run_cancelled", "User clicked cancel")
    bridge_cancel.on_submit = cancel_on_submit
    run_id_cancel = sess_cancel.run_once()
    cancel_file = records_dir / f"{run_id_cancel}.json"
    assert cancel_file.is_file()
    rec_cancel = json.loads(cancel_file.read_text(encoding="utf-8"))
    assert rec_cancel["schema"] == "run_record/1"
    assert rec_cancel["observed"]["outcome"] in ("cancelled", "error")


def test_scrubbing_never_leaks_contact_name_address_or_amount(tmp_path: Path) -> None:
    """A contact name, address or amount typed by the user never appears in the run record file."""
    records_dir = tmp_path / "scrub_test"
    records_dir.mkdir()
    rpc = FakeRpc(_rpc_handler)
    contact_name = "AliceSpecialContact"
    contact_addr = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
    typed_amount = "1.987654"
    address_book = {contact_name: contact_addr}
    policy = _test_policy()

    bridge = _FakeBridge([
        BridgePrompt(
            id="p6",
            text=f"send {typed_amount} ETH to {contact_name}",
            account=ACCOUNT,
            chain_id=31337,
        )
    ])
    sess = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=_make_send_plan,
        llm=lambda msgs: "",
        rpc=rpc,
        address_book=address_book,
        policy=policy,
        run_record_dir=str(records_dir),
        ask_before_every_signing=True,
    )
    run_id = sess.run_once()
    record_file = records_dir / f"{run_id}.json"
    assert record_file.is_file()
    file_content = record_file.read_text(encoding="utf-8")

    # Verification: NONE of the user-typed sensitive tokens appear in the file
    assert contact_name not in file_content
    assert contact_name.lower() not in file_content.lower()
    assert contact_addr not in file_content
    assert contact_addr.lower() not in file_content
    assert typed_amount not in file_content

    # Placeholders DO appear
    assert "<name_1>" in file_content
    assert "<amount_1>" in file_content

    # Also check bridge receives scrubbed run_record
    assert len(bridge.run_records) > 0
    run_record_on_bridge = bridge.run_records[-1][1]
    assert run_record_on_bridge is not None
    json_bridge = json.dumps(run_record_on_bridge)
    assert contact_name not in json_bridge
    assert contact_addr not in json_bridge
    assert typed_amount not in json_bridge


def test_ip_host_disclosure_appears_in_egress_for_web_fetch() -> None:
    """IP/host disclosure appears in egress for a web fetch and distinguishes access-layer sent vs wallet."""
    rec = EgressRecorder()
    rec.record_web_page(url="https://etherscan.io/token/0x123")
    rec.record_search(url="https://html.duckduckgo.com/html/", query="test query")
    rec.record_rpc(url="https://rpc.example.org", method="eth_getBalance")

    d = rec.to_dict()
    records = d["records"]
    assert len(records) >= 3

    web_rec = next(r for r in records if r["kind"] == "web_page")
    assert "disclosed" in web_rec
    # Disclosure must mention IP and URL / host
    assert "ip" in web_rec["disclosed"].lower()
    assert "url" in web_rec["disclosed"].lower() or "etherscan.io" in web_rec["disclosed"].lower() or "host" in web_rec["disclosed"].lower()
    assert web_rec.get("source") == "access_layer"

    # Now simulate wallet leaks
    rec.record_wallet_broadcast(tx_hash="0x123456")
    rec.record_wallet_rpc()
    d_after = rec.to_dict()
    wallet_records = [r for r in d_after["records"] if r.get("source") == "wallet"]
    assert len(wallet_records) >= 2
    assert any(r["kind"] == "wallet_broadcast" for r in wallet_records)
    assert any(r["kind"] == "wallet_rpc" for r in wallet_records)


def test_short_generic_values_are_not_rewritten_across_the_record() -> None:
    """'1', 'ETH' and 'max' must not become placeholders inside unrelated card text."""
    from datetime import datetime, timezone
    from decimal import Decimal

    from access_layer.app.run_record import build_and_scrub_run_record

    record = build_and_scrub_run_record(
        run_id="r-short",
        started_at=datetime.now(timezone.utc),
        duration_ms=1.0,
        request_text="send 1 ETH, allowance max, and 1.987654 USDC to AliceSpecialContact",
        outcome="done",
        dict_entries=[
            DictEntry(placeholder="<amount_1>", value=Decimal(1)),
            DictEntry(placeholder="<currency_1>", value="ETH"),
            DictEntry(placeholder="<amount_2>", value="max"),
            DictEntry(placeholder="<amount_3>", value="1.987654"),
            DictEntry(placeholder="<name_1>", value="AliceSpecialContact"),
        ],
        address_book={"AliceSpecialContact": "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"},
        authorised=[{"card_lines": ["Chain ID: 1", "Send 1 ETH", "allowance max"]}],
    )
    blob = json.dumps(record)
    assert "Chain ID: 1" in blob
    assert "Send 1 ETH" in blob
    assert "allowance max" in blob
    assert "1.987654" not in blob
    assert "<amount_3>" in blob
    assert "AliceSpecialContact" not in blob
    assert "0x70997970C51812dc3A010C7d01b50e0d17dc79C8" not in blob


def test_permit_signature_is_not_logged_as_a_broadcast() -> None:
    """An off-chain permit is a signature. It is not a wallet broadcast or a wallet RPC call."""
    rpc = FakeRpc(_rpc_handler)
    policy = PolicyConfig(
        caps={"USDC": TokenCap(per_request="500", per_recipient="500")},
        auto_approve_limit={},
        enabled_tools={"permit"},
    )

    def plan_permit(tagged: Any, book: dict[str, str], *args: Any, **kwargs: Any) -> Any:
        from dataclasses import dataclass

        @dataclass
        class _PlanRes:
            nodes: list[Node]
            entries: list[DictEntry]
            transcript: list[dict[str, str]]
            used: str = "local"
            complexity: int = 0

        return _PlanRes(
            nodes=[
                Node(
                    id="n1",
                    type="tool",
                    call="permit(<currency_1>, 'uniswap', <amount_1>)",
                    parents=[],
                )
            ],
            entries=list(tagged.entries),
            transcript=[],
        )

    bridge = _FakeBridge(
        [BridgePrompt(id="p-permit", text="sign a permit for 1 USDC", account=ACCOUNT, chain_id=31337)]
    )
    sess = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=plan_permit,
        llm=lambda msgs: "",
        rpc=rpc,
        address_book={"Alice": ALICE},
        policy=policy,
        ask_before_every_signing=True,
    )
    sess.run_once()
    done = [detail for _, phase, detail in bridge.statuses if phase == "done"]
    assert done, bridge.statuses
    kinds = [rec.get("kind") for rec in done[-1].get("egress", {}).get("records", [])]
    assert "wallet_broadcast" not in kinds
    assert "wallet_rpc" not in kinds


def test_scrubbers_see_secrets_registered_after_they_are_built() -> None:
    """Egress and log capture must scrub a secret added after construction."""
    import logging

    from access_layer.app.run_record import RunLogCapture

    secrets: list[str] = []
    rec = EgressRecorder(secrets=secrets)
    capture = RunLogCapture(secrets)
    logger = logging.getLogger("access_layer.review_secrets")
    logger.setLevel(logging.INFO)
    logger.addHandler(capture)
    try:
        key = "oa-ephemeral-key-xyz987"
        secrets.append(key)
        rec.record_model(
            url="https://openrouter.ai/api/v1",
            purpose="plan",
            messages=[{"role": "user", "content": f"bearer {key}"}],
            unlinkable=True,
        )
        logger.info("using %s", key)
    finally:
        logger.removeHandler(capture)
    model_rec = next(r for r in rec.records if r["kind"] == "cloud_model")
    assert key not in model_rec["sent"]
    assert key not in "\n".join(capture.lines)
    assert "[REDACTED]" in model_rec["sent"]
    assert "[REDACTED]" in "\n".join(capture.lines)


def test_web_save_run_record_link_and_disclosed_copy() -> None:
    root = (Path(__file__).resolve().parents[2] / "source")
    panel = (root / "web" / "src" / "components" / "WhatLeftPanel.tsx").read_text(encoding="utf-8")
    app = (root / "web" / "src" / "App.tsx").read_text(encoding="utf-8")
    bridge = (root / "web" / "src" / "bridge.ts").read_text(encoding="utf-8")
    state = (root / "web" / "src" / "state.ts").read_text(encoding="utf-8")
    assert "Save run record" in panel
    assert "downloadRunRecord" in panel
    assert "not controlled by this app" in panel
    # 5a851a5 (teammate) labels only wallet traffic; app-sent rows need no pill.
    assert "sourceLabel(rec.source)" in panel
    assert "rec.disclosed" in panel
    assert "runRecord={state.run.runRecord}" in app
    assert 'parsed.type === "run_record"' in bridge
    assert 'case "RUN_RECORD_RECEIVED"' in state
