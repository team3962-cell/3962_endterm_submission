"""Fresh start: stored keys and the PIN are forgotten, tickets are kept unless asked, nothing else is touched."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import keyring
import pytest

from access_layer.app import fresh_start, secrets_store
from access_layer.app.settings_lock import SettingsLockGate
from access_layer.app.settings_vault import GEN_KEY_PREFIX, MADE_KEY_PREFIX, _folder_tag

REPO = Path(__file__).resolve().parents[2]
SERVICE = secrets_store.SERVICE_NAME


def _store() -> dict:
    return keyring.get_keyring()._store  # conftest's InMemoryKeyring


def _names() -> set[str]:
    return {name for (_svc, name) in _store()}


def _folder(tmp_path: Path) -> Path:
    """A copy of the example settings in <tmp>/source/examples, like the real layout."""
    examples = tmp_path / "source" / "examples"
    shutil.copytree(REPO / "source" / "examples", examples, ignore=shutil.ignore_patterns("*.vault*", "searxng"))
    data = json.loads((examples / "app_settings.json").read_text(encoding="utf-8"))
    data["search_options"] = data.get("search_options") or []
    data["rpc_options"][0]["api_key_env"] = "MY_CUSTOM_RPC_KEY"  # a name only the settings file knows
    (examples / "app_settings.json").write_text(json.dumps(data), encoding="utf-8")
    return examples / "app_settings.json"


def _seed(settings: Path) -> dict[str, Path]:
    source = settings.parent.parent
    vault = settings.with_suffix(".vault")
    vault.write_bytes(b"vault")
    Path(str(vault) + ".new").write_bytes(b"half")
    (source / "pin_attempts.json").write_bytes(b"record")
    (source / ".pin.key").write_text("hash", encoding="utf-8")
    tickets = source / "tickets.json"
    tickets.write_bytes(b"tickets")
    (source / ".env").write_text(
        f'# comment\nACCESS_LAYER_LLM_API_KEY=abc\nOA_TICKETS_FILE="{tickets}"\nOTHER_SETTING=1\n', encoding="utf-8"
    )
    for name in (
        "KIBO_PIN_HASH", "SAYIT_PIN_HASH", "KIBO_PIN_ATTEMPTS_KEY", "KIBO_PIN_ATTEMPTS_FAILURES",
        "SAYIT_PIN_ATTEMPTS_KEY", "KIBO_SETTINGS_VAULT_KEY", "ACCESS_LAYER_LLM_API_KEY",
        "ACCESS_LAYER_OPENAI_API_KEY", "TAVILY_API_KEY", "MY_CUSTOM_RPC_KEY", "OA_TICKETS_FILE_KEY",
        "SOMETHING_ELSE",
    ):
        keyring.set_password(SERVICE, name, "v")
    keyring.set_password(SERVICE, MADE_KEY_PREFIX + _folder_tag(vault), "abcd1234")
    keyring.set_password(SERVICE, GEN_KEY_PREFIX + "abcd1234", "3")
    return {"vault": vault, "tickets": tickets, "source": source}


def test_forgets_keys_and_pin_keeps_tickets_and_other_entries(tmp_path: Path) -> None:
    settings = _folder(tmp_path)
    paths = _seed(settings)
    plan = fresh_start.build_plan(settings)
    assert fresh_start.apply_plan(plan) == []
    assert _names() == {"OA_TICKETS_FILE_KEY", "SOMETHING_ELSE"}
    assert not paths["vault"].exists() and list(settings.parent.glob("app_settings.vault.before-fresh-start-*"))
    assert not Path(str(paths["vault"]) + ".new").exists()
    assert not (paths["source"] / "pin_attempts.json").exists() and not (paths["source"] / ".pin.key").exists()
    env = (paths["source"] / ".env").read_text(encoding="utf-8")
    assert "ACCESS_LAYER_LLM_API_KEY" not in env and "OA_TICKETS_FILE=" in env and "OTHER_SETTING=1" in env
    assert paths["tickets"].exists()


def test_forget_tickets_drops_their_key_file_and_env_line(tmp_path: Path) -> None:
    settings = _folder(tmp_path)
    paths = _seed(settings)
    assert fresh_start.apply_plan(fresh_start.build_plan(settings, forget_tickets=True)) == []
    assert _names() == {"SOMETHING_ELSE"}
    assert not paths["tickets"].exists() and list(paths["source"].glob("tickets.json.before-fresh-start-*"))
    assert "OA_TICKETS_FILE" not in (paths["source"] / ".env").read_text(encoding="utf-8")


def test_plan_lists_names_only_never_values(tmp_path: Path) -> None:
    settings = _folder(tmp_path)
    _seed(settings)
    keyring.set_password(SERVICE, "ACCESS_LAYER_XAI_API_KEY", "xai-secret-value-123")
    text = fresh_start._describe(fresh_start.build_plan(settings))
    assert "ACCESS_LAYER_XAI_API_KEY" in text and "xai-secret-value-123" not in text


def test_refuses_while_the_backend_runs_and_dry_run_changes_nothing(tmp_path: Path, monkeypatch, capsys) -> None:
    settings = _folder(tmp_path)
    _seed(settings)
    before = set(_names())
    monkeypatch.setattr(fresh_start, "backend_running", lambda port=8765: True)
    assert fresh_start.main(["--settings", str(settings), "--yes"]) == 2
    assert "Stop it first" in capsys.readouterr().out
    monkeypatch.setattr(fresh_start, "backend_running", lambda port=8765: False)
    assert fresh_start.main(["--settings", str(settings), "--dry-run"]) == 0
    assert _names() == before


def test_after_fresh_start_the_next_start_is_a_first_start(tmp_path: Path) -> None:
    settings = _folder(tmp_path)
    pin_key = settings.parent.parent / ".pin.key"
    gate = SettingsLockGate(settings, pin_key)
    assert gate.apply_pin_auth({"mode": "setup", "pin": "135790"})[0] is True
    gate.close()
    assert SettingsLockGate(settings, pin_key).pin_configured is True

    assert fresh_start.apply_plan(fresh_start.build_plan(settings)) == []

    fresh = SettingsLockGate(settings, pin_key)  # no --reset-settings-vault needed
    assert fresh.pin_configured is False
    ok, message, _ = fresh.apply_pin_auth({"mode": "setup", "pin": "246802"})
    assert ok is True, message
    fresh.close()


def test_launcher_has_the_command() -> None:
    launcher = (REPO / "source" / "launch.py").read_text(encoding="utf-8")
    assert 'sub.add_parser("fresh-start"' in launcher and '"-m", "access_layer.app.fresh_start"' in launcher
