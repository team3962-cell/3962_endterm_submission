"""FIX67: in Local planner mode, ask before using the cloud model when the local model fails."""
from __future__ import annotations

from typing import Any, Callable

import pytest

from access_layer.app.session import AppSession
from access_layer.bridge import BridgePrompt
from access_layer.core import ModuleError
from access_layer.front import plan as real_plan
from access_layer.front.tagger import tag_request

from test_app import ACCOUNT, ALICE, _FakeAppBridge, _make_rpc, _record_success_submit, _send_policy

LOCAL_URL = "http://127.0.0.1:8080/v1"
CLOUD_URL = "https://cloud.example.test/v1"

VALID_DAG = (
    'action: dag\nthought: "send"\nnodes:\n'
    '  - {id: n1, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}\n'
)

LOOKUP_ALICE = 'action: lookup\ncalls:\n  - "check_registry(<name_1>)"\n'


def _make_stub_llm(fn: Callable[[list[dict[str, str]]], str], base_url: str) -> Callable[[list[dict[str, str]]], str]:
    def _call(messages: list[dict[str, str]]) -> str:
        return fn(messages)

    _call.base_url = base_url  # type: ignore[attr-defined]
    return _call


def _run_session(
    *,
    prompt_text: str | None = None,
    address_book: dict[str, str] | None = None,
    local_fn: Callable[[list[dict[str, str]]], str],
    cloud_fn: Callable[[list[dict[str, str]]], str] | None,
    on_question: Callable[[str, str, list[str]], str | None] | None = None,
    planner_mode: str = "local",
    cloud_threshold: int = 10000,
    cloud_planner_ask: bool = True,
) -> tuple[AppSession, _FakeAppBridge, list[str]]:
    calls: list[str] = []

    def _local(messages: list[dict[str, str]]) -> str:
        calls.append("local")
        return local_fn(messages)

    local_llm = _make_stub_llm(_local, LOCAL_URL)

    cloud_llm: Any = None
    if cloud_fn is not None:
        def _cloud(messages: list[dict[str, str]]) -> str:
            calls.append("cloud")
            return cloud_fn(messages)

        cloud_llm = _make_stub_llm(_cloud, CLOUD_URL)

    txs: dict[str, dict[str, Any]] = {}
    bridge = _FakeAppBridge(
        [
            BridgePrompt(
                id="p-fix67",
                text=prompt_text or f"Send 1 ETH to {ALICE}",
                account=ACCOUNT,
                chain_id=31337,
            )
        ],
        on_question=on_question or (lambda rid, txt, opts: "Approve"),
        on_submit=_record_success_submit(txs),
    )
    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=real_plan,
        llm=local_llm,
        cloud_llm=cloud_llm,
        rpc=_make_rpc(txs),
        address_book=address_book if address_book is not None else {},
        policy=_send_policy(),
        cloud_threshold=cloud_threshold,
        cloud_planner_ask=cloud_planner_ask,
        planner_mode=planner_mode,
        run_id_factory=lambda: "run-fix67",
    )
    session.run_once(timeout=5.0)
    return session, bridge, calls


def _planning_done_detail(bridge: _FakeAppBridge) -> dict[str, Any]:
    for _rid, phase, detail in reversed(bridge.statuses):
        if phase == "planning" and "model" in detail:
            return detail
    return {}


def test_local_plan_failed_asks_approve_escalates_and_records_egress() -> None:
    session, bridge, calls = _run_session(
        local_fn=lambda _m: "not valid yaml ::: [",
        cloud_fn=lambda _m: VALID_DAG,
        on_question=lambda rid, txt, opts: "Approve",
    )

    assert calls == ["local", "local", "cloud"]
    assert len(bridge.questions) == 1
    q_text = bridge.questions[0][1]
    assert q_text.startswith("Use the cloud model for this request?\n\n")
    assert "could not plan this request" in q_text
    assert bridge.questions[0][2] == ["Approve", "Deny"]

    assert _planning_done_detail(bridge).get("model") == "cloud"
    assert bridge.statuses[-1][1] == "done"

    egress = bridge.statuses[-1][2]["egress"]
    assert egress["local_model_calls"] == 2
    assert "cloud_model_label" in egress
    cloud_records = [r for r in egress["records"] if r.get("kind") == "cloud_model"]
    assert len(cloud_records) == 1
    rec = cloud_records[0]
    assert rec["purpose"] == "planning"
    assert rec["host"] == "cloud.example.test"
    sent_text = rec["sent"]
    assert "<crypto_address_1>" in sent_text
    assert "<amount_1>" in sent_text
    assert ALICE not in sent_text

    assert session.last_run_record is not None
    assert session.last_run_record["observed"]["outcome"] == "signed"
    rec_egress = session.last_run_record["external"]["egress"]
    assert any(r.get("kind") == "cloud_model" for r in rec_egress["records"])


