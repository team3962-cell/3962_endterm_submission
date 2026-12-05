"""FIX55: OS keystore for secrets, encrypted ticket files, migration, and fallback."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

import keyring
import keyring.backend
import keyring.backends.fail
import keyring.errors
import pytest

from access_layer.app import oa_tickets, secrets_store
from access_layer.app.session import (
    AppSession,
    _extract_ticket_secrets_from_file,
    _hash_pin,
    load_env_file,
    load_settings,
    migrate_secrets_on_start,
)


class _BrokenWriteKeyring(keyring.backend.KeyringBackend):
    """Keyring backend where set_password silently fails (read-back returns None)."""

    priority = 10

    def get_password(self, service: str, username: str):
        return None

    def set_password(self, service: str, username: str, password: str) -> None:
        return None

    def delete_password(self, service: str, username: str) -> None:
        return None


class _DummyBridge:
    def __init__(self) -> None:
        self.pin_configured: bool | None = None

    def set_pin_configured(self, configured: bool) -> None:
        self.pin_configured = configured

    def set_runtime_setup(self, **kwargs: Any) -> None:
        pass

    def set_provider_options(self, **kwargs: Any) -> None:
        pass

    def set_cloud_reader_available(self, available: bool) -> None:
        pass

    def set_ask_before_every_signing(self, ask: bool) -> None:
        pass


class _DummyRpc:
    def call(self, method: str, params: list[Any]) -> Any:
        return "0x1"


def _write_minimal_settings(tmp_path: Path, *, extra_rpc_env: str | None = None) -> Path:
    ab = tmp_path / "address_book.json"
    ab.write_text(json.dumps({"Alice": "0x1111111111111111111111111111111111111111"}), encoding="utf-8")
    pol = tmp_path / "policy.json"
    pol.write_text(json.dumps({"caps": {"ETH": {"per_request": "1", "per_recipient": "2"}}}), encoding="utf-8")
    rpc_options: list[dict[str, Any]] = [
        {"id": "anvil", "label": "Local Anvil", "url": "http://127.0.0.1:8545", "kind": "local", "chain_id": 31337}
    ]
    if extra_rpc_env:
        rpc_options.append(
            {
                "id": "custom-rpc",
                "label": "Custom RPC",
                "url": "https://rpc.example.invalid/v1",
                "kind": "remote",
                "chain_id": 11155111,
                "api_key_env": extra_rpc_env,
            }
        )
    settings = {
        "rpc_options": rpc_options,
        "rpc_default": "anvil",
        "address_book": str(ab),
        "policy": str(pol),
        "model_options": [
            {
                "id": "local",
                "label": "Local",
                "kind": "local",
                "base_url": "http://127.0.0.1:8080/v1",
                "model": "qwen",
            },
            {
                "id": "cloud-gemini",
                "label": "Gemini",
                "kind": "cloud",
                "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
                "model": "gemini-2.5-flash",
                "api_key_env": "ACCESS_LAYER_LLM_API_KEY",
            },
        ],
        "model_default": "local",
        "cloud_model_default": "cloud-gemini",
        "search_options": [
            {"id": "duckduckgo", "label": "DuckDuckGo", "kind": "duckduckgo"},
            {"id": "tavily", "label": "Tavily", "kind": "tavily", "api_key_env": "TAVILY_API_KEY"},
        ],
        "search_default": "duckduckgo",
    }
    sp = tmp_path / "app_settings.json"
    sp.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    return sp


def _make_session(settings_path: Path, env_path: Path) -> AppSession:
    settings = load_settings(settings_path)
    return AppSession(
        bridge=_DummyBridge(),
        tagger=lambda x: x,
        planner=lambda *a, **kw: None,
        llm=object(),
        rpc=_DummyRpc(),
        address_book=settings.address_book,
        policy=settings.policy,
        rpc_options=settings.rpc_options,
        rpc_default=settings.rpc_default,
        model_options=settings.model_options,
        model_default=settings.model_default,
        cloud_model_default=settings.cloud_model_default,
        search_options=settings.search_options,
        search_default=settings.search_default,
        settings_path=str(settings_path),
        env_path=str(env_path),
    )


# ---------------------------------------------------------------------------
# 1. API keys: save / read / clear via Settings path + precedence order
# ---------------------------------------------------------------------------


def test_api_key_save_read_clear_via_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ACCESS_LAYER_LLM_API_KEY", raising=False)
    sp = _write_minimal_settings(tmp_path)
    env_path = tmp_path / ".env"
    session = _make_session(sp, env_path)

    # Save via Settings path -> stored in keystore, NOT in .env or settings JSON.
    msg = session.apply_page_setup({"model_id": "cloud-gemini", "api_key": "fake-gemini-key-123"})
    assert "saved" in msg.lower()
    assert secrets_store.get("ACCESS_LAYER_LLM_API_KEY") == "fake-gemini-key-123"
    assert not env_path.exists()
    assert "fake-gemini-key-123" not in sp.read_text(encoding="utf-8")

    # Fresh load without os.environ reads from keystore.
    monkeypatch.delenv("ACCESS_LAYER_LLM_API_KEY", raising=False)
    reloaded = load_settings(sp)
    cloud_opt = next(o for o in reloaded.model_options if o.id == "cloud-gemini")
    assert cloud_opt.api_key == "fake-gemini-key-123"

    # Put a stale copy in .env too, then clear via Settings -> removes from keystore, .env, and os.environ.
    env_path.write_text('ACCESS_LAYER_LLM_API_KEY="stale-env-copy"\nOTHER="keep"\n', encoding="utf-8")
    session.apply_page_setup({"model_id": "cloud-gemini", "clear_api_key": True})
    assert secrets_store.get("ACCESS_LAYER_LLM_API_KEY") is None
    assert "ACCESS_LAYER_LLM_API_KEY" not in os.environ
    assert "ACCESS_LAYER_LLM_API_KEY" not in env_path.read_text(encoding="utf-8")
    assert 'OTHER="keep"' in env_path.read_text(encoding="utf-8")


def test_api_key_reading_order_shell_wins_over_keystore_and_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sp = _write_minimal_settings(tmp_path)
    env_path = tmp_path / ".env"
    env_path.write_text('ACCESS_LAYER_LLM_API_KEY="from-dotenv"\n', encoding="utf-8")
    secrets_store.set("ACCESS_LAYER_LLM_API_KEY", "from-keystore")

    # 1. Shell env var wins over keystore and .env.
    monkeypatch.setenv("ACCESS_LAYER_LLM_API_KEY", "from-shell")
    load_env_file(env_path)
    opt = next(o for o in load_settings(sp).model_options if o.id == "cloud-gemini")
    assert opt.api_key == "from-shell"

    # 2. Keystore wins over .env when shell is unset.
    monkeypatch.delenv("ACCESS_LAYER_LLM_API_KEY", raising=False)
    loaded = load_env_file(env_path)
    assert "ACCESS_LAYER_LLM_API_KEY" not in loaded
    opt2 = next(o for o in load_settings(sp).model_options if o.id == "cloud-gemini")
    assert opt2.api_key == "from-keystore"

    # 3. .env works when neither shell nor keystore has the key.
    secrets_store.delete("ACCESS_LAYER_LLM_API_KEY")
    monkeypatch.delenv("ACCESS_LAYER_LLM_API_KEY", raising=False)
    loaded2 = load_env_file(env_path)
    assert "ACCESS_LAYER_LLM_API_KEY" in loaded2
    opt3 = next(o for o in load_settings(sp).model_options if o.id == "cloud-gemini")
    assert opt3.api_key == "from-dotenv"


# ---------------------------------------------------------------------------
# 2. PIN hash stored and verified through the keystore
# ---------------------------------------------------------------------------


def test_pin_set_and_verify_through_keystore(tmp_path: Path) -> None:
    sp = _write_minimal_settings(tmp_path)
    env_path = tmp_path / ".env"
    s1 = _make_session(sp, env_path)

    ok, msg, configured = s1.apply_pin_auth({"mode": "setup", "pin": "135790"})
    assert (ok, configured) == (True, True)
    assert not (tmp_path / ".pin.key").exists()
    stored = secrets_store.get("KIBO_PIN_HASH")
    assert stored is not None and stored.startswith("pbkdf2_sha256:")
    assert "135790" not in stored

    # Restart: new AppSession reads the PIN hash from the keystore.
    s2 = _make_session(sp, env_path)
    assert s2.apply_pin_auth({"mode": "existing", "pin": "000000"})[0] is False
    assert s2.apply_pin_auth({"mode": "existing", "pin": "135790"}) == (True, "Pincode verified.", True)


# ---------------------------------------------------------------------------
# 3. OA chat ticket file round trip encrypted with keystore-held key
# ---------------------------------------------------------------------------


def test_ticket_file_roundtrip_encrypted_on_disk(tmp_path: Path) -> None:
    ticket_path = tmp_path / ".oa_tickets.json"
    payload = {
        "data": {
            "tickets": {
                "active": [{"finalized_ticket": "SECRET_BEARER_TOKEN_XYZ", "status": "active"}],
                "archived": [],
            }
        }
    }
    encrypted = secrets_store.write_encrypted_json(ticket_path, payload)
    assert encrypted is True
    assert secrets_store.get(secrets_store.TICKETS_FILE_KEY_NAME) is not None

    raw_bytes = ticket_path.read_bytes()
    assert secrets_store.is_encrypted_bytes(raw_bytes)
    assert b"SECRET_BEARER_TOKEN_XYZ" not in raw_bytes
    with pytest.raises((UnicodeDecodeError, json.JSONDecodeError)):
        json.loads(raw_bytes.decode("utf-8"))

    # All ticket readers work transparently on the encrypted file.
    assert oa_tickets.count_active_tickets(ticket_path) == 1
    assert oa_tickets.ticket_summary(ticket_path)["active"] == 1
    assert "SECRET_BEARER_TOKEN_XYZ" in _extract_ticket_secrets_from_file(ticket_path)

    # Spending a ticket re-writes the file encrypted.
    def _fake_station(method, url, body, timeout):
        return (200, {"key": "sk-or-test", "expires_at_unix": 1795028400})

    res = oa_tickets.request_unlinkable_key(ticket_path, http=_fake_station)
    assert res["key"] == "sk-or-test"
    assert secrets_store.is_encrypted_bytes(ticket_path.read_bytes())
    assert oa_tickets.count_active_tickets(ticket_path) == 0

    # Tampered ciphertext is rejected cleanly as tickets_unreadable.
    corrupted = bytearray(ticket_path.read_bytes())
    corrupted[-1] ^= 0xFF
    ticket_path.write_bytes(bytes(corrupted))
    with pytest.raises(oa_tickets.TicketRedeemError) as exc:
        oa_tickets.count_active_tickets(ticket_path)
    assert exc.value.code == "tickets_unreadable"


# ---------------------------------------------------------------------------
# 4. Startup migration (.env, .pin.key, plain ticket file) + failure safety
# ---------------------------------------------------------------------------


def test_migration_moves_env_pin_and_tickets_after_readback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ACCESS_LAYER_LLM_API_KEY", raising=False)
    monkeypatch.delenv("CUSTOM_RPC_KEY", raising=False)
    sp = _write_minimal_settings(tmp_path, extra_rpc_env="CUSTOM_RPC_KEY")

    tickets_path = tmp_path / ".oa_tickets.json"
    tickets_payload = {
        "data": {"tickets": {"active": [{"finalized_ticket": "TOK_MIGRATE_1", "status": "active"}], "archived": []}}
    }
    tickets_path.write_text(json.dumps(tickets_payload), encoding="utf-8")

    pin_hash = _hash_pin("654321")
    pin_file = tmp_path / ".pin.key"
    pin_file.write_text(pin_hash + "\n", encoding="utf-8")

    env_path = tmp_path / ".env"
    env_path.write_text(
        "\n".join(
            [
                "# Existing comment",
                'ACCESS_LAYER_LLM_API_KEY="mig-gemini-secret"',
                'CUSTOM_RPC_KEY="mig-custom-rpc"',
                f'OA_TICKETS_FILE="{tickets_path}"',
                'UNRELATED_VAR="stay-in-env"',
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    res = migrate_secrets_on_start(sp, env_path)
    assert set(res["env"]) == {"ACCESS_LAYER_LLM_API_KEY", "CUSTOM_RPC_KEY"}
    assert res["pin"] is True
    assert str(tickets_path) in res["tickets"]

    # Secrets are in keystore.
    assert secrets_store.get("ACCESS_LAYER_LLM_API_KEY") == "mig-gemini-secret"
    assert secrets_store.get("CUSTOM_RPC_KEY") == "mig-custom-rpc"
    assert secrets_store.get("KIBO_PIN_HASH") == pin_hash

    # .env lines replaced with comments; non-secrets preserved.
    new_env = env_path.read_text(encoding="utf-8")
    assert "# ACCESS_LAYER_LLM_API_KEY moved to the system keystore" in new_env
    assert "# CUSTOM_RPC_KEY moved to the system keystore" in new_env
    assert "mig-gemini-secret" not in new_env
    assert "mig-custom-rpc" not in new_env
    assert f'OA_TICKETS_FILE="{tickets_path}"' in new_env
    assert 'UNRELATED_VAR="stay-in-env"' in new_env

    # .pin.key deleted.
    assert not pin_file.exists()

    # Ticket file is now encrypted on disk and still readable.
    assert secrets_store.is_encrypted_bytes(tickets_path.read_bytes())
    assert b"TOK_MIGRATE_1" not in tickets_path.read_bytes()
    assert oa_tickets.count_active_tickets(tickets_path) == 1


def test_migration_leaves_old_copies_intact_on_readback_failure(tmp_path: Path) -> None:
    keyring.set_keyring(_BrokenWriteKeyring())
    secrets_store.reset_state()

    sp = _write_minimal_settings(tmp_path)
    env_path = tmp_path / ".env"
    env_path.write_text('ACCESS_LAYER_LLM_API_KEY="must-not-be-lost"\n', encoding="utf-8")
    pin_file = tmp_path / ".pin.key"
    pin_file.write_text(_hash_pin("112233") + "\n", encoding="utf-8")
    tickets_path = tmp_path / ".oa_tickets.json"
    plain_json = json.dumps({"data": {"tickets": {"active": [{"finalized_ticket": "T1"}], "archived": []}}})
    tickets_path.write_text(plain_json, encoding="utf-8")

    res = migrate_secrets_on_start(sp, env_path)
    assert res == {"env": [], "pin": False, "tickets": []}
    assert 'ACCESS_LAYER_LLM_API_KEY="must-not-be-lost"' in env_path.read_text(encoding="utf-8")
    assert pin_file.exists()
    assert tickets_path.read_text(encoding="utf-8") == plain_json


# ---------------------------------------------------------------------------
# 5. Fallback with no keystore (keyring.backends.fail.Keyring)
# ---------------------------------------------------------------------------


def test_fallback_without_keystore_behaves_like_before_and_warns_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    keyring.set_keyring(keyring.backends.fail.Keyring())
    secrets_store.reset_state()
    monkeypatch.delenv("ACCESS_LAYER_LLM_API_KEY", raising=False)

    sp = _write_minimal_settings(tmp_path)
    env_path = tmp_path / ".env"

    with caplog.at_level(logging.WARNING, logger="access_layer.app.secrets_store"):
        assert secrets_store.available() is False
        assert secrets_store.available() is False  # second call does not spam

        # Migration is a no-op when no keystore exists.
        assert migrate_secrets_on_start(sp, env_path) == {"env": [], "pin": False, "tickets": []}

        # API key saves to .env as before.
        session = _make_session(sp, env_path)
        session.apply_page_setup({"model_id": "cloud-gemini", "api_key": "fallback-key-999"})
        assert 'ACCESS_LAYER_LLM_API_KEY="fallback-key-999"' in env_path.read_text(encoding="utf-8")

        # PIN saves to .pin.key as before.
        ok, _, configured = session.apply_pin_auth({"mode": "setup", "pin": "987654"})
        assert (ok, configured) == (True, True)
        assert (tmp_path / ".pin.key").is_file()

        # Ticket file falls back to plain JSON as before.
        tickets_path = tmp_path / ".oa_tickets.json"
        encrypted = secrets_store.write_encrypted_json(
            tickets_path, {"data": {"tickets": {"active": [{"finalized_ticket": "PLAIN_T1"}], "archived": []}}}
        )
        assert encrypted is False
        assert not secrets_store.is_encrypted_bytes(tickets_path.read_bytes())
        assert json.loads(tickets_path.read_text(encoding="utf-8"))["data"]["tickets"]["active"][0]["finalized_ticket"] == "PLAIN_T1"

    notices = [r.message for r in caplog.records if secrets_store.FALLBACK_NOTICE in r.message]
    assert len(notices) == 1
