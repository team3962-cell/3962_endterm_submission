"""The app's own record of approvals / permits, and list_approvals(period, kind, count?)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
from typing import Any

import pytest

from access_layer.app import AppSession
from access_layer.core import ModuleError, PolicyConfig, SignRequest, TokenCap, ToolContext, default_token_list
from access_layer.core.approval_record import ApprovalRecord, describe_entries
from access_layer.dag import DictEntry, Node, check_dag
from access_layer.tools import TOOLS

OWNER = "0x" + "aa" * 20
OTHER = "0x" + "bb" * 20
SPENDER = "0x" + "cc" * 20
NOW = 1_800_000_000.0
DAY = 86_400


def _display(action: str, **extra: Any) -> dict[str, Any]:
    base = {"action": action, "token": "USDC", "token_address": "0x" + "11" * 20, "spender": SPENDER,
            "spender_label": "uniswap", "amount": "25"}
    base.update(extra)
    return base


def _record(tmp_path: Path) -> ApprovalRecord:
    rec = ApprovalRecord(tmp_path / "approvals_record.json")
    add = rec.record_signed
    add(display=_display("approve"), chain_id=11155111, owner=OWNER, run_id="r1", step_id="n1",
        tx_hash="0x" + "01" * 32, signed_message=False, auto_approved=True, now=NOW - 2 * DAY)
    add(display=_display("permit", deadline=int(NOW + 3 * DAY)), chain_id=11155111, owner=OWNER, run_id="r2",
        step_id="n1", tx_hash=None, signed_message=True, auto_approved=False, now=NOW - 5 * DAY)
    add(display=_display("sign_permit2_permit", expiration=int(NOW - 60)), chain_id=11155111, owner=OWNER,
        run_id="r3", step_id="n1", tx_hash=None, signed_message=True, auto_approved=False, now=NOW - 20 * DAY)
    add(display=_display("approve"), chain_id=11155111, owner=OTHER, run_id="r4", step_id="n1",
        tx_hash="0x" + "02" * 32, signed_message=False, auto_approved=False, now=NOW - DAY)
    add(display=_display("approve"), chain_id=31337, owner=OWNER, run_id="r5", step_id="n1",
        tx_hash="0x" + "03" * 32, signed_message=False, auto_approved=False, now=NOW - DAY)
    return rec


def test_only_permissions_are_recorded_and_never_a_signature(tmp_path: Path) -> None:
    rec = ApprovalRecord(tmp_path / "approvals_record.json")
    common = dict(chain_id=1, owner=OWNER, run_id="r", tx_hash=None, signed_message=False, auto_approved=False)
    assert rec.record_signed(display={"action": "send", "token": "ETH", "amount": "1"}, step_id="n1", **common) is None
    assert rec.record_signed(display={"action": "swap"}, step_id="n2", **common) is None
    # The zero-reset before a USDT-style approve is not a new permission.
    assert rec.record_signed(display=_display("revoke_allowance", amount="0"), step_id="n3.reset", **common) is None
    entry = rec.record_signed(display={**_display("permit"), "signature": "0xdead"}, step_id="n4", **common)
    assert entry is not None and entry["kind"] == "permit"
    text = (tmp_path / "approvals_record.json").read_text(encoding="utf-8")
    assert "0xdead" not in text and "signature" not in json.loads(text)["entries"][0]
    if os.name == "posix":
        assert stat.S_IMODE((tmp_path / "approvals_record.json").stat().st_mode) == 0o600


def test_query_by_period_kind_owner_and_network(tmp_path: Path) -> None:
    rec = _record(tmp_path)
    q = lambda **k: [e["run_id"] for e in rec.query(owner=OWNER, chain_id=11155111, now=NOW, **k)]  # noqa: E731
    assert q(period="day", count=3) == ["r1"]
    assert q(period="week") == ["r1", "r2"]  # newest first
    assert q(period="month") == ["r1", "r2", "r3"]
    assert q(period="all", kind="permit") == ["r2"]
    assert q(period="all", kind="permit2") == ["r3"]
    assert q(period="all", kind="approve") == ["r1"]  # other owner (r4) and other network (r5) left out
    with pytest.raises(ValueError):
        rec.query(period="fortnight")


def test_describe_shows_names_expiry_and_how_it_was_given(tmp_path: Path) -> None:
    rec = _record(tmp_path)
    lines = describe_entries(rec.query(owner=OWNER, chain_id=11155111, now=NOW, period="month"), now=NOW)
    assert "Approval to uniswap (" + SPENDER + "), 25 USDC" in lines[0] and "tx 0x0101" in lines[0]
    assert "Permit (signature)" in lines[1] and "expires in 3 days" in lines[1] and "signed in the wallet" in lines[1]
    assert "Permit2 permit (signature)" in lines[2] and "expired" in lines[2]


def _ctx(rec: ApprovalRecord | None, account: str = OWNER) -> ToolContext:
    return ToolContext(
        rpc=None, chain_id=11155111, account=account, tokens=default_token_list(), address_book={},
        policy=PolicyConfig(caps={"ETH": TokenCap(per_request="1", per_recipient="1")}), run_id="r",
        config={"approval_record": rec},
    )


def test_list_approvals_tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import access_layer.core.approval_record as ar

    monkeypatch.setattr(ar, "_now", lambda: NOW)
    rec = _record(tmp_path)
    tool = TOOLS.get("list_approvals")
    res = tool.run({"period": "day", "kind": "all", "count": "3"}, _ctx(rec))
    assert res.value.startswith("1 approval and permit given through this app in the last 3 days on Sepolia")
    week = tool.run({"period": "week", "kind": "all"}, _ctx(rec))
    assert "2 approvals and permits" in week.value and "in the last week" in week.value
    none = tool.run({"period": "day", "kind": "permit2"}, _ctx(rec))
    assert none.value == "No Permit2 approvals and permits given through this app in the last day on Sepolia."
    for bad in ({"period": "fortnight", "kind": "all"}, {"period": "day", "kind": "nft"},
                {"period": "day", "kind": "all", "count": "1.5"}, {"period": "day", "kind": "all", "count": "0"}):
        with pytest.raises(ModuleError):
            tool.run(bad, _ctx(rec))
    with pytest.raises(ModuleError) as exc:
        tool.run({"period": "day", "kind": "all"}, _ctx(None))
    assert exc.value.code == "no_record"


def test_plan_with_list_approvals_passes_checks_and_never_feeds_a_websearch() -> None:
    entries = [DictEntry(placeholder="<number_1>", value="3", origins={"user"})]
    ok = [Node(id="n1", type="tool", call="list_approvals('day', 'all', <number_1>)", parents=[])]
    check_dag(ok, entries)
    check_dag([Node(id="n1", type="tool", call="list_approvals('week', 'permit2')", parents=[])], [])
    leak = [
        Node(id="n1", type="tool", call="list_approvals('week', 'all')", parents=[]),
        Node(id="n2", type="tool", call="websearch('who is this spender', 'text')", parents=["n1"]),
    ]
    with pytest.raises(ModuleError) as exc:
        check_dag(leak, [])
    assert exc.value.code == "wallet_to_web"


def test_session_records_confirmed_approvals_only(tmp_path: Path) -> None:
    session = AppSession(
        bridge=type("B", (), {"__getattr__": lambda self, name: (lambda *a, **k: None)})(),
        tagger=lambda *a, **k: None,
        planner=lambda *a, **k: None,
        llm=lambda msgs: "",
        rpc=None,
        address_book={},
        policy=PolicyConfig(caps={"ETH": TokenCap(per_request="1", per_recipient="1")}),
        env_path=str(tmp_path / ".env"),
    )
    approve = SignRequest(kind="transaction", chain_id=11155111, summary="approve", tx={"to": "0x" + "11" * 20},
                          display=_display("approve", summary={"auto_approved": True}))
    entry = session._record_approval_step("run-1", "n1", approve, {"status": "success", "hash": "0x" + "ef" * 32},
                                          owner=OWNER)
    assert entry is not None and entry["kind"] == "approve" and entry["auto_approved"] is True
    send = SignRequest(kind="transaction", chain_id=11155111, summary="send", tx={"to": SPENDER},
                       display={"action": "send", "token": "ETH", "amount": "1"})
    assert session._record_approval_step("run-1", "n2", send, {"status": "success"}, owner=OWNER) is None
    saved = json.loads((tmp_path / "approvals_record.json").read_text(encoding="utf-8"))
    assert [e["kind"] for e in saved["entries"]] == ["approve"]


def test_planner_accepts_list_approvals_for_a_typed_request() -> None:
    """'my approvals in the last 3 days': the 3 is a <number_1> and the plan passes the planner's checks."""
    from access_layer.front.planner import plan
    from access_layer.front.tagger import tag_request

    tagged = tag_request("show my approvals in the last 3 days", {})
    assert any(e.placeholder == "<number_1>" and str(e.value) == "3" for e in tagged.entries)

    def llm(messages: list[dict[str, str]]) -> str:
        return (
            "action: dag\n"
            'thought: "List the approvals from the last 3 days."\n'
            "nodes:\n"
            "  - {id: n1, type: tool, call: \"list_approvals('day', 'all', <number_1>)\", parents: []}\n"
        )

    res = plan(tagged, {}, llm, lambda q, opts: None)
    assert [n.call for n in res.nodes] == ["list_approvals('day', 'all', <number_1>)"]
