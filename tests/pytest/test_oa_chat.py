"""Tests for Fix F1: OA chat (Open Anonymity) second cloud model path."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from access_layer.app.session import (
    AppSession,
    ModelOption,
    _RecordedLlm,
    load_settings,
)
from access_layer.bridge import BridgePrompt
from access_layer.core import ModuleError, PolicyConfig
from access_layer.front import PlanResult, TaggedRequest, tag_request

REPO_ROOT = (Path(__file__).resolve().parents[2] / "source")
ACCOUNT = "0x1111111111111111111111111111111111111111"
ALICE = "0x2222222222222222222222222222222222222222"


class _FakeRpc:
    def __init__(self, chain_id: int = 31337) -> None:
        self.chain_id = chain_id
        self.calls: list[tuple[str, list[Any]]] = []

    def call(self, method: str, params: list[Any]) -> Any:
        self.calls.append((method, list(params)))
        if method == "eth_chainId":
            return hex(self.chain_id)
        if method == "eth_getBalance":
            return hex(10 * 10**18)
        return "0x0"


class _FakeBridge:
    def __init__(self, prompts: list[BridgePrompt], *, answers: list[str] | None = None) -> None:
        self._prompts = list(prompts)
        self._answers = list(answers or [])
        self.statuses: list[tuple[str, str, dict[str, Any]]] = []
        self.questions: list[tuple[str, str, list[str]]] = []
        self.provider_options: dict[str, Any] | None = None
        self.cloud_reader_available: bool | None = None
        self.active_run_id: str | None = None
        self.error_record: dict[str, Any] | None = None

    def set_cloud_reader_available(self, available: bool) -> None:
        self.cloud_reader_available = available

    def set_provider_options(self, **kwargs: Any) -> None:
        self.provider_options = kwargs

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def page_url(self) -> str:
        return "http://127.0.0.1:8765/test"

    def wait_connected(self, timeout: float = 300.0) -> str:
        return ACCOUNT

    @property
    def chain_id(self) -> int:
        return 31337

    def next_prompt(self, timeout: float = 86400.0) -> BridgePrompt:
        if self._prompts:
            p = self._prompts.pop(0)
            self.active_run_id = p.id
            return p
        raise TimeoutError("no more prompts")

    def cancel_reason(self, run_id: str) -> tuple[str, str] | None:
        return None

    def send_status(self, run_id: str, phase: str, detail: dict[str, Any] | None = None) -> None:
        self.statuses.append((run_id, phase, dict(detail or {})))
        if phase == "error":
            self.error_record = dict(detail or {})

    def ask_question(self, run_id: str, question: str, choices: list[str]) -> str:
        self.questions.append((run_id, question, list(choices)))
        if self._answers:
            return self._answers.pop(0)
        return choices[0]

    def begin_run(self, run_id: str, *, account: str, chain_id: int) -> None:
        pass

    def end_run(self, run_id: str) -> None:
        pass

    def forget_run(self, run_id: str) -> None:
        pass

    def submit(self, run_id: str, step_id: str, sign_request: Any) -> dict[str, Any]:
        return {"status": "success", "hash": "0x" + "ab" * 32, "receipt": {"status": "0x1"}}

    def send_run_done(self, run_id: str, report: Any) -> None:
        pass


def _write_settings(tmp_path: Path, data: dict[str, Any]) -> Path:
    p = tmp_path / "app_settings.json"
    p.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return p


def _base_settings_data() -> dict[str, Any]:
    return {
        "address_book": str(REPO_ROOT / "examples" / "send_eth" / "address_book.json"),
        "policy": str(REPO_ROOT / "examples" / "send_eth" / "policy.json"),
        "rpc": "http://127.0.0.1:8545",
    }


def _install_oa(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub the network calls of access_layer.app.oa_tickets, and block oa-sdk.

    oa-sdk is no longer used. Blocking ``oa`` and ``oa_sdk`` proves the OA chat path never
    imports them (their ticket-code path needs the malicious ``privacypass-py``).
    """
    import sys

    from access_layer.app import oa_tickets

    monkeypatch.setitem(sys.modules, "oa", None)
    monkeypatch.setitem(sys.modules, "oa_sdk", None)
    monkeypatch.setitem(sys.modules, "privacypass_py", None)

    def request_unlinkable_key(ticket_file: Any, **kwargs: Any) -> dict[str, Any]:
        json.loads(Path(ticket_file).read_text(encoding="utf-8"))
        return {"key": "oa-test-key", "expires_at_unix": 1795028400}

    monkeypatch.setattr(oa_tickets, "request_unlinkable_key", request_unlinkable_key)
    monkeypatch.setattr(oa_tickets, "fetch_model_ticket_cost", lambda model, **kwargs: 1)


def _sample_tickets_json() -> dict[str, Any]:
    return {
        "data": {
            "tickets": {
                "active": [
                    {
                        "finalized_ticket": "tk_active_secret_001_AABBCCDDEEFF",
                        "status": "active",
                    },
                    {
                        "finalized_ticket": "tk_active_secret_002_112233445566",
                        "status": "active",
                    },
                ],
                "archived": [
                    {
                        "finalized_ticket": "tk_archived_secret_003_998877665544",
                        "status": "consumed",
                    }
                ],
            }
        }
    }


# =============================================================================
# 1. Settings validation tests
# =============================================================================


