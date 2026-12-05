"""FIX82 tests: Stop pressed during 'Submitting request…' gives immediate feedback and aborts right after eth_chainId."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import pytest

import access_layer.app.session as session_mod
from access_layer.app import AppSession
from access_layer.bridge import BridgeAttachment, BridgePrompt
from access_layer.core import FakeRpc, ModuleError, PolicyConfig, SignRequest, TokenCap

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
REPO_ROOT = (Path(__file__).resolve().parents[2] / "source")


class _FakeStopBridge:
    """Minimal in-memory BridgeSession double for testing cancellation during eth_chainId."""

    def __init__(self, prompts: list[BridgePrompt]) -> None:
        self._prompts = list(prompts)
        self.account = prompts[0].account if prompts else ACCOUNT
        self.chain_id = prompts[0].chain_id if prompts else 31337
        self.statuses: list[tuple[str, str, dict[str, Any]]] = []
        self.ended: list[str] = []
        self.forgotten: list[str] = []
        self._cancel_reasons: dict[str, tuple[str, str]] = {}

    def page_url(self) -> str:
        return "http://127.0.0.1:5173"

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def wait_connected(self, timeout: float = 60) -> str:
        return self.account

    def next_prompt(self, timeout: float | None = None) -> BridgePrompt:
        if not self._prompts:
            raise ModuleError("bridge", "stopped", "no more prompts")
        p = self._prompts.pop(0)
        self.account = p.account
        self.chain_id = p.chain_id
        return p

    def begin_run(
        self,
        run_id: str,
        account: Optional[str] = None,
        chain_id: Optional[int] = None,
    ) -> None:
        pass

    def end_run(self, run_id: str) -> None:
        self.ended.append(run_id)

    def forget_run(self, run_id: str) -> None:
        self.forgotten.append(run_id)

    def set_cancel_reason(self, run_id: str, code: str, message: str) -> None:
        self._cancel_reasons[run_id] = (code, message)

    def cancel_reason(self, run_id: str) -> Optional[tuple[str, str]]:
        return self._cancel_reasons.get(run_id)

    def send_status(self, run_id: str, phase: str, detail: Optional[dict[str, Any]] = None) -> None:
        self.statuses.append((run_id, phase, detail if detail is not None else {}))

    def ask_question(self, run_id: str, text: str, options: list[str]) -> Optional[str]:
        raise AssertionError("ask_question must not be called after stop")

    def ask_text(self, run_id: str, text: str) -> Optional[str]:
        raise AssertionError("ask_text must not be called after stop")

    def submit(self, run_id: str, node_id: str, sign_request: SignRequest) -> dict[str, Any]:
        raise AssertionError("submit must not be called after stop")


def test_stop_during_check_rpc_chain_id_ends_stopped_before_ens_doc_or_planner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_id = "run-fix82-stop"
    prompt = BridgePrompt(
        id="p-stop-1",
        text="send 0.5 ETH to vitalik.eth",
        account=ACCOUNT,
        chain_id=31337,
        attachments=(
            BridgeAttachment(kind="doc", name="invoice.txt", mime="text/plain", data=b"pay vitalik.eth"),
        ),
    )
    bridge = _FakeStopBridge([prompt])

    rpc_calls: list[str] = []

    def rpc_handler(method: str, params: list[Any]) -> Any:
        rpc_calls.append(method)
        if method == "eth_chainId":
            # Simulate user clicking Stop while eth_chainId is in flight.
            bridge.set_cancel_reason(run_id, "stopped", "run stopped by user")
            return "0x7a69"
        raise AssertionError(f"unexpected later RPC call after stop: {method} {params!r}")

    called: list[str] = []

    def fail_doc_text(data: bytes, mime: str) -> str:
        called.append("doc_text")
        raise AssertionError("doc_text must not run after stop during eth_chainId")

    def fail_tagger(*args: Any, **kwargs: Any) -> Any:
        called.append("tagger")
        raise AssertionError("tagger must not run after stop during eth_chainId")

    def fail_ens(*args: Any, **kwargs: Any) -> Any:
        called.append("ens")
        raise AssertionError("resolve_tagged_ens must not run after stop during eth_chainId")

    def fail_planner(*args: Any, **kwargs: Any) -> Any:
        called.append("planner")
        raise AssertionError("planner must not run after stop during eth_chainId")

    def fail_llm(*args: Any, **kwargs: Any) -> Any:
        called.append("llm")
        raise AssertionError("llm must not run after stop during eth_chainId")

    monkeypatch.setattr(session_mod, "resolve_tagged_ens", fail_ens)

    session = AppSession(
        bridge=bridge,
        tagger=fail_tagger,
        planner=fail_planner,
        llm=fail_llm,
        doc_text=fail_doc_text,
        rpc=FakeRpc(rpc_handler),
        address_book={},
        policy=PolicyConfig(
            caps={"ETH": TokenCap(per_request="5.0", per_recipient="5.0")},
            auto_approve_limit={},
        ),
        run_id_factory=lambda: run_id,
    )

    session.run_once()

    assert rpc_calls == ["eth_chainId"]
    assert called == []
    assert [phase for _, phase, _ in bridge.statuses] == ["error"]
    _, phase, detail = bridge.statuses[-1]
    assert phase == "error"
    assert detail["code"] == "stopped"
    assert bridge.ended == [run_id]
    assert bridge.forgotten == [run_id]


def test_run_timeline_reads_stop_requested_and_renders_stopping() -> None:
    timeline_src = (REPO_ROOT / "web" / "src" / "components" / "RunTimeline.tsx").read_text(encoding="utf-8")
    app_src = (REPO_ROOT / "web" / "src" / "App.tsx").read_text(encoding="utf-8")

    assert "stopRequested?: boolean;" in timeline_src
    assert "if (stopRequested)" in timeline_src
    assert '"Stopping' in timeline_src
    assert "stopRequested={state.run.stopRequested}" in app_src
