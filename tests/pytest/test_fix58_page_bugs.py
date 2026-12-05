"""Tests for FIX58 (FL-053: clarification cancel, per-run reader_cloud warning, search key clear, rule 6 text)."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

from access_layer.app import AppSession
from access_layer.app.session import SearchOption
from access_layer.bridge.server import BridgePrompt
from access_layer.core import FakeRpc, ModuleError, PolicyConfig
from access_layer.dag import DictEntry, Node
from access_layer.front import PlanResult, TaggedRequest
from access_layer.policy.auto_approve import AutoApprover
from access_layer.policy.trust import Value

ADDR = "0x" + "11" * 20
ALICE = "0x" + "22" * 20


class _FakeBridge:
    def __init__(self, prompts: list[BridgePrompt], *, text_answer: str | None = None) -> None:
        self._prompts = list(prompts)
        self._text_answer = text_answer
        self.statuses: list[tuple[str, str, dict[str, Any]]] = []
        self.run_records: list[dict[str, Any]] = []
        self.wallet_name = "FakeWallet"

    def next_prompt(self, timeout: float | None = None) -> BridgePrompt:
        return self._prompts.pop(0)

    def begin_run(self, run_id: str, **kwargs: Any) -> None:
        pass

    def end_run(self, run_id: str) -> None:
        pass

    def forget_run(self, run_id: str) -> None:
        pass

    def cancel_reason(self, run_id: str) -> tuple[str, str] | None:
        return None

    def send_status(self, run_id: str, phase: str, detail: dict[str, Any]) -> None:
        self.statuses.append((run_id, phase, dict(detail)))

    def send_run_record(self, run_id: str, rec: dict[str, Any]) -> None:
        self.run_records.append(dict(rec))

    def ask_text(self, run_id: str, question: str) -> str | None:
        return self._text_answer

    def ask_question(self, run_id: str, question: str, options: list[str]) -> str | None:
        return self._text_answer


def _rpc() -> FakeRpc:
    def handler(method: str, params: list[Any]) -> Any:
        if method == "eth_chainId":
            return hex(11155111)
        if method == "eth_getBalance":
            return hex(10**18)
        raise AssertionError(f"unexpected RPC {method}")

    return FakeRpc(handler)


def _policy() -> PolicyConfig:
    return PolicyConfig.model_validate(
        {
            "caps": {"ETH": {"per_request": "1", "per_recipient": "2"}},
            "auto_approve_limit": {"ETH": "0.05"},
        }
    )


def test_clarification_cancel_returns_cancelled_not_planner_error() -> None:
    """FL-053.1: pressing Cancel request on a clarification shows a plain Cancelled message."""
    prompt = BridgePrompt(id="p-1", text="pay this", account=ADDR, chain_id=11155111)
    bridge = _FakeBridge([prompt], text_answer="Cancel request")

    def tagger(text: str, book: dict[str, str], attachments: list[Any] = ()) -> TaggedRequest:
        return TaggedRequest(text=text, entries=[], attachments={}, attachment_names={})

    def planner(*args: Any, **kwargs: Any) -> PlanResult:
        raise ModuleError(
            "front.planner",
            "planner_error",
            "ambiguous_prompt: missing amount",
            {"error": "ambiguous_prompt", "missing": "the amount to send"},
        )

    session = AppSession(
        bridge=bridge,
        tagger=tagger,
        planner=planner,
        llm=lambda msgs: "",
        rpc=_rpc(),
        address_book={"Alice": ALICE},
        policy=_policy(),
    )
    session.run_once()

    err_statuses = [d for _rid, ph, d in bridge.statuses if ph == "error"]
    assert len(err_statuses) == 1
    detail = err_statuses[0]
    assert detail["code"] == "clarification_cancelled"
    assert "cancelled" in detail["friendly_message"].lower()
    assert "couldn't plan" not in detail["friendly_message"].lower()
    assert bridge.run_records[-1]["observed"]["outcome"] == "cancelled"


def test_reader_cloud_warning_only_when_cloud_reader_actually_runs() -> None:
    """FL-053.2: reader_cloud warning is only emitted when a run actually sends text to the cloud reader."""
    prompts = [
        BridgePrompt(id="p-1", text="read document 1", account=ADDR, chain_id=11155111, reader="cloud"),
        BridgePrompt(id="p-2", text="how much eth do i have", account=ADDR, chain_id=11155111, reader="cloud"),
    ]
    bridge = _FakeBridge(prompts)

    def tagger(text: str, book: dict[str, str], attachments: list[Any] = ()) -> TaggedRequest:
        if "document 1" in text:
            return TaggedRequest(
                text=text,
                entries=[],
                attachments={"<doc_1>": "Invoice total 0.01 ETH"},
                attachment_names={"<doc_1>": "invoice.txt"},
            )
        return TaggedRequest(text=text, entries=[], attachments={}, attachment_names={})

    def planner(tagged: TaggedRequest, *args: Any, **kwargs: Any) -> PlanResult:
        if "<doc_1>" in tagged.attachments:
            return PlanResult(
                nodes=[Node(id="n1", type="tool", call="doc_search(<doc_1>, 'amount', 'invoice total')", parents=[])],
                dag_text="n1: doc_search(<doc_1>, 'amount', 'invoice total')",
                entries=[],
                used="cloud",
                complexity=1,
            )
        return PlanResult(
            nodes=[Node(id="n1", type="tool", call="get_bal(<currency_1>)", parents=[])],
            dag_text="n1: get_bal(<currency_1>)",
            entries=[DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"})],
            used="cloud",
            complexity=1,
        )

    def fake_extractor_factory(_llm: Any) -> Any:
        def _extract(source_text: str, field_type: str, description: str) -> str:
            return "0.01"

        return _extract

    session = AppSession(
        bridge=bridge,
        tagger=tagger,
        planner=planner,
        llm=lambda msgs: "",
        cloud_llm=lambda msgs: "",
        rpc=_rpc(),
        address_book={"Alice": ALICE},
        policy=_policy(),
        extractor_factory=fake_extractor_factory,
    )

    run1 = session.run_once()
    run1_done = [ph for rid, ph, _d in bridge.statuses if rid == run1]
    assert "done" in run1_done, [d for rid, ph, d in bridge.statuses if rid == run1 and ph == "error"]
    run1_warnings = [w for rid, _ph, d in bridge.statuses if rid == run1 for w in d.get("warnings", [])]
    assert "reader_cloud" in run1_warnings

    run2 = session.run_once()
    run2_done = [ph for rid, ph, _d in bridge.statuses if rid == run2]
    assert "done" in run2_done, [d for rid, ph, d in bridge.statuses if rid == run2 and ph == "error"]
    run2_warnings = [w for rid, _ph, d in bridge.statuses if rid == run2 for w in d.get("warnings", [])]
    assert "reader_cloud" not in run2_warnings


def test_search_key_clear_only_reported_when_actually_cleared(tmp_path: Path, monkeypatch: Any) -> None:
    """FL-053.3: 'Search API key cleared.' is only returned on the save that actually clears a key."""
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")

    session = AppSession(
        bridge=_FakeBridge([]),
        tagger=lambda *a, **k: None,
        planner=lambda *a, **k: None,
        llm=lambda msgs: "",
        rpc=_rpc(),
        address_book={"Alice": ALICE},
        policy=_policy(),
        search_options=[
            SearchOption(id="tavily", label="Tavily", kind="tavily", api_key_env="TAVILY_API_KEY", api_key="tvly-fake-key"),
            SearchOption(id="ddg", label="DuckDuckGo", kind="duckduckgo"),
        ],
        search_default="tavily",
        env_path=str(env_file),
    )

    msg1 = session.apply_page_setup({"search": "tavily", "clear_search_api_key": True})
    assert msg1 == "Settings saved. Search API key cleared."

    # A later save (even if clear_search_api_key is sent again, or another field changes) must not repeat it.
    msg2 = session.apply_page_setup({"search": "tavily", "clear_search_api_key": True})
    assert msg2 == "Settings saved."

    msg3 = session.apply_page_setup({"cloud_threshold": 7})
    assert msg3 == "Settings saved."


def test_branch_conditioned_auto_approve_reason_is_plain_english() -> None:
    """FL-053.5: approval card reason for document/web branch is plain English, not 'rule 6 failed'."""
    approver = AutoApprover(_policy())
    ok, reason = approver.eligible(
        "send",
        {
            "to": Value(ALICE, frozenset({"address_book"}), trusted=True),
            "amount": Value(Decimal("0.01"), frozenset({"user"}), trusted=True),
            "token": Value("ETH", frozenset({"user"}), trusted=True),
        },
        "ETH",
        Decimal("0.01"),
        branch_causes=[{"source": "doc"}],
    )
    assert ok is False
    assert "rule 6" not in reason.lower()
    assert "document or web" in reason.lower()