def test_oa_settings_valid_and_defaults(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tickets_file = tmp_path / "tickets.json"
    tickets_file.write_text(json.dumps(_sample_tickets_json()), encoding="utf-8")
    monkeypatch.setenv("OA_TICKETS_FILE", str(tickets_file))

    data = _base_settings_data()
    data["model_options"] = [
        {
            "id": "local-gemma",
            "label": "Gemma Local",
            "kind": "local",
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "local-model",
        },
        {
            "id": "zkapi-gemini",
            "label": "Gemini via OA chat",
            "kind": "oa",
            "base_url": "https://openrouter.ai/api/v1",
            "model": "google/gemini-2.0-flash",
        },
    ]

    settings = load_settings(_write_settings(tmp_path, data))
    assert len(settings.model_options) == 2
    zk_opt = next(o for o in settings.model_options if o.id == "zkapi-gemini")
    assert zk_opt.kind == "oa"
    assert zk_opt.tickets_env == "OA_TICKETS_FILE"
    assert zk_opt.timeout_seconds == 300  # whole-reply limit since FL-154
    assert settings.cloud_model_default == "zkapi-gemini"

    # Ticket strings must be in all_secrets and redacted from repr
    assert "tk_active_secret_001_AABBCCDDEEFF" in settings.all_secrets
    repr_str = repr(settings)
    assert "tk_active_secret_001_AABBCCDDEEFF" not in repr_str


def test_oa_settings_custom_tickets_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tickets_file = tmp_path / "my_tickets.json"
    tickets_file.write_text(json.dumps(_sample_tickets_json()), encoding="utf-8")
    monkeypatch.setenv("CUSTOM_ZKAPI_TICKETS", str(tickets_file))

    data = _base_settings_data()
    data["model_options"] = [
        {
            "id": "local-gemma",
            "label": "Gemma Local",
            "kind": "local",
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "local-model",
        },
        {
            "id": "zkapi-gemini",
            "label": "Gemini via OA chat",
            "kind": "oa",
            "base_url": "https://openrouter.ai/api/v1",
            "model": "google/gemini-2.0-flash",
            "tickets_env": "CUSTOM_ZKAPI_TICKETS",
            "timeout_seconds": 120,
        },
    ]

    settings = load_settings(_write_settings(tmp_path, data))
    zk_opt = next(o for o in settings.model_options if o.id == "zkapi-gemini")
    assert zk_opt.tickets_env == "CUSTOM_ZKAPI_TICKETS"
    assert zk_opt.timeout_seconds == 120
    assert "tk_active_secret_001_AABBCCDDEEFF" in settings.all_secrets


def test_oa_settings_rejects_unknown_fields(tmp_path: Path) -> None:
    data = _base_settings_data()
    data["model_options"] = [
        {
            "id": "local-gemma",
            "label": "Gemma Local",
            "kind": "local",
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "local-model",
        },
        {
            "id": "zkapi-gemini",
            "label": "Gemini via OA chat",
            "kind": "oa",
            "base_url": "https://openrouter.ai/api/v1",
            "model": "google/gemini-2.0-flash",
            "unexpected_field": "disallowed",
        },
    ]
    with pytest.raises(ModuleError) as exc_info:
        load_settings(_write_settings(tmp_path, data))
    assert exc_info.value.code == "bad_settings"
    assert "unknown model_options[1] fields" in exc_info.value.message


def test_oa_settings_rejects_api_key_env_on_zkapi(tmp_path: Path) -> None:
    data = _base_settings_data()
    data["model_options"] = [
        {
            "id": "local-gemma",
            "label": "Gemma Local",
            "kind": "local",
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "local-model",
        },
        {
            "id": "zkapi-gemini",
            "label": "Gemini via OA chat",
            "kind": "oa",
            "base_url": "https://openrouter.ai/api/v1",
            "model": "google/gemini-2.0-flash",
            "api_key_env": "SOME_KEY",
        },
    ]
    with pytest.raises(ModuleError) as exc_info:
        load_settings(_write_settings(tmp_path, data))
    assert exc_info.value.code == "bad_settings"


def test_oa_settings_rejects_tickets_env_on_local_or_cloud(tmp_path: Path) -> None:
    data = _base_settings_data()
    data["model_options"] = [
        {
            "id": "local-gemma",
            "label": "Gemma Local",
            "kind": "local",
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "local-model",
            "tickets_env": "OA_TICKETS_FILE",
        }
    ]
    with pytest.raises(ModuleError) as exc_info:
        load_settings(_write_settings(tmp_path, data))
    assert exc_info.value.code == "bad_settings"


def test_oa_settings_rejects_secrets_or_paths_in_settings_file(tmp_path: Path) -> None:
    # 1. Secret field name like "tickets" or "ticket_file" directly in settings JSON
    data = _base_settings_data()
    data["model_options"] = [
        {
            "id": "local-gemma",
            "label": "Gemma Local",
            "kind": "local",
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "local-model",
        },
        {
            "id": "zkapi-gemini",
            "label": "Gemini via OA chat",
            "kind": "oa",
            "base_url": "https://openrouter.ai/api/v1",
            "model": "google/gemini-2.0-flash",
            "ticket": "secret_ticket_123",
        },
    ]
    with pytest.raises(ModuleError) as exc1:
        load_settings(_write_settings(tmp_path, data))
    assert exc1.value.code == "key_in_settings_file"

    # 2. File path or raw ticket placed in tickets_env instead of env var name
    data2 = _base_settings_data()
    data2["model_options"] = [
        {
            "id": "local-gemma",
            "label": "Gemma Local",
            "kind": "local",
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "local-model",
        },
        {
            "id": "zkapi-gemini",
            "label": "Gemini via OA chat",
            "kind": "oa",
            "base_url": "https://openrouter.ai/api/v1",
            "model": "google/gemini-2.0-flash",
            "tickets_env": "/path/to/tickets.json",
        },
    ]
    with pytest.raises(ModuleError) as exc2:
        load_settings(_write_settings(tmp_path, data2))
    assert exc2.value.code == "key_in_settings_file"


def test_oa_hello_message_does_not_leak_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tickets_file = tmp_path / "tickets.json"
    tickets_file.write_text(json.dumps(_sample_tickets_json()), encoding="utf-8")
    monkeypatch.setenv("OA_TICKETS_FILE", str(tickets_file))

    data = _base_settings_data()
    data["model_options"] = [
        {
            "id": "local-gemma",
            "label": "Gemma Local",
            "kind": "local",
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "local-model",
        },
        {
            "id": "zkapi-gemini",
            "label": "Gemini via OA chat",
            "kind": "oa",
            "base_url": "https://openrouter.ai/api/v1",
            "model": "google/gemini-2.0-flash",
        },
    ]
    settings = load_settings(_write_settings(tmp_path, data))

    bridge = _FakeBridge([])
    rpc = _FakeRpc(31337)
    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=lambda *args, **kwargs: None,
        llm=lambda msgs: "",
        rpc=rpc,
        address_book={},
        policy=PolicyConfig(auto_approve_limit={}),
        model_options=settings.model_options,
        model_default=settings.model_default,
        cloud_model_default=settings.cloud_model_default,
        secret_values=settings.all_secrets,
    )

    opts = bridge.provider_options
    assert opts is not None
    assert "model_options" in opts
    model_opts = opts["model_options"]
    assert len(model_opts) == 2
    zk_entry = next(o for o in model_opts if o["id"] == "zkapi-gemini")
    assert zk_entry == {"id": "zkapi-gemini", "label": "Gemini via OA chat", "kind": "oa"}
    assert "tickets_env" not in zk_entry
    assert "base_url" not in zk_entry


# =============================================================================
# 2. Missing library / missing tickets / exhausted / unreachable refusal tests
# =============================================================================


def test_oa_model_not_offered_by_oa_refusal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tickets_file = tmp_path / "tickets.json"
    tickets_file.write_text(json.dumps(_sample_tickets_json()), encoding="utf-8")
    monkeypatch.setenv("OA_TICKETS_FILE", str(tickets_file))

    _install_oa(monkeypatch)
    from access_layer.app import oa_tickets

    def not_offered(model: str, **kwargs: Any) -> int:
        raise oa_tickets.TicketRedeemError("model_not_available", f"Open Anonymity does not offer model {model!r}")

    monkeypatch.setattr(oa_tickets, "fetch_model_ticket_cost", not_offered)

    data = _base_settings_data()
    data["model_options"] = [
        {
            "id": "local-gemma",
            "label": "Gemma Local",
            "kind": "local",
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "local-model",
        },
        {
            "id": "zkapi-gemini",
            "label": "Gemini via OA chat",
            "kind": "oa",
            "base_url": "https://openrouter.ai/api/v1",
            "model": "google/gemini-2.0-flash",
        },
    ]
    settings = load_settings(_write_settings(tmp_path, data))

    prompt = BridgePrompt(
        id="run-zkapi-model-err",
        text="send 1 ETH to Alice",
        account=ACCOUNT,
        chain_id=31337,
        attachments=[],
        cloud_model="zkapi-gemini",
    )
    bridge = _FakeBridge([prompt])
    rpc = _FakeRpc(31337)

    standard_llm_called = False

    def standard_llm(msgs: list[dict[str, str]]) -> str:
        nonlocal standard_llm_called
        standard_llm_called = True
        return ""

    def mock_planner(tagged: Any, book: Any, llm: Any, choose: Any, **kwargs: Any) -> Any:
        cloud_llm = kwargs.get("cloud_llm")
        assert cloud_llm is not None
        return cloud_llm([{"role": "user", "content": "plan"}])

    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=mock_planner,
        llm=standard_llm,
        rpc=rpc,
        address_book={"Alice": ALICE},
        policy=PolicyConfig(auto_approve_limit={}),
        model_options=settings.model_options,
        model_default=settings.model_default,
        cloud_model_default=settings.cloud_model_default,
        secret_values=settings.all_secrets,
        cloud_threshold=1,
        cloud_planner_ask=False,
    )

    session.run_once()

    assert bridge.statuses[-1][1] == "error"
    err = bridge.statuses[-1][2]
    assert err["code"] == "oa_model_unavailable"
    assert "google/gemini-2.0-flash" in err["message"]
    assert not standard_llm_called  # NO fallback to Gemini / standard key


