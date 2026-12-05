"""Settings, policy and address books encrypted with the PIN (app/settings_vault.py, app/settings_lock.py)."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from access_layer.app import secrets_store
from access_layer.app.session import load_settings
from access_layer.app.settings_lock import SettingsLockGate
from access_layer.app.settings_vault import DEVICE_KEY_NAME, SettingsVault, collect_settings_files, vault_path_for
from access_layer.core import ModuleError, file_overlay

REPO = (Path(__file__).resolve().parents[2] / "source")
PIN = "135790"
NEW_PIN = "246801"


@pytest.fixture(autouse=True)
def _no_vault_left_active():
    yield
    file_overlay.set_provider(None)


@pytest.fixture
def settings_copy(tmp_path: Path) -> Path:
    """A private copy of the example settings, policy and address books."""
    shutil.copy(REPO / "examples" / "app_settings.json", tmp_path / "app_settings.json")
    shutil.copytree(REPO / "examples" / "send_eth", tmp_path / "send_eth")
    return tmp_path / "app_settings.json"


def _gate(settings_path: Path) -> SettingsLockGate:
    return SettingsLockGate(settings_path, settings_path.parent / ".pin.key")


# ---------------------------------------------------------------------------- vault


def test_vault_holds_settings_policy_and_books_and_is_unreadable_on_disk(settings_copy: Path):
    files = collect_settings_files(settings_copy)
    names = {p.name for p in files}
    assert {"app_settings.json", "policy.json"} <= names
    assert any(n.startswith("address_book") for n in names)

    vault = SettingsVault.create(vault_path_for(settings_copy), PIN, files)
    raw = vault.path.read_bytes()
    # Real values from the files must not appear (the ciphertext is random bytes).
    book_text = next(t for p, t in files.items() if p.name.startswith("address_book"))
    an_address = next(v for v in json.loads(book_text).values()).encode()
    assert b"per_request" not in raw and b"model_options" not in raw and an_address not in raw


def test_vault_opens_only_with_its_pin(settings_copy: Path):
    path = vault_path_for(settings_copy)
    SettingsVault.create(path, PIN, collect_settings_files(settings_copy))
    assert SettingsVault.open(path, PIN).holds(settings_copy)
    with pytest.raises(ModuleError) as exc_info:
        SettingsVault.open(path, "000000")
    assert exc_info.value.code == "vault_locked"


@pytest.mark.parametrize("where", ["header", "body"])
def test_any_changed_byte_refuses_to_open(settings_copy: Path, where: str):
    path = vault_path_for(settings_copy)
    SettingsVault.create(path, PIN, collect_settings_files(settings_copy))
    raw = bytearray(path.read_bytes())
    idx = raw.index(b'"salt":"') + 9 if where == "header" else len(raw) - 1
    raw[idx] ^= 0x01
    path.write_bytes(bytes(raw))
    with pytest.raises(ModuleError) as exc_info:
        SettingsVault.open(path, PIN)
    assert exc_info.value.code in ("vault_locked", "vault_damaged")


def test_copied_vault_is_useless_without_this_computers_key(settings_copy: Path):
    path = vault_path_for(settings_copy)
    SettingsVault.create(path, PIN, collect_settings_files(settings_copy))
    secrets_store.delete(DEVICE_KEY_NAME)  # as on another computer
    with pytest.raises(ModuleError) as exc_info:
        SettingsVault.open(path, PIN)
    assert exc_info.value.code == "vault_key_missing"


def test_rekey_needs_the_old_pin_and_moves_to_the_new_one(settings_copy: Path):
    path = vault_path_for(settings_copy)
    vault = SettingsVault.create(path, PIN, collect_settings_files(settings_copy))
    with pytest.raises(ModuleError):
        vault.rekey("000000", NEW_PIN)
    vault.rekey(PIN, NEW_PIN)
    with pytest.raises(ModuleError):
        SettingsVault.open(path, PIN)
    assert SettingsVault.open(path, NEW_PIN).holds(settings_copy)


# ---------------------------------------------------------------------------- reading through the vault


def test_editing_the_plain_files_changes_nothing_once_the_vault_exists(settings_copy: Path):
    gate = _gate(settings_copy)
    assert gate.apply_pin_auth({"mode": "setup", "pin": PIN})[0] is True
    before = load_settings(settings_copy)

    # Someone edits the plain policy file on disk to raise every cap.
    policy_path = settings_copy.parent / "send_eth" / "policy.json"
    data = json.loads(policy_path.read_text())
    for cap in data["caps"].values():
        cap["per_request"] = "1000000"
    policy_path.write_text(json.dumps(data))

    after = load_settings(settings_copy)
    assert after.policy.caps == before.policy.caps


def test_saves_go_into_the_vault_not_the_plain_file(settings_copy: Path):
    gate = _gate(settings_copy)
    gate.apply_pin_auth({"mode": "setup", "pin": PIN})
    plain_before = settings_copy.read_text()

    file_overlay.write_text(settings_copy, plain_before + " ")
    assert settings_copy.read_text() == plain_before  # the plain template is untouched
    reopened = SettingsVault.open(vault_path_for(settings_copy), PIN)
    assert reopened.read(settings_copy).endswith(" ")  # the change is in the encrypted vault


# ---------------------------------------------------------------------------- start-up gate


def test_first_start_sets_the_pin_and_creates_the_vault(settings_copy: Path):
    gate = _gate(settings_copy)
    assert gate.pin_configured is False
    assert gate.apply_pin_auth({"mode": "setup", "pin": PIN}) == (True, "Pincode set.", True)
    assert gate.wait_unlocked(0)
    assert vault_path_for(settings_copy).is_file()
    assert isinstance(file_overlay.active_provider(), SettingsVault)


def test_restart_opens_the_vault_with_the_pin_and_refuses_a_wrong_one(settings_copy: Path):
    _gate(settings_copy).apply_pin_auth({"mode": "setup", "pin": PIN})
    file_overlay.set_provider(None)

    gate = _gate(settings_copy)
    assert gate.pin_configured is True
    ok, msg, _ = gate.apply_pin_auth({"mode": "existing", "pin": "000000"})
    assert ok is False and msg == "Incorrect pincode." and not gate.wait_unlocked(0)
    assert gate.apply_pin_auth({"mode": "existing", "pin": PIN})[0] is True
    assert gate.wait_unlocked(0)


def test_deleting_the_pin_hash_does_not_open_the_vault_with_a_new_pin(settings_copy: Path):
    from access_layer.app.session import _PIN_ENV_NAME

    _gate(settings_copy).apply_pin_auth({"mode": "setup", "pin": PIN})
    file_overlay.set_provider(None)
    secrets_store.delete(_PIN_ENV_NAME)  # the "forgot PIN" reset

    gate = _gate(settings_copy)
    ok, msg, _ = gate.apply_pin_auth({"mode": "setup", "pin": NEW_PIN})
    assert ok is False and "previous pincode" in msg and not gate.wait_unlocked(0)

    # Only the PIN the vault was encrypted with opens it, and becomes the stored PIN again.
    ok2, msg2, _ = gate.apply_pin_auth({"mode": "setup", "pin": PIN})
    assert ok2 is True and "restored" in msg2.lower()


def test_tampered_vault_is_refused_at_start_up(settings_copy: Path):
    _gate(settings_copy).apply_pin_auth({"mode": "setup", "pin": PIN})
    file_overlay.set_provider(None)
    path = vault_path_for(settings_copy)
    raw = bytearray(path.read_bytes())
    raw[-1] ^= 0x01
    path.write_bytes(bytes(raw))

    gate = _gate(settings_copy)
    ok, msg, _ = gate.apply_pin_auth({"mode": "existing", "pin": PIN})
    assert ok is False and "changed outside the app" in msg and not gate.wait_unlocked(0)


def test_change_is_refused_while_locked(settings_copy: Path):
    gate = _gate(settings_copy)
    gate.apply_pin_auth({"mode": "setup", "pin": PIN})
    file_overlay.set_provider(None)
    locked = _gate(settings_copy)
    ok, msg, _ = locked.apply_pin_auth({"mode": "change", "old_pin": PIN, "new_pin": NEW_PIN})
    assert ok is False and "unlock" in msg.lower()


# ---------------------------------------------------------------------------- Reset Password re-encrypts


def test_reset_password_re_encrypts_the_vault(settings_copy: Path):
    from test_app import _FakeAppBridge, _make_rpc, _send_policy
    from access_layer.app import AppSession

    gate = _gate(settings_copy)
    gate.apply_pin_auth({"mode": "setup", "pin": PIN})
    settings = load_settings(settings_copy)
    session = AppSession(
        bridge=_FakeAppBridge([]),
        tagger=lambda text, book: None,
        planner=lambda *a, **k: None,
        llm=lambda msgs: "",
        rpc=_make_rpc({}),
        address_book=settings.address_book,
        policy=_send_policy(),
        settings_path=str(settings_copy),
        env_path=str(settings_copy.parent / ".env"),
    )
    ok, msg, _ = session.apply_pin_auth({"mode": "change", "old_pin": PIN, "new_pin": NEW_PIN})
    assert ok is True, msg

    path = vault_path_for(settings_copy)
    with pytest.raises(ModuleError):
        SettingsVault.open(path, PIN)
    assert SettingsVault.open(path, NEW_PIN).holds(settings_copy)
    # The running app keeps working with the vault under the new PIN.
    assert load_settings(settings_copy).address_book == settings.address_book


# ---------------------------------------------------------------------------- start-up over a real WebSocket


@pytest.mark.asyncio
async def test_locked_start_up_over_the_bridge(settings_copy: Path):
    """The order __main__ uses: bridge first (PIN only), vault opens, then settings reach the page."""
    import asyncio

    from test_app import _FakeAppBridge  # noqa: F401  (keeps the shared fixtures importable)
    from test_bridge import ADDR, ORIGIN, url
    from websockets.asyncio.client import connect

    from access_layer.app import AppSession
    from access_layer.bridge import BridgeServer, BridgeSession
    from access_layer.core import HttpRpcClient

    srv = BridgeServer(port=0, pin_required=True)
    bridge = BridgeSession(srv, timeout=5)
    gate = _gate(settings_copy)
    bridge.set_pin_handler(gate.apply_pin_auth)
    bridge.set_pin_configured(gate.pin_configured)
    bridge.start()
    try:
        async with connect(url(srv), origin=ORIGIN) as ws:
            await ws.send(json.dumps({"v": 1, "type": "hello", "address": ADDR, "chainId": 31337, "wallet": "Fake"}))
            first = json.loads(await asyncio.wait_for(ws.recv(), 2))
            assert first["type"] == "hello" and first.get("locked") is True and "cloud_setup" not in first

            await ws.send(json.dumps({"v": 1, "type": "pin_auth", "mode": "setup", "pin": PIN}))
            while True:
                reply = json.loads(await asyncio.wait_for(ws.recv(), 2))
                if reply["type"] == "pin_result":
                    break
            assert reply["ok"] is True
            assert await asyncio.to_thread(gate.wait_unlocked, 2)

            # Main thread: settings come out of the vault, and the session takes over the bridge.
            settings = load_settings(settings_copy)
            AppSession(
                bridge=bridge,
                tagger=lambda text, book: None,
                planner=lambda *a, **k: None,
                llm=lambda msgs: "",
                rpc=HttpRpcClient("http://127.0.0.1:8545"),
                address_book=settings.address_book,
                policy=settings.policy,
                rpc_options=settings.rpc_options,
                rpc_default=settings.rpc_default,
                settings_path=str(settings_copy),
                env_path=str(settings_copy.parent / ".env"),
            )
            # The page now receives the settings that were locked away.
            for _ in range(20):
                msg = json.loads(await asyncio.wait_for(ws.recv(), 2))
                if msg["type"] == "hello" and msg.get("locked") is False and "cloud_setup" in msg:
                    break
            else:
                pytest.fail("the page never received the unlocked settings")
            assert msg["cloud_setup"]["address_book"] == settings.address_book
    finally:
        bridge.stop()


# ---------------------------------------------------------------------------- review fixes


def test_first_pin_is_stored_before_unlock_is_signalled(settings_copy: Path):
    """__main__ builds AppSession the moment the gate signals; the PIN must already be stored then."""
    from access_layer.app.session import load_pin_hash

    gate = _gate(settings_copy)
    seen: list[object] = []
    real_set = gate._unlocked.set

    def _set() -> None:
        seen.append(load_pin_hash(settings_copy.parent / ".pin.key")[0])
        real_set()

    gate._unlocked.set = _set  # type: ignore[method-assign]
    assert gate.apply_pin_auth({"mode": "setup", "pin": PIN})[0] is True
    assert seen and seen[0] is not None


def test_failed_write_during_pin_change_keeps_the_old_pin(settings_copy: Path, monkeypatch: pytest.MonkeyPatch):
    import access_layer.app.settings_vault as sv

    path = vault_path_for(settings_copy)
    vault = SettingsVault.create(path, PIN, collect_settings_files(settings_copy))

    def _disk_full(*_a, **_k):
        raise OSError("No space left on device")

    monkeypatch.setattr(sv.secrets_store, "_atomic_write_bytes", _disk_full)
    with pytest.raises(OSError):
        vault.rekey(PIN, NEW_PIN)
    monkeypatch.undo()

    # A later save still uses the old PIN, so the vault and the stored PIN never part ways.
    vault.write(settings_copy, settings_copy.read_text() + " ")
    assert SettingsVault.open(path, PIN).read(settings_copy).endswith(" ")
    with pytest.raises(ModuleError):
        SettingsVault.open(path, NEW_PIN)
