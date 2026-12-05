"""The app waits for its own RPC node to see a mined transaction; Enter pastes; result overlay."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from access_layer.core import FakeRpc, ModuleError, SignRequest, ToolContext
from access_layer.dag.executor import _verify_mined_when_seen

REPO = (Path(__file__).resolve().parents[2] / "source")
ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
TO = "0x1c7D4B196Cb0C7B01d743Fbc6116a902379C7238"
HASH = "0x6ae63a85b21e7ee3b0228296730a75dc8a02fc6f3ff790bf0e6d16e6ddbe0b9a"
SR = SignRequest(kind="transaction", chain_id=11155111, summary="send", tx={"to": TO, "value": "0x0", "data": "0xabcd"})


def _rpc(not_seen_for: int, to: str = TO) -> tuple[FakeRpc, list[str]]:
    calls: list[str] = []

    def handler(method: str, params: list) -> Any:
        calls.append(method)
        if calls.count("eth_getTransactionByHash") <= not_seen_for:
            return None  # the app's node has not seen it yet
        if method == "eth_getTransactionByHash":
            return {"from": ACCOUNT, "to": to, "value": "0x0", "input": "0xabcd"}
        return {"status": "0x1", "blockNumber": "0x10"}

    return FakeRpc(handler), calls


def _ctx(rpc: FakeRpc) -> ToolContext:
    return ToolContext(rpc=rpc, chain_id=11155111, account=ACCOUNT,
                       config={"receipt_poll_interval_s": 0.01, "receipt_poll_timeout_s": 2})


def test_waits_until_the_apps_node_sees_the_transaction() -> None:
    rpc, calls = _rpc(not_seen_for=3)
    _verify_mined_when_seen(_ctx(rpc), HASH, SR, None)
    assert calls.count("eth_getTransactionByHash") == 4


def test_gives_up_with_not_found_after_the_wait() -> None:
    rpc, _ = _rpc(not_seen_for=10**6)
    ctx = ToolContext(rpc=rpc, chain_id=11155111, account=ACCOUNT,
                      config={"receipt_poll_interval_s": 0.01, "receipt_poll_timeout_s": 0.1})
    with pytest.raises(ModuleError) as e:
        _verify_mined_when_seen(ctx, HASH, SR, None)
    assert e.value.code == "not_found"


def test_a_real_mismatch_fails_at_once() -> None:
    rpc, calls = _rpc(not_seen_for=0, to="0x000000000000000000000000000000000000dEaD")
    with pytest.raises(ModuleError) as e:
        _verify_mined_when_seen(_ctx(rpc), HASH, SR, None)
    assert e.value.code == "wrong_to"
    assert calls.count("eth_getTransactionByHash") == 1


def test_enter_accepts_the_paste_and_result_opens_as_an_overlay() -> None:
    paste = (REPO / "web" / "src" / "components" / "PasteConfirmDialog.tsx").read_text(encoding="utf-8")
    # Enter always accepts (no need to scroll to the end first) and is caught before the composer.
    assert 'e.key === "Enter"' in paste and "onAccept();" in paste and "hasReachedBottom" not in paste
    assert 'document.addEventListener("keydown", handleKeyDown, true)' in paste
    result = (REPO / "web" / "src" / "components" / "ResultPanel.tsx").read_text(encoding="utf-8")
    assert 'className="result-mini"' in result
    assert 'aria-label="Close the result"' in result
    assert "createPortal(" in result and 'event.key === "Escape"' in result