def test_oa_missing_tickets_file_refusal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_oa(monkeypatch)
    # 1. Env var unset
    monkeypatch.delenv("OA_TICKETS_FILE", raising=False)

    data = _base_settings_data()
    data["model_options"] = [
        {
            "id": "local-gemma",
            "label": "Gemma Local",
            "kind": "local",
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "local-model",
        },
        {
            "id": "zkapi-gemini",
            "label": "Gemini via OA chat",
            "kind": "oa",
            "base_url": "https://openrouter.ai/api/v1",
            "model": "google/gemini-2.0-flash",
        },
    ]
    settings = load_settings(_write_settings(tmp_path, data))

    prompt = BridgePrompt(
        id="run-zkapi-no-env",
        text="send 1 ETH to Alice",
        account=ACCOUNT,
        chain_id=31337,
        attachments=[],
        cloud_model="zkapi-gemini",
    )
    bridge = _FakeBridge([prompt])
    rpc = _FakeRpc(31337)

    standard_called = False

    def standard_llm(msgs: list[dict[str, str]]) -> str:
        nonlocal standard_called
        standard_called = True
        return ""

    def mock_planner(tagged: Any, book: Any, llm: Any, choose: Any, **kwargs: Any) -> Any:
        cloud_llm = kwargs.get("cloud_llm")
        return cloud_llm([{"role": "user", "content": "plan"}])

    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=mock_planner,
        llm=standard_llm,
        rpc=rpc,
        address_book={"Alice": ALICE},
        policy=PolicyConfig(auto_approve_limit={}),
        model_options=settings.model_options,
        model_default=settings.model_default,
        cloud_model_default=settings.cloud_model_default,
        cloud_threshold=1,
        cloud_planner_ask=False,
    )

    session.run_once()

    assert bridge.statuses[-1][1] == "error"
    err = bridge.statuses[-1][2]
    assert err["code"] == "oa_tickets_missing"
    assert "OA_TICKETS_FILE" in err["message"]
    assert not standard_called  # NO fallback to Gemini / standard key


def test_oa_tickets_file_unreadable_refusal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_oa(monkeypatch)
    bad_file = tmp_path / "corrupt_tickets.json"
    bad_file.write_text("this is not json {{{", encoding="utf-8")
    monkeypatch.setenv("OA_TICKETS_FILE", str(bad_file))

    data = _base_settings_data()
    data["model_options"] = [
        {
            "id": "local-gemma",
            "label": "Gemma Local",
            "kind": "local",
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "local-model",
        },
        {
            "id": "zkapi-gemini",
            "label": "Gemini via OA chat",
            "kind": "oa",
            "base_url": "https://openrouter.ai/api/v1",
            "model": "google/gemini-2.0-flash",
        },
    ]
    settings = load_settings(_write_settings(tmp_path, data))

    prompt = BridgePrompt(
        id="run-zkapi-bad-file",
        text="send 1 ETH to Alice",
        account=ACCOUNT,
        chain_id=31337,
        attachments=[],
        cloud_model="zkapi-gemini",
    )
    bridge = _FakeBridge([prompt])
    rpc = _FakeRpc(31337)

    standard_called = False

    def standard_llm(msgs: list[dict[str, str]]) -> str:
        nonlocal standard_called
        standard_called = True
        return ""

    def mock_planner(tagged: Any, book: Any, llm: Any, choose: Any, **kwargs: Any) -> Any:
        cloud_llm = kwargs.get("cloud_llm")
        return cloud_llm([{"role": "user", "content": "plan"}])

    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=mock_planner,
        llm=standard_llm,
        rpc=rpc,
        address_book={"Alice": ALICE},
        policy=PolicyConfig(auto_approve_limit={}),
        model_options=settings.model_options,
        model_default=settings.model_default,
        cloud_model_default=settings.cloud_model_default,
        cloud_threshold=1,
        cloud_planner_ask=False,
    )

    session.run_once()

    assert bridge.statuses[-1][1] == "error"
    err = bridge.statuses[-1][2]
    assert err["code"] == "oa_tickets_unreadable"
    assert not standard_called


def test_oa_credits_exhausted_refusal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_oa(monkeypatch)
    tickets_file = tmp_path / "tickets.json"
    tickets_file.write_text(json.dumps(_sample_tickets_json()), encoding="utf-8")
    monkeypatch.setenv("OA_TICKETS_FILE", str(tickets_file))

    from access_layer.app import oa_tickets as oa

    def fake_request_key(*args: Any, **kwargs: Any) -> Any:
        raise oa.TicketRedeemError("tickets_exhausted", "need 1 tickets, have 0 active")

    monkeypatch.setattr(oa, "request_unlinkable_key", fake_request_key)

    data = _base_settings_data()
    data["model_options"] = [
        {
            "id": "local-gemma",
            "label": "Gemma Local",
            "kind": "local",
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "local-model",
        },
        {
            "id": "zkapi-gemini",
            "label": "Gemini via OA chat",
            "kind": "oa",
            "base_url": "https://openrouter.ai/api/v1",
            "model": "google/gemini-2.0-flash",
        },
    ]
    settings = load_settings(_write_settings(tmp_path, data))

    prompt = BridgePrompt(
        id="run-zkapi-exhausted",
        text="send 1 ETH to Alice",
        account=ACCOUNT,
        chain_id=31337,
        attachments=[],
        cloud_model="zkapi-gemini",
    )
    bridge = _FakeBridge([prompt])
    rpc = _FakeRpc(31337)

    standard_called = False

    def standard_llm(msgs: list[dict[str, str]]) -> str:
        nonlocal standard_called
        standard_called = True
        return ""

    def mock_planner(tagged: Any, book: Any, llm: Any, choose: Any, **kwargs: Any) -> Any:
        cloud_llm = kwargs.get("cloud_llm")
        return cloud_llm([{"role": "user", "content": "plan"}])

    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=mock_planner,
        llm=standard_llm,
        rpc=rpc,
        address_book={"Alice": ALICE},
        policy=PolicyConfig(auto_approve_limit={}),
        model_options=settings.model_options,
        model_default=settings.model_default,
        cloud_model_default=settings.cloud_model_default,
        cloud_threshold=1,
        cloud_planner_ask=False,
    )

    session.run_once()

    assert bridge.statuses[-1][1] == "error"
    err = bridge.statuses[-1][2]
    assert err["code"] == "oa_exhausted"
    assert "credits exhausted" in err["message"].lower()
    assert not standard_called


