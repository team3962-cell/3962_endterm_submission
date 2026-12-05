"""Red-team round 2, agent C: vault paths and rollback, PIN change atomicity, settings save, unlock window."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import keyring
import pytest

from access_layer.app import secrets_store
from access_layer.app.session import load_pin_hash, save_pin_hash
from access_layer.app.settings_lock import SettingsLockGate
from access_layer.app.settings_vault import SettingsVault, collect_settings_files, vault_path_for
from access_layer.core import ModuleError, file_overlay
from access_layer.core.tokens import set_custom_tokens, set_listed_builtins

REPO = (Path(__file__).resolve().parents[2] / "source")
PIN = "135790"
NEW_PIN = "246801"


@pytest.fixture(autouse=True)
def _clean():
    set_custom_tokens([])
    set_listed_builtins({})
    yield
    file_overlay.set_provider(None)
    set_custom_tokens([])
    set_listed_builtins({})


@pytest.fixture
def cfg(tmp_path: Path) -> Path:
    d = tmp_path / "cfg"
    d.mkdir()
    shutil.copy(REPO / "examples" / "app_settings.json", d / "app_settings.json")
    shutil.copytree(REPO / "examples" / "send_eth", d / "send_eth")
    (d / ".env").write_text("", encoding="utf-8")
    return d / "app_settings.json"


def _gate(sp: Path, **kw) -> SettingsLockGate:
    return SettingsLockGate(sp, sp.parent / ".pin.key", **kw)


def _first_login(sp: Path) -> SettingsLockGate:
    g = _gate(sp)
    assert g.apply_pin_auth({"mode": "setup", "pin": PIN})[0] is True
    g.close()
    file_overlay.set_provider(None)
    return g


# ---- 4: relative paths, fail closed

def test_moved_folder_still_opens_with_the_same_settings(cfg: Path, tmp_path: Path):
    files = collect_settings_files(cfg)
    vault = SettingsVault.create(vault_path_for(cfg), PIN, files)
    pol = next(p for p in files if p.name == "policy.json")
    vault.write(pol, json.dumps({"caps": {"ETH": {"per_request": "0.001", "per_recipient": "0.001"}}}))
    moved = tmp_path / "moved"
    shutil.move(str(cfg.parent), str(moved))
    new_sp = moved / "app_settings.json"
    reopened = SettingsVault.open(vault_path_for(new_sp), PIN)
    new_pol = moved / "send_eth" / "policy.json"
    assert reopened.holds(new_pol)
    assert json.loads(reopened.read(new_pol))["caps"]["ETH"]["per_request"] == "0.001"


def test_old_absolute_vault_is_remapped_and_rewritten(cfg: Path, tmp_path: Path):
    import hashlib, secrets as sec
    from Crypto.Cipher import AES
    import access_layer.app.settings_vault as sv

    files = collect_settings_files(cfg)
    salt = sec.token_bytes(16)
    dk = secrets_store.get_or_create_file_key(sv.DEVICE_KEY_NAME)
    key = sv._derive_key(PIN, salt, dk)
    header = json.dumps({"v": 1, "salt": salt.hex(), "device_key": True}, separators=(",", ":")).encode()
    payload = json.dumps({"files": {str(p): t for p, t in files.items()}}).encode()
    nonce = sec.token_bytes(12)
    c = AES.new(key, AES.MODE_GCM, nonce=nonce)
    c.update(sv._MAGIC + header)
    ct, tag = c.encrypt_and_digest(payload)
    vault_path_for(cfg).write_bytes(sv._MAGIC + header + b"\n" + nonce + tag + ct)
    moved = tmp_path / "elsewhere"
    shutil.move(str(cfg.parent), str(moved))
    sp = moved / "app_settings.json"
    v = SettingsVault.open(vault_path_for(sp), PIN)
    assert v.legacy and v.holds(sp) and v.holds(moved / "send_eth" / "policy.json")


def test_gate_refuses_when_settings_name_a_file_the_vault_lacks(cfg: Path):
    _first_login(cfg)
    vp = vault_path_for(cfg)
    vault = SettingsVault.open(vp, PIN)
    data = json.loads(vault.read(cfg))
    (cfg.parent / "extra_book.json").write_text("{}", encoding="utf-8")
    data["address_books"]["999"] = "extra_book.json"
    vault.write(cfg, json.dumps(data))
    ok, msg, _ = _gate(cfg).apply_pin_auth({"mode": "existing", "pin": PIN})
    assert ok is False and "not in the encrypted vault" in msg


# ---- 5: missing vault, rollback

def test_deleted_vault_is_not_rebuilt_from_an_edited_template(cfg: Path):
    _first_login(cfg)
    book = cfg.parent / "send_eth" / "address_book.anvil.json"
    book.write_text(json.dumps({"Mallory": "0x" + "66" * 20}), encoding="utf-8")
    vault_path_for(cfg).unlink()
    g = _gate(cfg)
    ok, msg, _ = g.apply_pin_auth({"mode": "existing", "pin": PIN})
    assert ok is False and "missing" in msg and g.vault is None
    assert g.wait_unlocked(0) is False


def test_reset_flag_is_the_explicit_way_back(cfg: Path):
    _first_login(cfg)
    vault_path_for(cfg).unlink()
    g = _gate(cfg, reset_vault=True)
    assert g.apply_pin_auth({"mode": "existing", "pin": PIN})[0] is True


def test_older_vault_copy_is_refused(cfg: Path):
    _first_login(cfg)
    vp = vault_path_for(cfg)
    vault = SettingsVault.open(vp, PIN)
    old = vp.read_bytes()
    vault.write(cfg, vault.read(cfg) + " ")
    vp.write_bytes(old)
    with pytest.raises(ModuleError) as e:
        SettingsVault.open(vp, PIN)
    assert e.value.code == "vault_rollback"
    assert SettingsVault.open(vp, PIN, accept_older=True) is not None


def test_failed_vault_write_leaves_memory_as_on_disk(cfg: Path, monkeypatch: pytest.MonkeyPatch):
    import access_layer.app.settings_vault as sv

    vault = SettingsVault.create(vault_path_for(cfg), PIN, collect_settings_files(cfg))
    before = vault.read(cfg)

    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(sv.secrets_store, "_atomic_write_bytes", boom)
    with pytest.raises(OSError):
        vault.write(cfg, "{}")
    assert vault.read(cfg) == before


def test_address_book_path_with_tilde_is_read_through_expanduser(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))  # Windows expands ~ from USERPROFILE
    (tmp_path / "book.json").write_text("{}", encoding="utf-8")
    assert file_overlay.read_text("~/book.json") == "{}"
    file_overlay.write_text("~/book.json", '{"a":"b"}')
    assert (tmp_path / "book.json").read_text() == '{"a":"b"}'
    assert file_overlay.exists("~/book.json")


# ---- 6: PIN change atomicity

class _RefusesSet(keyring.backend.KeyringBackend):
    """In-memory keyring that can be told to refuse writes of the PIN hash."""

    priority = 5

    def __init__(self):
        self.store: dict[tuple[str, str], str] = {}
        self.refuse_name: str | None = None

    def get_password(self, s, u):
        return self.store.get((s, u))

    def set_password(self, s, u, p):
        if u == self.refuse_name:
            raise keyring.errors.PasswordSetError("no")
        self.store[(s, u)] = p

    def delete_password(self, s, u):
        self.store.pop((s, u), None)


def _session_with_vault(cfg: Path):
    from test_settings_save_and_persist import _boot

    g = _first_login(cfg)
    g2 = _gate(cfg)
    assert g2.apply_pin_auth({"mode": "existing", "pin": PIN})[0] is True
    g2.close()
    session, srv, bridge = _boot(cfg.parent)
    return session


def test_keystore_refusing_the_new_hash_keeps_the_old_pin_working(cfg: Path):
    from access_layer.app import session as sm

    inner = keyring.get_keyring()
    wrapper = _RefusesSet()
    keyring.set_keyring(wrapper)
    secrets_store.reset_state()
    try:
        session = _session_with_vault(cfg)
        wrapper.refuse_name = sm._PIN_ENV_NAME
        ok, _msg, _ = session.apply_pin_auth({"mode": "change", "old_pin": PIN, "new_pin": NEW_PIN})
        wrapper.refuse_name = None
        assert ok is False
        file_overlay.set_provider(None)
        # After a restart the old PIN still opens everything and the new one does not.
        assert _gate(cfg).apply_pin_auth({"mode": "existing", "pin": NEW_PIN})[0] is False
        assert _gate(cfg).apply_pin_auth({"mode": "existing", "pin": PIN})[0] is True
    finally:
        keyring.set_keyring(inner)
        secrets_store.reset_state()


def test_pin_change_happy_path_and_restart(cfg: Path):
    session = _session_with_vault(cfg)
    ok, _m, _ = session.apply_pin_auth({"mode": "change", "old_pin": PIN, "new_pin": NEW_PIN})
    assert ok is True
    file_overlay.set_provider(None)
    assert _gate(cfg).apply_pin_auth({"mode": "existing", "pin": NEW_PIN})[0] is True


def test_stop_between_new_vault_and_new_hash_leaves_old_pin_working(cfg: Path):
    _first_login(cfg)
    vp = vault_path_for(cfg)
    vault = SettingsVault.open(vp, PIN)

    def killed():
        raise KeyboardInterrupt  # the process stops before the hash is stored

    with pytest.raises(KeyboardInterrupt):
        vault.rekey(PIN, NEW_PIN, between=killed)
    assert SettingsVault.open(vp, PIN) is not None


def test_staged_vault_is_promoted_when_the_new_pin_is_typed(cfg: Path):
    import os

    _first_login(cfg)
    vp = vault_path_for(cfg)
    vault = SettingsVault.open(vp, PIN)
    # Hard kill: the new vault sits beside the old one, the old one is still in place.
    device_key = secrets_store.get_file_key("KIBO_SETTINGS_VAULT_KEY")
    import access_layer.app.settings_vault as sv

    salt = b"\x01" * 16
    key = sv._derive_key(NEW_PIN, salt, device_key)
    vault._write(key, salt, True, to=sv._staged_path(vp))
    opened = SettingsVault.open(vp, NEW_PIN)
    assert opened.holds(cfg) and not sv._staged_path(vp).exists()
    assert SettingsVault.open(vp, NEW_PIN) is not None
    with pytest.raises(ModuleError):
        SettingsVault.open(vp, PIN)


# ---- 7, 8, 10: settings save

def test_rejected_save_leaves_old_policy_in_force(cfg: Path):
    session = _session_with_vault(cfg)
    old_policy = session.policy
    old_ask = session.ask_before_every_signing
    old_limit = dict(session._auto_approver._policy.auto_approve_limit)
    msg = {
        "policy_caps": {"ETH": {"per_request": "50", "per_recipient": "50"}},
        "auto_approve_limit": {"ETH": "10"},
        "ask_before_every_signing": not old_ask,
        "cloud_model": "zkapi-test",
        "model": "m",
        "base_url": "https://example.invalid/v1",
        "ticket_code": "not-a-real-code",
    }
    with pytest.raises(ModuleError):
        session.apply_page_setup(msg)
    assert session.policy == old_policy
    assert session.ask_before_every_signing == old_ask
    assert dict(session._auto_approver._policy.auto_approve_limit) == old_limit


def test_failed_vault_write_returns_an_error_not_saved(cfg: Path, monkeypatch: pytest.MonkeyPatch):
    import access_layer.app.settings_vault as sv

    session = _session_with_vault(cfg)

    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(sv.secrets_store, "_atomic_write_bytes", boom)
    with pytest.raises(ModuleError) as e:
        session.apply_page_setup({"cloud_threshold": 7})
    assert e.value.code == "save_failed"


def test_removed_custom_token_loses_its_cap_and_auto_limit(cfg: Path):
    from access_layer.core import tokens as tk

    session = _session_with_vault(cfg)
    addr = tk.to_checksum_address("0x" + "12" * 20) if hasattr(tk, "to_checksum_address") else "0x" + "12" * 20
    tok = tk.Token(symbol="ZZZ", chain_id=31337, address=addr, decimals=18, name="Z",
                   supports_permit=False, approve_zero_first=False, verified=False)
    session._custom_tokens.append(tok)
    set_custom_tokens(session._custom_tokens)
    caps = {k: {"per_request": str(v.per_request), "per_recipient": str(v.per_recipient)} for k, v in session.policy.caps.items()}
    caps["ZZZ"] = {"per_request": "5", "per_recipient": "6"}
    session.apply_page_setup({"policy_caps": caps, "auto_approve_limit": {"ZZZ": "1"}})
    assert "ZZZ" in session.policy.caps and "ZZZ" in session.policy.auto_approve_limit
    session.apply_page_setup({"remove_token": {"chain_id": 31337, "address": addr}})
    assert "ZZZ" not in session.policy.caps and "ZZZ" not in session.policy.auto_approve_limit
    assert "ZZZ" not in session._auto_approver._policy.caps


# ---- 9: unlock window

def test_gate_does_not_verify_new_connections_after_unlock(cfg: Path):
    g = _gate(cfg)
    assert g.apply_pin_auth({"mode": "setup", "pin": PIN})[0] is True
    ok, msg, _ = g.apply_pin_auth({"mode": "existing", "pin": "000000"})
    assert ok is False and "starting" in msg.lower()
    ok, _m, _ = g.apply_pin_auth({"mode": "change", "old_pin": "000000", "new_pin": "111111"})
    assert ok is False
    g.close()
