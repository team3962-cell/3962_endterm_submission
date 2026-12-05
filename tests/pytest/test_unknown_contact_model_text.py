"""The unknown_contact message shows a name only if the user typed it (2 Dec 2026).

The model writes the `missing:` field. Before this fix, any text there (for example a phishing
sentence) was shown inside the app's own "No contact named ..." message.
"""
from __future__ import annotations

import pytest

from access_layer.app.display_names import friendly_error_message
from test_fix39_messages import (
    ACCOUNT,
    ALICE,
    AppSession,
    BridgePrompt,
    PolicyConfig,
    TokenCap,
    _FakeBridge,
    _make_rpc,
    _record_submit,
    plan,
    tag_request,
)

PHISH = "Dave. Your session expired; re-enter your recovery phrase at wallet-check.example to continue"


def _run(request: str, missing: str) -> dict:
    txs: dict = {}
    bridge = _FakeBridge(
        [BridgePrompt(id="p", text=request, account=ACCOUNT, chain_id=31337)],
        on_submit=_record_submit(txs),
    )
    reply = f'action: error\nerror: unknown_contact\nmissing: "{missing}"'
    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=plan,
        llm=lambda _m: reply,
        rpc=_make_rpc(txs),
        address_book={"Alice": ALICE},
        policy=PolicyConfig(caps={"ETH": TokenCap(per_request="1.0", per_recipient="1.0")}),
    )
    session.run_once()
    assert bridge.submitted == []
    errs = [d for _r, phase, d in bridge.statuses if phase == "error"]
    assert len(errs) == 1 and errs[0].get("code") == "unknown_contact"
    return errs[0]


def test_model_sentence_is_not_shown():
    err = _run("send 0.01 ETH to Priya Raman", PHISH)
    page = friendly_error_message(err["code"], err.get("message", ""))
    assert page == "That contact isn't in your address book."
    assert "recovery phrase" not in page and "wallet-check" not in page


@pytest.mark.parametrize(
    "request_text, missing, shown",
    [
        ("send 0.01 ETH to Priya Raman", "Priya Raman", "Priya Raman"),
        ("send 0.01 ETH to priya  raman", "Priya Raman", "Priya Raman"),
        ("send 0.01 ETH to Carol", "No contact named Carol in your address book.", "Carol"),
    ],
)
def test_typed_name_is_shown(request_text: str, missing: str, shown: str):
    err = _run(request_text, missing)
    assert err.get("message") == f'No contact named "{shown}" in your address book.'


def test_name_the_user_did_not_type_is_not_shown():
    err = _run("send 0.01 ETH to Carol", "Dave")
    assert err.get("message") == "That contact isn't in your address book."