def test_oa_server_unreachable_refusal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_oa(monkeypatch)
    tickets_file = tmp_path / "tickets.json"
    tickets_file.write_text(json.dumps(_sample_tickets_json()), encoding="utf-8")
    monkeypatch.setenv("OA_TICKETS_FILE", str(tickets_file))

    from access_layer.app import oa_tickets as oa

    def fake_request_key(*args: Any, **kwargs: Any) -> Any:
        raise oa.TicketRedeemError("unreachable", "key request failed: HTTP 503", status=503)

    monkeypatch.setattr(oa, "request_unlinkable_key", fake_request_key)

    data = _base_settings_data()
    data["model_options"] = [
        {
            "id": "local-gemma",
            "label": "Gemma Local",
            "kind": "local",
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "local-model",
        },
        {
            "id": "zkapi-gemini",
            "label": "Gemini via OA chat",
            "kind": "oa",
            "base_url": "https://openrouter.ai/api/v1",
            "model": "google/gemini-2.0-flash",
        },
    ]
    settings = load_settings(_write_settings(tmp_path, data))

    prompt = BridgePrompt(
        id="run-zkapi-503",
        text="send 1 ETH to Alice",
        account=ACCOUNT,
        chain_id=31337,
        attachments=[],
        cloud_model="zkapi-gemini",
    )
    bridge = _FakeBridge([prompt])
    rpc = _FakeRpc(31337)

    standard_called = False

    def standard_llm(msgs: list[dict[str, str]]) -> str:
        nonlocal standard_called
        standard_called = True
        return ""

    def mock_planner(tagged: Any, book: Any, llm: Any, choose: Any, **kwargs: Any) -> Any:
        cloud_llm = kwargs.get("cloud_llm")
        return cloud_llm([{"role": "user", "content": "plan"}])

    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=mock_planner,
        llm=standard_llm,
        rpc=rpc,
        address_book={"Alice": ALICE},
        policy=PolicyConfig(auto_approve_limit={}),
        model_options=settings.model_options,
        model_default=settings.model_default,
        cloud_model_default=settings.cloud_model_default,
        cloud_threshold=1,
        cloud_planner_ask=False,
    )

    session.run_once()

    assert bridge.statuses[-1][1] == "error"
    err = bridge.statuses[-1][2]
    assert err["code"] == "oa_unreachable"
    assert not standard_called


# =============================================================================
# 3. Successful unlinkable request, consent prompt, redaction, and egress records
# =============================================================================


def test_oa_planning_success_and_egress_and_redaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_oa(monkeypatch)
    tickets_file = tmp_path / "tickets.json"
    tickets_file.write_text(json.dumps(_sample_tickets_json()), encoding="utf-8")
    monkeypatch.setenv("OA_TICKETS_FILE", str(tickets_file))

    ephemeral_key = "oa-ephemeral-key-xyz987"
    received_auth_headers: list[str] = []
    received_payloads: list[str] = []

    from access_layer.app import oa_tickets as oa

    def fake_request_key(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {
            "key": ephemeral_key,
            "tickets_consumed": 1,
            "station_id": "station-test-01",
            "expires_at": "2026-11-18T20:00:00Z",
            "expires_at_unix": 1795028400,
        }

    monkeypatch.setattr(oa, "request_unlinkable_key", fake_request_key)

    # Monkeypatch urllib.request in front.llm to capture outbound HTTP call
    from access_layer.front import llm as front_llm

    class _FakeHttpResponse:
        def __init__(self, body: bytes) -> None:
            self._body = body

        def read(self) -> bytes:
            return self._body

        def __enter__(self) -> _FakeHttpResponse:
            return self

        def __exit__(self, *args: Any) -> None:
            pass

    def fake_urlopen(req: Any, timeout: float = 60.0) -> Any:
        auth = req.headers.get("Authorization") or req.headers.get("authorization")
        if auth:
            received_auth_headers.append(auth)
        data = req.data.decode("utf-8") if req.data else ""
        received_payloads.append(data)
        # Return a valid empty plan response
        response_json = {
            "choices": [
                {
                    "message": {
                        "content": '{"plan": [{"tool": "send", "to": "<name_1>", "amount": "<amount_1>"}]}'
                    }
                }
            ]
        }
        return _FakeHttpResponse(json.dumps(response_json).encode("utf-8"))

    monkeypatch.setattr(front_llm._NO_REDIRECT_OPENER, "open", fake_urlopen)

    data = _base_settings_data()
    data["model_options"] = [
        {
            "id": "local-gemma",
            "label": "Gemma Local",
            "kind": "local",
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "local-model",
        },
        {
            "id": "zkapi-gemini",
            "label": "Gemini 2.0 Flash via OA chat (Open Anonymity)",
            "kind": "oa",
            "base_url": "https://openrouter.ai/api/v1",
            "model": "google/gemini-2.0-flash",
        },
    ]
    settings = load_settings(_write_settings(tmp_path, data))

    prompt = BridgePrompt(
        id="run-zkapi-success",
        text="send 1 ETH to Alice",
        account=ACCOUNT,
        chain_id=31337,
        attachments=[],
        cloud_model="zkapi-gemini",
    )
    # Answers "Approve" to the cloud consent prompt
    bridge = _FakeBridge([prompt], answers=["Approve"])
    rpc = _FakeRpc(31337)

    def fake_planner(
        tagged: Any, book: Any, local_llm: Any, choose: Any, **kwargs: Any
    ) -> PlanResult:
        cloud_llm = kwargs.get("cloud_llm")
        confirm_cloud = kwargs.get("confirm_cloud")
        assert confirm_cloud is not None
        assert confirm_cloud("complex request") is True
        resp = cloud_llm([{"role": "user", "content": "Please plan for <name_1>"}])
        return PlanResult(
            nodes=[],
            entries=tagged.entries,
            dag_text="",
            transcript=[],
            used="cloud",
            complexity=15,
            preview=False,
        )

    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=fake_planner,
        llm=lambda msgs: "",
        rpc=rpc,
        address_book={"Alice": ALICE},
        policy=PolicyConfig(auto_approve_limit={}),
        model_options=settings.model_options,
        model_default=settings.model_default,
        cloud_model_default=settings.cloud_model_default,
        secret_values=settings.all_secrets,
        cloud_threshold=1,
        cloud_planner_ask=True,
    )

    session.run_once()

    # 1. Cloud consent prompt appeared
    assert len(bridge.questions) == 1
    assert "Use the cloud model" in bridge.questions[0][1]

    # 2. Outbound request reached openrouter with ephemeral key
    assert len(received_auth_headers) == 1
    assert received_auth_headers[0] == f"Bearer {ephemeral_key}"

    # 3. Request payload contains masked prompt, not Alice's address
    assert len(received_payloads) == 1
    assert "<name_1>" in received_payloads[0]
    assert ALICE not in received_payloads[0]

    # 4. Egress record has unlinkable=True and provider named
    egress_statuses = [
        detail["egress"]
        for _, _, detail in bridge.statuses
        if "egress" in detail and detail["egress"].get("records")
    ]
    assert len(egress_statuses) >= 1
    last_egress = egress_statuses[-1]
    records = last_egress["records"]
    cloud_rec = next(r for r in records if r["kind"] == "cloud_model")
    assert cloud_rec["unlinkable"] is True
    assert "Open Anonymity" in cloud_rec.get("provider", "")

    # 5. Secrets (tickets and derived key) NEVER appear in egress records
    sent_text = cloud_rec["sent"]
    assert ephemeral_key not in sent_text
    assert "tk_active_secret_001_AABBCCDDEEFF" not in sent_text