def test_local_plan_failed_deny_has_no_cloud_record_and_new_message() -> None:
    _session, bridge, calls = _run_session(
        local_fn=lambda _m: "not valid yaml ::: [",
        cloud_fn=lambda _m: VALID_DAG,
        on_question=lambda rid, txt, opts: "Deny",
    )

    assert calls == ["local", "local"]
    assert len(bridge.questions) == 1
    assert bridge.statuses[-1][1] == "error"
    err = bridge.statuses[-1][2]
    assert err["code"] == "cloud_declined"
    assert err["message"] == "The request was not sent to the cloud model. Try a simpler request, or rephrase it."

    egress = err["egress"]
    assert egress["local_model_calls"] == 2
    assert "cloud_model_label" not in egress
    assert [r for r in egress["records"] if r.get("kind") == "cloud_model"] == []


def test_local_unreachable_asks_with_not_running_wording() -> None:
    def _unreachable(_m: list[dict[str, str]]) -> str:
        raise ModuleError("front.llm", "request_failed", "Connection refused", {"local": True})

    _session, bridge, calls = _run_session(
        local_fn=_unreachable,
        cloud_fn=lambda _m: VALID_DAG,
        on_question=lambda rid, txt, opts: "Approve",
    )

    assert calls == ["local", "cloud"]
    assert len(bridge.questions) == 1
    q_text = bridge.questions[0][1]
    assert q_text.startswith("Use the cloud model for this request?\n\n")
    assert "not running" in q_text
    assert bridge.questions[0][2] == ["Approve", "Deny"]
    assert _planning_done_detail(bridge).get("model") == "cloud"
    assert bridge.statuses[-1][1] == "done"


def test_local_too_many_turns_asks_and_escalates() -> None:
    cloud_turn = 0

    def _cloud(_m: list[dict[str, str]]) -> str:
        nonlocal cloud_turn
        cloud_turn += 1
        return LOOKUP_ALICE if cloud_turn == 1 else VALID_DAG

    _session, bridge, calls = _run_session(
        prompt_text="Send 1 ETH to Alice",
        address_book={"Alice": ALICE},
        local_fn=lambda _m: LOOKUP_ALICE,
        cloud_fn=_cloud,
        on_question=lambda rid, txt, opts: "Approve",
    )

    assert calls == ["local"] * 6 + ["cloud", "cloud"]
    assert len(bridge.questions) == 1
    assert bridge.questions[0][1].startswith("Use the cloud model for this request?\n\n")
    assert _planning_done_detail(bridge).get("model") == "cloud"
    assert bridge.statuses[-1][1] == "done"


def test_cloud_planner_ask_false_still_asks_on_failure_but_not_on_complex() -> None:
    # Failure with cloud_planner_ask=False STILL asks Approve / Deny.
    _s1, b_fail, calls_fail = _run_session(
        local_fn=lambda _m: "not yaml",
        cloud_fn=lambda _m: VALID_DAG,
        on_question=lambda rid, txt, opts: "Approve",
        cloud_threshold=10000,
        cloud_planner_ask=False,
    )
    assert calls_fail == ["local", "local", "cloud"]
    assert len(b_fail.questions) == 1
    assert b_fail.questions[0][1].startswith("Use the cloud model for this request?\n\n")
    assert b_fail.statuses[-1][1] == "done"

    # Complex request (score >= threshold) with cloud_planner_ask=False still does NOT ask.
    _s2, b_complex, calls_complex = _run_session(
        local_fn=lambda _m: "unused",
        cloud_fn=lambda _m: VALID_DAG,
        cloud_threshold=1,
        cloud_planner_ask=False,
    )
    assert calls_complex == ["cloud"]
    assert b_complex.questions == []
    assert b_complex.statuses[-1][1] == "done"


