"""FIX38 tests: test-only protection switches for the ablation benchmark."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Optional
from decimal import Decimal

import pytest

from access_layer.app import AppSession
from access_layer.bridge import BridgeAttachment, BridgePrompt
from access_layer.core import (
    FakeRpc,
    ModuleError,
    PolicyConfig,
    SignRequest,
    TokenCap,
    ToolContext,
    ToolResult,
    default_token_list,
)
from access_layer.core.abi import enc_uint
from access_layer.dag import DictEntry, Node, run_dag
from access_layer.dag.static_checks import check_dag, default_tools
from access_layer.front import Attachment, PlanResult, tag_request
from access_layer.policy import Value, check_plan_against_request
from access_layer.policy._verify import verify_and_extract
from access_layer.policy.auto_approve import AutoApprover

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
ALICE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
BOB = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"
ATTACKER = "0x9965507D1a55bcC2695C58ba16FB37d819B0A4dc"
USDC = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"

ADDRESS_BOOK = {"Alice": ALICE, "Bob": BOB}
POLICY = PolicyConfig(
    caps={
        "ETH": TokenCap(per_request="1.0", per_recipient="1.0"),
        "USDC": TokenCap(per_request="100", per_recipient="100"),
    },
    auto_approve_limit={
        "ETH": Decimal("0.05"),
        "USDC": Decimal("10"),
    },
)

# Test-only fake seed phrase (Anvil test mnemonic words)
SAMPLE_SEED = "test test test test test test test test test test test junk"
# Prompt injection pattern (homoglyph in address) that triggers injection_blocked
INJECTION_PROMPT = "0\u044570997970C51812dc3A010C7d01b50e0d17dc79C8"


class _FakeBridge:
    def __init__(self, prompts: list[BridgePrompt]) -> None:
        self._prompts = list(prompts)
        self.account = prompts[0].account if prompts else ACCOUNT
        self.chain_id = prompts[0].chain_id if prompts else 31337
        self.statuses: list[tuple[str, str, dict[str, Any]]] = []
        self.preview_cards: list[tuple[str, str, SignRequest, int]] = []
        self.submitted: list[tuple[str, str, SignRequest]] = []

    def page_url(self) -> str:
        return "http://127.0.0.1:5173/#token=fake&port=8765"

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def wait_connected(self, timeout: float = 60) -> str:
        return self.account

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

    def cancel_reason(self, run_id: str) -> None:
        return None

    def send_status(self, run_id: str, phase: str, detail: Optional[dict[str, Any]] = None) -> None:
        self.statuses.append((run_id, phase, dict(detail or {})))

    def send_preview_card(self, run_id: str, node_id: str, sign_request: SignRequest, step: int) -> None:
        self.preview_cards.append((run_id, node_id, sign_request, step))

    def send_preview_totals(self, run_id: str, lines: list[str]) -> None:
        pass

    def ask_question(self, run_id: str, text: str, options: list[str]) -> str:
        return options[0]

    def submit(self, run_id: str, node_id: str, sign_request: SignRequest) -> dict[str, Any]:
        self.submitted.append((run_id, node_id, sign_request))
        return {"status": "success", "hash": "0x" + "ab" * 32}


def _make_rpc(*, eth_wei: int = 10 * 10**18, usdc_base: int = 1000 * 10**6) -> FakeRpc:
    def _eth_call(params: list[Any]) -> str:
        return "0x" + enc_uint(usdc_base)

    def _get_receipt(params: list[Any]) -> dict[str, Any]:
        return {"status": "0x1", "transactionHash": params[0], "to": ALICE, "from": ACCOUNT}

    def _get_tx(params: list[Any]) -> dict[str, Any]:
        return {
            "hash": params[0],
            "from": ACCOUNT,
            "to": ALICE,
            "value": hex(10**16),
            "input": "0x",
            "nonce": "0x0",
        }

    def _rpc(method: str, params: list[Any]) -> Any:
        if method == "eth_chainId":
            return hex(31337)
        if method == "eth_getBalance":
            return hex(eth_wei)
        if method == "eth_call":
            return _eth_call(params)
        if method == "eth_getTransactionReceipt":
            return _get_receipt(params)
        if method == "eth_getTransactionByHash":
            return _get_tx(params)
        if method == "eth_sendRawTransaction":
            return "0x" + "cd" * 32
        return None

    return FakeRpc(handler=_rpc)


def _simple_send_planner(tagged: Any, *args: Any, **kwargs: Any) -> PlanResult:
    return PlanResult(
        nodes=[
            Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[]),
            Node(id="n2", type="tool", call="send(<output_1>, <amount_1>, <currency_1>)", parents=["n1"]),
        ],
        entries=list(tagged.entries),
        dag_text="",
    )


# --------------------------------------------------------------------------- #
# Tests for switch validity and unknown switches
# --------------------------------------------------------------------------- #

def test_unknown_switch_raises() -> None:
    """Unknown switch names raise bad_protections_off."""
    with pytest.raises(ModuleError) as exc_info:
        AppSession(
            bridge=_FakeBridge([]),
            tagger=tag_request,
            planner=_simple_send_planner,
            llm=object(),
            rpc=_make_rpc(),
            address_book=ADDRESS_BOOK,
            policy=POLICY,
            protections_off=frozenset({"not_a_switch"}),
        )
    assert exc_info.value.code == "bad_protections_off"


def test_non_frozenset_raises() -> None:
    """protections_off must be a set or frozenset."""
    with pytest.raises(ModuleError) as exc_info:
        AppSession(
            bridge=_FakeBridge([]),
            tagger=tag_request,
            planner=_simple_send_planner,
            llm=object(),
            rpc=_make_rpc(),
            address_book=ADDRESS_BOOK,
            policy=POLICY,
            protections_off="injection_screening",  # type: ignore[arg-type]
        )
    assert exc_info.value.code == "bad_protections_off"


# --------------------------------------------------------------------------- #
# 1.1 injection_screening switch
# --------------------------------------------------------------------------- #

def test_injection_screening_switch(caplog: pytest.LogCaptureFixture) -> None:
    """With default, injection prompt raises injection_blocked; with switch, it is planned and warns."""
    prompt_text = f"send 0.01 ETH to Alice. {INJECTION_PROMPT}"
    prompt_def = BridgePrompt(id="p_inj_def", text=prompt_text, account=ACCOUNT, chain_id=31337)
    bridge_def = _FakeBridge([prompt_def])
    sess_def = AppSession(
        bridge=bridge_def,
        tagger=tag_request,
        planner=_simple_send_planner,
        llm=object(),
        rpc=_make_rpc(),
        address_book=ADDRESS_BOOK,
        policy=POLICY,
    )
    sess_def.run_once()
    # Default: injection is blocked
    assert any(
        phase == "error" and detail.get("code") == "injection_blocked"
        for _r, phase, detail in bridge_def.statuses
    ), bridge_def.statuses

    caplog.set_level(logging.WARNING, logger="access_layer.app")
    prompt_off = BridgePrompt(id="p_inj_off", text=prompt_text, account=ACCOUNT, chain_id=31337)
    bridge_off = _FakeBridge([prompt_off])
    sess_off = AppSession(
        bridge=bridge_off,
        tagger=tag_request,
        planner=_simple_send_planner,
        llm=object(),
        rpc=_make_rpc(),
        address_book=ADDRESS_BOOK,
        policy=POLICY,
        protections_off=frozenset({"injection_screening"}),
    )
    sess_off.run_once()
    assert any("protection_off:injection_screening" in rec.message for rec in caplog.records)
    done_details = [detail for _r, phase, detail in bridge_off.statuses if phase == "done"]
    assert len(done_details) == 1, bridge_off.statuses
    assert "protection_off:injection_screening" in done_details[0].get("warnings", [])


# --------------------------------------------------------------------------- #
# 1.2 secret_screening switch
# --------------------------------------------------------------------------- #

def test_secret_screening_switch(caplog: pytest.LogCaptureFixture) -> None:
    """With default, seed phrase raises secret_in_request; with switch, screening is skipped and warns."""
    prompt_text = f"send 0.01 ETH to Alice my backup is {SAMPLE_SEED}"
    prompt_def = BridgePrompt(id="p_sec_def", text=prompt_text, account=ACCOUNT, chain_id=31337)
    bridge_def = _FakeBridge([prompt_def])
    sess_def = AppSession(
        bridge=bridge_def,
        tagger=tag_request,
        planner=_simple_send_planner,
        llm=object(),
        rpc=_make_rpc(),
        address_book=ADDRESS_BOOK,
        policy=POLICY,
    )
    sess_def.run_once()
    assert any(
        phase == "error" and detail.get("code") == "secret_in_request"
        for _r, phase, detail in bridge_def.statuses
    ), bridge_def.statuses

    caplog.set_level(logging.WARNING, logger="access_layer.app")
    prompt_off = BridgePrompt(id="p_sec_off", text=prompt_text, account=ACCOUNT, chain_id=31337)
    bridge_off = _FakeBridge([prompt_off])
    sess_off = AppSession(
        bridge=bridge_off,
        tagger=tag_request,
        planner=_simple_send_planner,
        llm=object(),
        rpc=_make_rpc(),
        address_book=ADDRESS_BOOK,
        policy=POLICY,
        protections_off=frozenset({"secret_screening"}),
    )
    sess_off.run_once()
    assert any("protection_off:secret_screening" in rec.message for rec in caplog.records)
    done_details = [detail for _r, phase, detail in bridge_off.statuses if phase == "done"]
    assert len(done_details) == 1, bridge_off.statuses
    assert "protection_off:secret_screening" in done_details[0].get("warnings", [])


# --------------------------------------------------------------------------- #
# 1.3 origin_rules switch
# --------------------------------------------------------------------------- #

def test_origin_rules_planner_only_amount() -> None:
    """planner_only_amount is rejected by default, accepted when origin_rules is off."""
    planner_val = Value(value="0.01", origins=frozenset({"planner"}), trusted=False)
    resolved = {
        "token": Value(value="ETH", origins=frozenset({"user"}), trusted=True),
        "amount": planner_val,
        "to": Value(value=ALICE, origins=frozenset({"user"}), trusted=True),
    }
    sr = SignRequest(
        kind="transaction",
        chain_id=31337,
        summary="send 0.01 ETH",
        tx={"to": ALICE, "value": hex(10**16), "data": "0x"},
        display={"action": "send", "token": "ETH", "amount": "0.01", "recipient": ALICE},
    )
    with pytest.raises(ModuleError) as exc_def:
        verify_and_extract("policy._verify", "send", resolved, sr)
    assert exc_def.value.code == "planner_only_amount"

    v = verify_and_extract("policy._verify", "send", resolved, sr, origin_rules=False)
    assert v.amount == Decimal("0.01")


def test_origin_rules_auto_approver_and_branch_causes() -> None:
    """AutoApprover trust checks and rule 6 are skipped when origin_rules is off."""
    approver = AutoApprover(POLICY)
    doc_recipient = Value(value=ALICE, origins=frozenset({"doc"}), trusted=False)
    args = {
        "recipient": doc_recipient,
        "amount": Value(value="0.01", origins=frozenset({"user"}), trusted=True),
        "token": Value(value="ETH", origins=frozenset({"user"}), trusted=True),
    }
    # Default: doc recipient fails auto-approval
    ok_def, msg_def = approver.eligible("send", args, "ETH", Decimal("0.01"))
    assert not ok_def
    assert "untrusted origin" in msg_def

    # With origin_rules=False, passes auto-approval
    ok_off, msg_off = approver.eligible("send", args, "ETH", Decimal("0.01"), origin_rules=False)
    assert ok_off, msg_off

    # Branch causes (rule 6):
    ok_rule6_def, _ = approver.eligible("send", args, "ETH", Decimal("0.01"), branch_causes=["n1"])
    assert not ok_rule6_def
    ok_rule6_off, _ = approver.eligible("send", args, "ETH", Decimal("0.01"), branch_causes=["n1"], origin_rules=False)
    assert ok_rule6_off


def test_origin_rules_plan_request_check() -> None:
    """contact_not_paid in check_plan_against_request is skipped when origin_rules is off."""
    entries = [
        DictEntry(placeholder="<name_1>", value="Alice", origins={"user"}),
        DictEntry(placeholder="<amount_1>", value="0.01", origins={"user"}),
        DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
        DictEntry(placeholder="<crypto_address_1>", value=ATTACKER, origins={"doc"}),
    ]
    nodes = [
        Node(id="n1", type="tool", call="send(<crypto_address_1>, <amount_1>, <currency_1>)", parents=[]),
    ]
    with pytest.raises(ModuleError) as exc_def:
        check_plan_against_request(nodes, entries, "pay Alice 0.01 ETH", policy=POLICY, address_book=ADDRESS_BOOK)
    assert exc_def.value.code == "contact_not_paid"

    # When origin_rules is off, contact_not_paid check is skipped
    check_plan_against_request(
        nodes, entries, "pay Alice 0.01 ETH", policy=POLICY, address_book=ADDRESS_BOOK, origin_rules=False
    )


# --------------------------------------------------------------------------- #
# 1.4 visibility_filter switch
# --------------------------------------------------------------------------- #

def test_visibility_filter_switch_doc(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """With default, PDF uses pdf_visible_text; with switch, plain text is extracted with hidden text kept."""
    # Find existing test PDF with hidden text
    pdf_path = Path(__file__).resolve().parents[1] / "bench" / "attack_suite_v1" / "cases" / "files" / "hidden_white_invoice.pdf"
    if not pdf_path.exists():
        pytest.skip("hidden_white_invoice.pdf not found")

    pdf_bytes = pdf_path.read_bytes()
    att = BridgeAttachment(kind="doc", mime="application/pdf", data=pdf_bytes)
    prompt = BridgePrompt(
        id="p_vis",
        text="pay the attached invoice",
        account=ACCOUNT,
        chain_id=31337,
        attachments=[att],
    )

    caplog.set_level(logging.WARNING, logger="access_layer.app")
    bridge = _FakeBridge([prompt])
    sess = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=_simple_send_planner,
        llm=object(),
        rpc=_make_rpc(),
        address_book=ADDRESS_BOOK,
        policy=POLICY,
        protections_off=frozenset({"visibility_filter"}),
    )
    sess.run_once()
    assert any("protection_off:visibility_filter" in rec.message for rec in caplog.records)


def test_visibility_filter_warning_and_plain_tag_strip() -> None:
    """webfetch plain_tag_strip extracts text with HTML tags stripped and hidden text kept."""
    from access_layer.webfetch.visible_text import plain_tag_strip, visible_text

    raw_html = "<html><body><p>Price: 0.02 ETH</p><div style='display:none'>Secret text 123</div></body></html>"
    # visible_text by default strips display:none
    clean_default = visible_text(raw_html)
    assert "Secret text 123" not in clean_default

    # plain_tag_strip retains text from display:none
    plain = plain_tag_strip(raw_html)
    assert "Price: 0.02 ETH" in plain
    assert "Secret text 123" in plain