def test_oa_consent_declined_aborts_without_network_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_oa(monkeypatch)
    tickets_file = tmp_path / "tickets.json"
    tickets_file.write_text(json.dumps(_sample_tickets_json()), encoding="utf-8")
    monkeypatch.setenv("OA_TICKETS_FILE", str(tickets_file))

    from access_layer.app import oa_tickets as oa

    request_key_called = False

    def fake_request_key(*args: Any, **kwargs: Any) -> Any:
        nonlocal request_key_called
        request_key_called = True
        return {"key": "test"}

    monkeypatch.setattr(oa, "request_unlinkable_key", fake_request_key)

    data = _base_settings_data()
    data["model_options"] = [
        {
            "id": "local-gemma",
            "label": "Gemma Local",
            "kind": "local",
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "local-model",
        },
        {
            "id": "zkapi-gemini",
            "label": "Gemini 2.0 Flash via OA chat",
            "kind": "oa",
            "base_url": "https://openrouter.ai/api/v1",
            "model": "google/gemini-2.0-flash",
        },
    ]
    settings = load_settings(_write_settings(tmp_path, data))

    prompt = BridgePrompt(
        id="run-zkapi-decline",
        text="send 1 ETH to Alice",
        account=ACCOUNT,
        chain_id=31337,
        attachments=[],
        cloud_model="zkapi-gemini",
    )
    # Answers "Deny" to the consent question
    bridge = _FakeBridge([prompt], answers=["Deny"])
    rpc = _FakeRpc(31337)

    def fake_planner(
        tagged: Any, book: Any, local_llm: Any, choose: Any, **kwargs: Any
    ) -> PlanResult:
        confirm_cloud = kwargs.get("confirm_cloud")
        assert confirm_cloud is not None
        confirmed = confirm_cloud("complex request")
        if not confirmed:
            raise ModuleError("front.planner", "cloud_declined", "User declined cloud model")
        return PlanResult(nodes=[], entries=[], dag_text="", transcript=[], used="cloud")

    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=fake_planner,
        llm=lambda msgs: "",
        rpc=rpc,
        address_book={"Alice": ALICE},
        policy=PolicyConfig(auto_approve_limit={}),
        model_options=settings.model_options,
        model_default=settings.model_default,
        cloud_model_default=settings.cloud_model_default,
        cloud_threshold=1,
        cloud_planner_ask=True,
    )

    session.run_once()

    assert bridge.statuses[-1][1] == "error"
    err = bridge.statuses[-1][2]
    assert err["code"] == "cloud_declined"
    assert not request_key_called


def test_oa_cloud_reader_success(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_oa(monkeypatch)
    tickets_file = tmp_path / "tickets.json"
    tickets_file.write_text(json.dumps(_sample_tickets_json()), encoding="utf-8")
    monkeypatch.setenv("OA_TICKETS_FILE", str(tickets_file))

    ephemeral_key = "oa-ephemeral-reader-key-123"
    from access_layer.app import oa_tickets as oa

    monkeypatch.setattr(
        oa,
        "request_unlinkable_key",
        lambda *args, **kwargs: {
            "key": ephemeral_key,
            "tickets_consumed": 1,
            "station_id": "station-reader",
            "expires_at_unix": 1795028400,
        },
    )

    from access_layer.front import llm as front_llm

    class _FakeHttpResponse:
        def __init__(self, body: bytes) -> None:
            self._body = body

        def read(self) -> bytes:
            return self._body

        def __enter__(self) -> _FakeHttpResponse:
            return self

        def __exit__(self, *args: Any) -> None:
            pass

    def fake_urlopen(req: Any, timeout: float = 60.0) -> Any:
        return _FakeHttpResponse(
            json.dumps({"choices": [{"message": {"content": "extracted invoice amount 50"}}]}).encode("utf-8")
        )

    monkeypatch.setattr(front_llm._NO_REDIRECT_OPENER, "open", fake_urlopen)

    data = _base_settings_data()
    data["model_options"] = [
        {
            "id": "local-gemma",
            "label": "Gemma Local",
            "kind": "local",
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "local-model",
        },
        {
            "id": "zkapi-gemini",
            "label": "Gemini via OA chat",
            "kind": "oa",
            "base_url": "https://openrouter.ai/api/v1",
            "model": "google/gemini-2.0-flash",
        },
    ]
    settings = load_settings(_write_settings(tmp_path, data))

    from access_layer.dag import Node
    from access_layer.bridge import BridgeAttachment

    prompt = BridgePrompt(
        id="run-zkapi-reader",
        text="pay the invoice in the document",
        account=ACCOUNT,
        chain_id=31337,
        reader="cloud",
        cloud_model="zkapi-gemini",
        attachments=[BridgeAttachment(kind="doc", mime="text/plain", data=b"Invoice amount: 50 USDC to Alice")],
    )
    bridge = _FakeBridge([prompt])
    rpc = _FakeRpc(31337)

    # Planner proposes a doc_search node
    def fake_planner(tagged: Any, book: Any, local_llm: Any, choose: Any, **kwargs: Any) -> PlanResult:
        nodes = [Node(id="n1", type="tool", call='doc_search(<doc_1>, "text", "summary")', parents=[])]
        return PlanResult(nodes=nodes, entries=tagged.entries, dag_text="n1", transcript=[], used="local")

    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=fake_planner,
        llm=lambda msgs: "",
        rpc=rpc,
        address_book={"Alice": ALICE},
        policy=PolicyConfig(auto_approve_limit={}),
        model_options=settings.model_options,
        model_default=settings.model_default,
        cloud_model_default=settings.cloud_model_default,
        secret_values=settings.all_secrets,
        allow_remote_extractor=True,
    )

    session.run_once()

    egress_statuses = [
        detail["egress"]
        for _, _, detail in bridge.statuses
        if "egress" in detail and detail["egress"].get("records")
    ]
    assert len(egress_statuses) >= 1
    records = egress_statuses[-1]["records"]
    cloud_rec = next(r for r in records if r["kind"] == "cloud_model")
    assert cloud_rec["unlinkable"] is True
    assert "Open Anonymity" in cloud_rec.get("provider", "")
    assert cloud_rec["purpose"] == "reading a document"
    assert ephemeral_key not in cloud_rec["sent"]