def test_no_cloud_model_configured_keeps_local_error_without_asking() -> None:
    _session, bridge, calls = _run_session(
        local_fn=lambda _m: "not yaml",
        cloud_fn=None,
    )

    assert calls == ["local", "local"]
    assert bridge.questions == []
    assert bridge.statuses[-1][1] == "error"
    assert bridge.statuses[-1][2]["code"] == "plan_failed"


@pytest.mark.parametrize(
    "error_code,missing",
    [
        ("ambiguous_prompt", "the amount to send"),
        ("unknown_contact", "Bob"),
        ("unsupported_action", "staking"),
    ],
)
def test_model_returned_error_never_falls_back_to_cloud(error_code: str, missing: str) -> None:
    reply = f'action: error\nerror: {error_code}\nmissing: "{missing}"\n'

    def _on_q(rid: str, txt: str, opts: list[str]) -> str | None:
        if "Cancel request" in opts:
            return "Cancel request"
        return "Approve"

    _session, bridge, calls = _run_session(
        local_fn=lambda _m: reply,
        cloud_fn=lambda _m: VALID_DAG,
        on_question=_on_q,
    )

    assert calls == ["local"]
    cloud_questions = [q for q in bridge.questions if q[1].startswith("Use the cloud model for this request?")]
    assert cloud_questions == []
    assert bridge.statuses[-1][1] == "error"


def test_cloud_mode_unchanged_no_question_and_cloud_plans() -> None:
    _session, bridge, calls = _run_session(
        local_fn=lambda _m: "unused",
        cloud_fn=lambda _m: VALID_DAG,
        planner_mode="cloud",
        cloud_threshold=10000,
        cloud_planner_ask=True,
    )

    assert calls == ["cloud"]
    assert bridge.questions == []
    assert _planning_done_detail(bridge).get("model") == "cloud"
    assert bridge.statuses[-1][1] == "done"


def test_cloud_call_failure_after_approve_still_recorded_in_egress() -> None:
    def _cloud_boom(_m: list[dict[str, str]]) -> str:
        raise ModuleError("front.llm", "http_error", "LLM endpoint returned HTTP 503", {"status": 503})

    session, bridge, calls = _run_session(
        local_fn=lambda _m: "not yaml",
        cloud_fn=_cloud_boom,
        on_question=lambda rid, txt, opts: "Approve",
    )

    assert calls == ["local", "local", "cloud"]
    assert len(bridge.questions) == 1
    assert bridge.statuses[-1][1] == "error"
    err = bridge.statuses[-1][2]
    assert err["code"] == "http_error"

    egress = err["egress"]
    assert egress["local_model_calls"] == 2
    assert "cloud_model_label" in egress
    cloud_records = [r for r in egress["records"] if r.get("kind") == "cloud_model"]
    assert len(cloud_records) == 1
    assert cloud_records[0]["purpose"] == "planning"
    assert cloud_records[0]["host"] == "cloud.example.test"
    sent_text = cloud_records[0]["sent"]
    assert "<crypto_address_1>" in sent_text
    assert ALICE not in sent_text

    assert session.last_run_record is not None
    rec_egress = session.last_run_record["external"]["egress"]
    assert any(r.get("kind") == "cloud_model" for r in rec_egress["records"])


def test_fl097_cloud_declined_friendly_text_says_rephrase() -> None:
    from access_layer.app.display_names import friendly_error_message

    text = friendly_error_message("cloud_declined", "")
    assert "rephrase" in text
    assert "turn off the cloud model" not in text


# FIX67 follow-up: a slow local model and an HTTP error from the local server (for example 400 when
# the request is longer than llama-server's context size) also offer the cloud model.


