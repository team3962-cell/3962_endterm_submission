"""OA chat was called "zkAPI" before 4 Dec 2026. Settings, .env files, keystore keys and ticket files
saved under the old names must keep working. OA chat is the only anonymous model type."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from access_layer.app import secrets_store
from access_layer.app.session import AppSession, _default_tickets_path, load_env_file, load_settings
from access_layer.core import ModuleError

from test_oa_chat import _base_settings_data, _sample_tickets_json, _write_settings

REPO = Path(__file__).resolve().parents[2]


def _old_option() -> dict:
    return {
        "id": "zkapi-gemini",
        "label": "Gemini via zkAPI",
        "kind": "zkapi",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "google/gemini-2.0-flash",
        "tickets_env": "ZKAPI_TICKETS_FILE",
    }


def test_saved_zkapi_option_loads_as_oa_chat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tickets = tmp_path / "t.json"
    tickets.write_text(json.dumps(_sample_tickets_json()), encoding="utf-8")
    monkeypatch.setenv("OA_TICKETS_FILE", str(tickets))
    data = _base_settings_data()
    data["model_options"] = [
        {"id": "local", "label": "Local", "kind": "local", "base_url": "http://127.0.0.1:8080/v1", "model": "m"},
        _old_option(),
    ]
    opt = next(o for o in load_settings(_write_settings(tmp_path, data)).model_options if o.id == "zkapi-gemini")
    assert opt.kind == "oa" and opt.tickets_env == "OA_TICKETS_FILE"


def test_old_env_name_still_finds_the_tickets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OA_TICKETS_FILE", raising=False)
    monkeypatch.delenv("ZKAPI_TICKETS_FILE", raising=False)
    monkeypatch.setattr(secrets_store, "get", lambda name: None)
    env = tmp_path / ".env"
    env.write_text('ZKAPI_TICKETS_FILE="/x/tickets.json"\n', encoding="utf-8")
    load_env_file(env)
    import os

    assert os.environ.get("OA_TICKETS_FILE") == "/x/tickets.json"
    fake = type("S", (), {"_env_path": str(env), "_read_env_file": staticmethod(AppSession._read_env_file)})()
    assert AppSession._read_env_secret(fake, "OA_TICKETS_FILE") == "/x/tickets.json"


def test_old_tickets_file_is_used_when_no_new_one(tmp_path: Path) -> None:
    assert _default_tickets_path(tmp_path).name == ".oa_tickets.json"
    (tmp_path / ".zkapi_tickets.json").write_text("{}", encoding="utf-8")
    assert _default_tickets_path(tmp_path).name == ".zkapi_tickets.json"
    (tmp_path / ".oa_tickets.json").write_text("{}", encoding="utf-8")
    assert _default_tickets_path(tmp_path).name == ".oa_tickets.json"


def test_old_keystore_key_still_opens_ticket_files(monkeypatch: pytest.MonkeyPatch) -> None:
    key_hex = "ab" * 32
    store = {"ZKAPI_TICKETS_FILE_KEY": key_hex}
    monkeypatch.setattr(secrets_store, "get", lambda name: store.get(name))
    assert secrets_store.TICKETS_FILE_KEY_NAME == "OA_TICKETS_FILE_KEY"
    assert secrets_store.get_file_key() == bytes.fromhex(key_hex)
    store["OA_TICKETS_FILE_KEY"] = "cd" * 32
    assert secrets_store.get_file_key() == bytes.fromhex("cd" * 32)  # the new name wins


def test_page_offers_oa_chat_only() -> None:
    web = REPO / "source" / "web" / "src"
    panel = (web / "components" / "SetupPanel.tsx").read_text(encoding="utf-8")
    assert '"OA chat"' in panel and "zkapi" not in panel.lower()
    help_ts = (web / "helpContent.ts").read_text(encoding="utf-8")
    assert 'q: "What is OA chat?"' in help_ts and "zkapi" not in help_ts.lower()


def test_saved_zkapi_client_entry_is_ignored(tmp_path: Path) -> None:
    """An entry saved for the removed zkAPI client must not stop the app from starting."""
    data = _base_settings_data()
    data["model_options"] = [
        {"id": "local", "label": "Local", "kind": "local", "base_url": "http://127.0.0.1:8080/v1", "model": "m"},
        {"id": "zkapi-client-m", "label": "m via zkAPI", "kind": "zkapi", "base_url": "http://127.0.0.1:8787/v1",
         "model": "m", "api_key_env": "ACCESS_LAYER_ZKAPI_API_KEY"},
    ]
    data["model_default"] = "zkapi-client-m"
    data["cloud_model_default"] = "zkapi-client-m"
    settings = load_settings(_write_settings(tmp_path, data))
    assert [o.id for o in settings.model_options] == ["local"]
    assert settings.model_default == "local" and settings.cloud_model_default is None