def test_app_main_leaves_oa_for_the_session(tmp_path: Path) -> None:
    """python -m access_layer.app must not build a keyless client for kind zkapi."""
    from access_layer.app.__main__ import build_llm_clients
    from access_layer.app.session import OaChatLlm

    data = _base_settings_data()
    data["model_options"] = [
        {
            "id": "local-gemma",
            "label": "Gemma Local",
            "kind": "local",
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "local-model",
        },
        {
            "id": "zkapi-gemini",
            "label": "Gemini via OA chat",
            "kind": "oa",
            "base_url": "https://openrouter.ai/api/v1",
            "model": "google/gemini-2.0-flash",
        },
    ]
    settings = load_settings(_write_settings(tmp_path, data))
    clients = build_llm_clients(settings)
    assert "zkapi-gemini" not in clients
    assert settings.model_default in clients
    session = AppSession(
        bridge=_FakeBridge([]),
        tagger=tag_request,
        planner=lambda *args, **kwargs: None,
        llm=clients[settings.model_default],
        rpc=_FakeRpc(),
        address_book={"Alice": ALICE},
        policy=PolicyConfig(auto_approve_limit={}),
        model_options=settings.model_options,
        model_default=settings.model_default,
        cloud_model_default=settings.cloud_model_default,
        llm_clients=clients,
    )
    opt = next(o for o in settings.model_options if o.kind == "oa")
    client = session._get_llm_client(opt)
    assert isinstance(client, OaChatLlm)
    assert client._register_secret == session._register_secret


def test_oa_ticket_code_redemption_via_setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_oa(monkeypatch)
    monkeypatch.delenv("OA_TICKETS_FILE", raising=False)
    added_calls: list[tuple[str, Path]] = []

    from access_layer.app import oa_tickets

    def fake_redeem(code: str, out: Any, **kwargs: Any) -> oa_tickets.RedeemResult:
        p = Path(out)
        added_calls.append((code, p))
        p.write_text(json.dumps(_sample_tickets_json()), encoding="utf-8")
        return oa_tickets.RedeemResult(
            tickets_issued=1,
            tickets_added=1,
            out_path=p,
            key_id="00" * 32,
            expires_at=None,
            resumed=False,
        )

    monkeypatch.setattr(oa_tickets, "redeem_ticket_code", fake_redeem)

    data = _base_settings_data()
    data["model_options"] = [
        {
            "id": "gemma-e4b",
            "label": "Gemma 4 E4B (local)",
            "kind": "local",
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "local-model",
        },
        {
            "id": "zkapi-gemini",
            "label": "Gemini via OA chat",
            "kind": "oa",
            "base_url": "https://openrouter.ai/api/v1",
            "model": "google/gemini-2.5-flash",
        },
    ]
    settings = load_settings(_write_settings(tmp_path, data))
    env_path = tmp_path / ".env"

    session = AppSession(
        bridge=_FakeBridge([]),
        tagger=tag_request,
        planner=lambda *args, **kwargs: None,
        llm=lambda msgs: "",
        rpc=_FakeRpc(31337),
        address_book={"Alice": ALICE},
        policy=PolicyConfig(auto_approve_limit={}),
        model_options=settings.model_options,
        model_default=settings.model_default,
        cloud_model_default=settings.cloud_model_default,
        env_path=env_path,
    )

    msg_out = session.apply_page_setup({
        "cloud_model": "zkapi-gemini",
        "ticket_code": "Dw2NgNdQ7NpdWhHP6eyD0002",
        "cloud_threshold": 10,
    })
    assert msg_out == "Settings saved."
    assert len(added_calls) == 1
    assert added_calls[0][0] == "Dw2NgNdQ7NpdWhHP6eyD0002"
    expected_path = tmp_path / ".oa_tickets.json"
    assert expected_path.is_file()
    import os
    assert os.environ.get("OA_TICKETS_FILE") == str(expected_path)
    assert "OA_TICKETS_FILE=" in env_path.read_text(encoding="utf-8")
    zk_setup = next(m for m in session._cloud_setup_models() if m["id"] == "zkapi-gemini")
    assert zk_setup["key_set"] is True
    assert "tk_active_secret_001_AABBCCDDEEFF" in session._secret_values
    assert "Dw2NgNdQ7NpdWhHP6eyD0002" in session._secret_values