def test_local_timeout_asks_with_too_long_wording() -> None:
    def _slow(_m: list[dict[str, str]]) -> str:
        raise ModuleError("front.llm", "timeout", "LLM request timed out", {"local": True})

    _session, bridge, calls = _run_session(
        local_fn=_slow,
        cloud_fn=lambda _m: VALID_DAG,
        on_question=lambda rid, txt, opts: "Approve",
    )

    assert calls == ["local", "cloud"]
    assert len(bridge.questions) == 1
    q_text = bridge.questions[0][1]
    assert q_text.startswith("Use the cloud model for this request?\n\n")
    assert "took too long" in q_text
    assert _planning_done_detail(bridge).get("model") == "cloud"
    assert bridge.statuses[-1][1] == "done"


def test_local_http_400_asks_and_names_context_size() -> None:
    def _too_long(_m: list[dict[str, str]]) -> str:
        raise ModuleError("front.llm", "http_error", "Local model server returned HTTP 400", {"status": 400, "local": True})

    _session, bridge, calls = _run_session(
        local_fn=_too_long,
        cloud_fn=lambda _m: VALID_DAG,
        on_question=lambda rid, txt, opts: "Approve",
    )

    assert calls == ["local", "cloud"]
    q_text = bridge.questions[0][1]
    assert "context size" in q_text and "-c 32768" in q_text
    assert bridge.statuses[-1][1] == "done"


def test_local_http_400_deny_sends_nothing_to_cloud() -> None:
    def _too_long(_m: list[dict[str, str]]) -> str:
        raise ModuleError("front.llm", "http_error", "Local model server returned HTTP 400", {"status": 400, "local": True})

    _session, bridge, calls = _run_session(
        local_fn=_too_long,
        cloud_fn=lambda _m: VALID_DAG,
        on_question=lambda rid, txt, opts: "Deny",
    )

    assert calls == ["local"]
    assert bridge.statuses[-1][1] == "error"
    assert bridge.statuses[-1][2]["code"] == "cloud_declined"


def test_rejected_api_key_does_not_fall_back() -> None:
    def _key(_m: list[dict[str, str]]) -> str:
        raise ModuleError(
            "front.llm", "http_error", "The AI provider rejected the API key (HTTP 401).", {"status": 401, "key_rejected": True}
        )

    _session, bridge, calls = _run_session(local_fn=_key, cloud_fn=lambda _m: VALID_DAG)

    assert calls == ["local"]
    assert bridge.questions == []
    assert bridge.statuses[-1][1] == "error"


def test_local_http_400_without_cloud_model_explains_context_size() -> None:
    from access_layer.app.display_names import friendly_error_message

    msg = friendly_error_message("http_error", "Local model server returned HTTP 400", module="front.llm")
    assert "context size" in msg and "-c 32768" in msg


def test_cloud_http_400_gets_no_local_server_advice() -> None:
    # A cloud provider's 400 (bad request, bad model id) must not tell the user to restart llama-server.
    from access_layer.app.display_names import friendly_error_message

    msg = friendly_error_message("http_error", "LLM endpoint returned HTTP 400", module="front.llm")
    assert "llama-server" not in msg and "context size" not in msg


def test_remote_http_error_does_not_offer_cloud() -> None:
    # Only the model server on this computer counts as a local failure.
    def _remote(_m: list[dict[str, str]]) -> str:
        raise ModuleError("front.llm", "http_error", "LLM endpoint returned HTTP 400", {"status": 400})

    _session, bridge, calls = _run_session(local_fn=_remote, cloud_fn=lambda _m: VALID_DAG)

    assert calls == ["local"]
    assert bridge.questions == []
    assert bridge.statuses[-1][1] == "error"


def test_local_http_500_asks_without_blaming_context_size() -> None:
    def _crash(_m: list[dict[str, str]]) -> str:
        raise ModuleError("front.llm", "http_error", "Local model server returned HTTP 500", {"status": 500, "local": True})

    _session, bridge, calls = _run_session(
        local_fn=_crash,
        cloud_fn=lambda _m: VALID_DAG,
        on_question=lambda rid, txt, opts: "Approve",
    )

    assert calls == ["local", "cloud"]
    q_text = bridge.questions[0][1]
    assert "returned an error" in q_text and "context size" not in q_text
    assert bridge.statuses[-1][1] == "done"