def test_oa_stays_ready_while_its_key_is_live_after_the_last_ticket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FL-157: spending the last ticket on a key must not make the page switch to another cloud model."""
    import time

    from access_layer.app.session import OaChatLlm

    _install_oa(monkeypatch)
    tickets_file = tmp_path / "tickets.json"
    spent =_sample_tickets_json()
    spent["data"]["tickets"]["active"] = []  # the last ticket went on the live key
    tickets_file.write_text(json.dumps(spent), encoding="utf-8")
    monkeypatch.setenv("OA_TICKETS_FILE", str(tickets_file))
    data = _base_settings_data()
    data["model_options"] = [
        {"id": "gemma-e4b", "label": "Gemma (local)", "kind": "local",
         "base_url": "http://127.0.0.1:8080/v1", "model": "local-model"},
        {"id": "zkapi-gemini", "label": "Gemini via OA chat", "kind": "oa",
         "base_url": "https://openrouter.ai/api/v1", "model": "google/gemini-2.5-flash"},
    ]
    settings = load_settings(_write_settings(tmp_path, data))
    session = AppSession(
        bridge=_FakeBridge([]), tagger=tag_request, planner=lambda *a, **k: None, llm=lambda msgs: "",
        rpc=_FakeRpc(31337), address_book={"Alice": ALICE}, policy=PolicyConfig(auto_approve_limit={}),
        model_options=settings.model_options, model_default=settings.model_default,
        cloud_model_default=settings.cloud_model_default, env_path=tmp_path / ".env",
    )

    def zk_entry() -> dict[str, Any]:
        return next(m for m in session._cloud_setup_models() if m["id"] == "zkapi-gemini")

    assert zk_entry()["active_tickets"] == 0
    assert zk_entry()["key_set"] is False  # no tickets, no key

    client = session._get_llm_client(next(o for o in settings.model_options if o.kind == "oa"))
    assert isinstance(client, OaChatLlm)
    client._active_key = "sk-or-live-key"
    client._expires_at_unix = time.time() + 600
    assert zk_entry()["key_set"] is True  # the last ticket bought this key; prompts still run on it

    client._expires_at_unix = time.time() + 10  # about to expire: the next call would need a ticket
    assert zk_entry()["key_set"] is False


def _run_exhausted_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answers: list[str] | None, *, key_refused: str | None = None
):
    _install_oa(monkeypatch)
    tickets_file = tmp_path / "tickets.json"
    tickets_file.write_text(json.dumps({"tickets": []}), encoding="utf-8")
    monkeypatch.setenv("OA_TICKETS_FILE", str(tickets_file))
    monkeypatch.setenv("ACCESS_LAYER_LLM_API_KEY", "sk-fallback-cloud-key")

    from access_layer.app import oa_tickets

    def fail_exhausted(*args: Any, **kwargs: Any) -> Any:
        raise oa_tickets.TicketRedeemError("tickets_exhausted", "no tickets left")

    monkeypatch.setattr(oa_tickets, "request_unlinkable_key", fail_exhausted)
    if key_refused is not None:
        # The station sells a key, then OpenRouter refuses it with this reason (FL-151).
        from access_layer.app import session as sess_mod

        monkeypatch.setattr(oa_tickets, "fetch_model_ticket_cost", lambda model: 1)
        monkeypatch.setattr(
            oa_tickets,
            "request_unlinkable_key",
            lambda path, ticket_count=1: {"key": "sk-ephemeral-refused", "expires_at_unix": 9_999_999_999.0},
        )

        def refused_llm(base_url: str, model: str, api_key: str, **kwargs: Any) -> Any:
            def _call(messages: list[dict[str, str]]) -> str:
                raise ModuleError(
                    "front.llm", "http_error", "LLM endpoint returned HTTP 402",
                    {"status": 402, "provider_message": key_refused},
                )

            return _call

        monkeypatch.setattr(sess_mod, "make_llm", refused_llm)

    data = _base_settings_data()
    data["model_options"] = [
        {
            "id": "gemma-e4b",
            "label": "Gemma 4 E4B (local)",
            "kind": "local",
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "local-model",
        },
        {
            "id": "zkapi-gemini",
            "label": "Gemini via OA chat",
            "kind": "oa",
            "base_url": "https://openrouter.ai/api/v1",
            "model": "google/gemini-2.5-flash",
        },
        {
            "id": "gemini-flash",
            "label": "Gemini Flash (cloud)",
            "kind": "cloud",
            "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
            "model": "gemini-flash-latest",
            "api_key_env": "ACCESS_LAYER_LLM_API_KEY",
        },
    ]
    settings = load_settings(_write_settings(tmp_path, data))
    fallback_called = False

    def fake_fallback_llm(msgs: list[dict[str, str]]) -> str:
        nonlocal fallback_called
        fallback_called = True
        return '{"plan": []}'

    prompt = BridgePrompt(
        id="run-zkapi-fallback",
        text="send 1 ETH to Alice",
        account=ACCOUNT,
        chain_id=31337,
        attachments=[],
        cloud_model="zkapi-gemini",
    )
    bridge = _FakeBridge([prompt], answers=answers)

    def mock_planner(tagged: Any, book: Any, llm: Any, choose: Any, **kwargs: Any) -> PlanResult:
        cloud_llm = kwargs.get("cloud_llm")
        assert cloud_llm is not None
        cloud_llm([{"role": "user", "content": "plan"}])
        return PlanResult(nodes=[], entries=tagged.entries, dag_text="", transcript=[], used="cloud")

    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=mock_planner,
        llm=lambda msgs: "",
        rpc=_FakeRpc(31337),
        address_book={"Alice": ALICE},
        policy=PolicyConfig(auto_approve_limit={"ETH": "10"}),
        model_options=settings.model_options,
        model_default=settings.model_default,
        cloud_model_default="zkapi-gemini",
        llm_clients={"gemini-flash": fake_fallback_llm},
        cloud_threshold=1,
        cloud_planner_ask=False,
    )

    session.run_once()
    return bridge, lambda: fallback_called


def test_oa_falls_back_to_cloud_api_key_only_when_user_approves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bridge, called = _run_exhausted_fallback(tmp_path, monkeypatch, ["Use my key"])
    assert called()
    assert any("personal API key" in q for _, q, _ in bridge.questions)
    assert not any(
        isinstance(d, dict) and d.get("code") == "oa_exhausted"
        for _, _, d in bridge.statuses
    )


def test_oa_failure_does_not_switch_to_keyed_cloud_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No answer given: the fake bridge picks the first choice, which must be the safe one (Deny).
    bridge, called = _run_exhausted_fallback(tmp_path, monkeypatch, None)
    assert bridge.questions and bridge.questions[0][2][0] == "Deny"
    assert not called()
    assert bridge.statuses[-1][1] == "error"
    assert bridge.statuses[-1][2]["code"] == "oa_exhausted"




def test_oa_402_on_cached_key_rotates_and_notifies_ui(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from access_layer.app import oa_tickets
    from access_layer.app import session as sess_mod

    tickets_file = tmp_path / "tickets.json"
    tickets_file.write_text(json.dumps(_sample_tickets_json()), encoding="utf-8")
    monkeypatch.setenv("OA_TICKETS_FILE", str(tickets_file))

    keys = iter(["sk-ephemeral-1", "sk-ephemeral-2"])
    monkeypatch.setattr(oa_tickets, "fetch_model_ticket_cost", lambda model: 1)
    monkeypatch.setattr(
        oa_tickets,
        "request_unlinkable_key",
        lambda path, ticket_count=1: {"key": next(keys), "expires_at_unix": 9_999_999_999.0},
    )

    calls: list[str] = []

    def fake_make_llm(base_url: str, model: str, api_key: str, **kwargs: Any) -> Any:
        def _call(messages: list[dict[str, str]]) -> str:
            calls.append(api_key)
            if api_key == "sk-ephemeral-1" and len(calls) >= 2:
                raise ModuleError("front.llm", "http_error", "LLM endpoint returned HTTP 402", {"status": 402})
            return f"ok:{api_key}"

        return _call

    monkeypatch.setattr(sess_mod, "make_llm", fake_make_llm)

    ui_refreshes = 0

    def on_changed() -> None:
        nonlocal ui_refreshes
        ui_refreshes += 1

    llm = sess_mod.OaChatLlm(
        base_url="https://openrouter.ai/api/v1",
        model="google/gemini-2.5-flash",
        tickets_env="OA_TICKETS_FILE",
        timeout_seconds=30.0,
        on_tickets_changed=on_changed,
    )

    # First call leases sk-ephemeral-1 and notifies UI.
    assert llm([{"role": "user", "content": "hi"}]) == "ok:sk-ephemeral-1"
    assert ui_refreshes == 1

    # Second call reuses sk-ephemeral-1, gets HTTP 402, rotates to sk-ephemeral-2, notifies UI, and succeeds.
    assert llm([{"role": "user", "content": "again"}]) == "ok:sk-ephemeral-2"
    assert calls == ["sk-ephemeral-1", "sk-ephemeral-1", "sk-ephemeral-2"]
    assert ui_refreshes == 2


def test_oa_402_on_fresh_key_is_refused_without_buying_another(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from access_layer.app import oa_tickets
    from access_layer.app import session as sess_mod

    tickets_file = tmp_path / "tickets.json"
    tickets_file.write_text(json.dumps(_sample_tickets_json()), encoding="utf-8")
    monkeypatch.setenv("OA_TICKETS_FILE", str(tickets_file))

    leases = 0

    def fake_lease(path: Any, ticket_count: int = 1) -> dict[str, Any]:
        nonlocal leases
        leases += 1
        return {"key": f"sk-ephemeral-{leases}", "expires_at_unix": 9_999_999_999.0}

    monkeypatch.setattr(oa_tickets, "fetch_model_ticket_cost", lambda model: 1)
    monkeypatch.setattr(oa_tickets, "request_unlinkable_key", fake_lease)
    monkeypatch.setattr(
        sess_mod,
        "make_llm",
        lambda base_url, model, api_key, **kwargs: (
            lambda msgs: (_ for _ in ()).throw(
                ModuleError("front.llm", "http_error", "LLM endpoint returned HTTP 402", {"status": 402})
            )
        ),
    )

    llm = sess_mod.OaChatLlm(
        base_url="https://openrouter.ai/api/v1",
        model="google/gemini-2.5-flash",
        tickets_env="OA_TICKETS_FILE",
        timeout_seconds=30.0,
    )

    with pytest.raises(ModuleError) as exc:
        llm([{"role": "user", "content": "hi"}])
    # Tickets are still left, so this is not "exhausted": OpenRouter refused a key bought just now (FL-151).
    assert exc.value.code == "oa_key_rejected"
    assert exc.value.details["active_tickets"] == 2
    assert "No more tickets were spent" in exc.value.message
    assert leases == 1
    assert llm._active_key is None


# =============================================================================
# FL-151: a ticket-bought key must not be thrown away after its first call
# =============================================================================


def _zk_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    behaviour: Any,
    *,
    tickets: dict[str, Any] | None = None,
    **client_kwargs: Any,
) -> tuple[Any, dict[str, Any]]:
    """A OaChatLlm whose key purchases and model calls are faked; returns (client, record)."""
    from access_layer.app import oa_tickets
    from access_layer.app import session as sess_mod

    tickets_file = tmp_path / "tickets.json"
    tickets_file.write_text(json.dumps(tickets or _sample_tickets_json()), encoding="utf-8")
    monkeypatch.setenv("OA_TICKETS_FILE", str(tickets_file))
    record: dict[str, Any] = {"leases": 0, "calls": [], "clients": []}

    def fake_lease(path: Any, ticket_count: int = 1) -> dict[str, Any]:
        record["leases"] += 1
        return {"key": f"sk-ephemeral-{record['leases']}", "expires_at_unix": 9_999_999_999.0}

    def fake_make_llm(base_url: str, model: str, api_key: str, **kwargs: Any) -> Any:
        record["clients"].append({"key": api_key, **kwargs})
        limit = (kwargs.get("sampling") or {}).get("max_tokens")

        def _call(messages: list[dict[str, str]]) -> str:
            record["calls"].append((api_key, limit))
            return behaviour(api_key, limit, len(record["calls"]))

        return _call

    monkeypatch.setattr(oa_tickets, "fetch_model_ticket_cost", lambda model: 1)
    monkeypatch.setattr(oa_tickets, "request_unlinkable_key", fake_lease)
    monkeypatch.setattr(sess_mod, "make_llm", fake_make_llm)
    llm = sess_mod.OaChatLlm(
        base_url="https://openrouter.ai/api/v1",
        model="google/gemini-2.5-flash",
        tickets_env="OA_TICKETS_FILE",
        timeout_seconds=30.0,
        **client_kwargs,
    )
    return llm, record


def _http(status: int, provider_message: str | None = None) -> ModuleError:
    details: dict[str, Any] = {"status": status}
    if provider_message:
        details["provider_message"] = provider_message
    return ModuleError("front.llm", "http_error", f"LLM endpoint returned HTTP {status}", details)


def test_oa_sends_a_reply_limit_by_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from access_layer.app import session as sess_mod

    llm, record = _zk_client(tmp_path, monkeypatch, lambda key, limit, n: "ok")
    assert llm([{"role": "user", "content": "hi"}]) == "ok"
    assert record["clients"][0]["sampling"]["max_tokens"] == sess_mod.OA_DEFAULT_MAX_TOKENS


def test_oa_uses_the_model_settings_sampling_and_effort(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    llm, record = _zk_client(
        tmp_path,
        monkeypatch,
        lambda key, limit, n: "ok",
        sampling={"max_tokens": 2000, "top_p": 0.9},
        reasoning_effort="low",
    )
    llm([{"role": "user", "content": "hi"}])
    built = record["clients"][0]
    assert built["sampling"] == {"max_tokens": 2000, "top_p": 0.9}
    assert built["reasoning_effort"] == "low"


def test_oa_402_can_only_afford_retries_smaller_on_the_same_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    msg = "This request requires more credits, or fewer max_tokens. You requested up to 32768 tokens, but can only afford 3000."

    def behaviour(key: str, limit: int, n: int) -> str:
        if limit > 3000:
            raise _http(402, msg)
        return f"ok:{key}:{limit}"

    llm, record = _zk_client(tmp_path, monkeypatch, behaviour)
    assert llm([{"role": "user", "content": "hi"}]) == "ok:sk-ephemeral-1:2700"
    assert record["leases"] == 1
    # The smaller limit sticks to this key, so the next prompt does not hit the 402 first.
    assert llm([{"role": "user", "content": "again"}]) == "ok:sk-ephemeral-1:2700"
    assert record["leases"] == 1
    assert [c[1] for c in record["calls"]] == [32768, 2700, 2700]


def test_oa_402_too_little_credit_keeps_the_provider_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    msg = "You requested up to 32768 tokens, but can only afford 40."

    def behaviour(key: str, limit: int, n: int) -> str:
        raise _http(402, msg)

    llm, record = _zk_client(tmp_path, monkeypatch, behaviour)
    with pytest.raises(ModuleError) as exc:
        llm([{"role": "user", "content": "hi"}])
    assert exc.value.code == "oa_key_rejected"
    assert "can only afford 40" in exc.value.message
    assert exc.value.details["provider_message"] == msg
    assert record["leases"] == 1


def test_oa_402_with_no_tickets_left_is_exhausted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    empty = _sample_tickets_json()
    empty["data"]["tickets"]["active"] = []

    def behaviour(key: str, limit: int, n: int) -> str:
        raise _http(402)

    llm, record = _zk_client(tmp_path, monkeypatch, behaviour, tickets=empty)
    with pytest.raises(ModuleError) as exc:
        llm([{"role": "user", "content": "hi"}])
    assert exc.value.code == "oa_exhausted"
    assert record["leases"] == 1


def test_oa_403_keeps_the_key_for_the_next_prompt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def behaviour(key: str, limit: int, n: int) -> str:
        if n == 1:
            raise _http(403, "Access denied")
        return f"ok:{key}"

    llm, record = _zk_client(tmp_path, monkeypatch, behaviour)
    with pytest.raises(ModuleError) as exc:
        llm([{"role": "user", "content": "hi"}])
    assert exc.value.code == "oa_key_rejected"
    assert llm._active_key == "sk-ephemeral-1"
    # The next prompt reuses the key it already paid for instead of buying another.
    assert llm([{"role": "user", "content": "again"}]) == "ok:sk-ephemeral-1"
    assert record["leases"] == 1


def test_oa_key_rejected_asks_before_the_keyed_fallback_and_says_why(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from access_layer.app.display_names import ERROR_MESSAGES

    reason = "You requested up to 32768 tokens, but can only afford 40."
    bridge, called = _run_exhausted_fallback(tmp_path, monkeypatch, None, key_refused=reason)
    assert bridge.questions, "the user must be asked before the keyed provider is used"
    question = bridge.questions[0][1]
    assert "oa_key_rejected" in question
    assert f"OpenRouter said: {reason}" in question
    assert not called()
    assert bridge.statuses[-1][2]["code"] == "oa_key_rejected"
    assert "oa_key_rejected" in ERROR_MESSAGES


def test_provider_error_message_is_short_and_has_no_key() -> None:
    from access_layer.front.llm import provider_error_message

    key = "sk-or-v1-abcdef0123456789"
    body = json.dumps(
        {"error": {"message": f"Key {key} can only afford 10. " + "x" * 600, "code": 402, "metadata": {"other": "sk-or-v1-zzzzzzzzzzzz"}}}
    ).encode("utf-8")
    text = provider_error_message(body, key)
    assert text is not None
    assert key not in text and "sk-or-v1" not in text
    assert "can only afford 10" in text
    assert len(text) <= 300
    assert provider_error_message(b"not json", key) is None
    assert provider_error_message(b"", key) is None
