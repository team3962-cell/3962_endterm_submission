"""Start-up gate: the app waits for the PIN before it opens (or creates) the encrypted settings vault.

Until the PIN is entered only the bridge runs, and it accepts nothing but the PIN screen. The gate then:
    - first start, no PIN yet: stores the new PIN and creates the vault from the plain settings files;
    - existing PIN, no vault yet (an install from before the vault): checks the PIN, then creates it;
    - existing PIN and vault: checks the PIN and opens the vault with it;
    - vault but no stored PIN (the PIN hash was deleted to "reset" it): the vault stays shut unless the
      PIN typed is the one it was encrypted with, which is then stored again. There is no other way in.
Wrong PINs count towards the same backoff as the login screen (app/pin_attempts.py).

Once the vault is open it serves the settings files (core/file_overlay.py) and the app loads its
settings from it; AppSession then takes over the PIN screen for Lock / unlock and Reset Password.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any, Optional

from ..core import ModuleError, file_overlay
from .pin_attempts import ATTEMPTS_FILENAME, PinAttemptLimiter
from .settings_vault import SettingsVault, collect_settings_files, missing_files, vault_path_for, was_made

log = logging.getLogger(__name__)


class SettingsLockGate:
    """PIN handler used before the app has any settings; opens the vault and signals the start-up."""

    def __init__(
        self,
        settings_path: Path,
        pin_key_path: Path,
        *,
        reset_vault: bool = False,
        accept_older_vault: bool = False,
    ) -> None:
        # reset_vault / accept_older_vault: the explicit choices a user makes by restarting with
        # --reset-settings-vault or --accept-older-settings-vault (see app/__main__.py).
        self._reset_vault = reset_vault
        self._accept_older = accept_older_vault
        # Imported here: session.py imports this package's modules at load time.
        from . import session as _session

        self._s = _session
        self.settings_path = Path(settings_path)
        self.vault_path = vault_path_for(settings_path)
        self._pin_key_path = Path(pin_key_path)
        self._attempts = PinAttemptLimiter(self._pin_key_path.parent / ATTEMPTS_FILENAME)
        self._lock = threading.Lock()
        self._unlocked = threading.Event()
        self.vault: Optional[SettingsVault] = None
        self._pin_hash, self._store_unreadable = _session.load_pin_hash(self._pin_key_path)

    @property
    def pin_configured(self) -> bool:
        return self._pin_hash is not None or self._store_unreadable or self.vault_path.is_file()

    def wait_unlocked(self, timeout: Optional[float] = None) -> bool:
        return self._unlocked.wait(timeout)

    def close(self) -> None:
        self._attempts.close()

    # ------------------------------------------------------------------ PIN handler (bridge)

    def apply_pin_auth(self, msg: dict[str, Any]) -> tuple[bool, str, bool]:
        s = self._s
        with self._lock:
            if self._unlocked.is_set():
                # Unlocked, but AppSession has not taken over the PIN screen yet: never hand out a
                # verified connection from here (T-H14). The page that unlocked was already verified.
                return False, "The app is starting. Try again in a moment.", True
            if self._store_unreadable:
                return False, "Your system keystore could not be read. Unlock it and restart the app.", True
            wait_s = self._attempts.wait_seconds()
            if wait_s > 0:
                return False, s._pin_wait_message(wait_s, tampered=self._attempts.tampered), self.pin_configured
            if not isinstance(msg, dict):
                return False, "Enter all 6 digits of your pincode to continue.", self.pin_configured
            mode = msg.get("mode")
            if mode == "change":
                return False, "Unlock with your current password first.", self.pin_configured
            pin = msg.get("pin")
            if mode not in ("existing", "setup") or not isinstance(pin, str) or s._PIN_RE.fullmatch(pin) is None:
                return False, "Enter all 6 digits of your pincode to continue.", self.pin_configured
            if self._pin_hash is None:
                return self._first_pin(pin)
            if mode == "setup":
                return False, "A pincode is already set. Reload the page and enter it to log in.", True
            if not s._verify_pin_hash(pin, self._pin_hash):
                return self._wrong("Incorrect pincode.")
            vault = self._open_or_create(pin)
            if not isinstance(vault, SettingsVault):
                return vault
            return self._finish(vault, "Pincode verified.")

    def _wrong(self, message: str) -> tuple[bool, str, bool]:
        lock_s = self._attempts.record_failure()
        if lock_s > 0:
            return False, f"{message[:-1]}. Too many attempts — try again in {self._s._format_wait(lock_s)}.", True
        return False, message, True

    def _first_pin(self, pin: str) -> tuple[bool, str, bool]:
        """No stored PIN: a brand-new install, or a vault whose PIN hash was removed."""
        if self.vault_path.is_file():
            # Only the PIN the vault was encrypted with may open it; it becomes the stored PIN again.
            try:
                vault = SettingsVault.open(self.vault_path, pin, accept_older=self._accept_older)
            except ModuleError as exc:
                if exc.code == "vault_locked":
                    return self._wrong(
                        "Your settings are encrypted with your previous pincode. Enter that pincode."
                    )
                return False, self._vault_problem(exc), True
            self._store_hash(pin)
            return self._finish(vault, "Pincode restored. Your settings are unlocked.")
        vault = self._open_or_create(pin)
        if not isinstance(vault, SettingsVault):
            return vault
        # Store the PIN BEFORE signalling "unlocked": the main thread builds AppSession as soon as it is
        # signalled, and AppSession must find this PIN (else it would offer first-time setup again).
        # Stored only after the vault exists, so the two never disagree.
        try:
            self._store_hash(pin)
        except OSError:
            log.warning("Pincode could not be saved")
            return False, "Pincode could not be saved.", False
        return self._finish(vault, "Pincode set.")

    def _store_hash(self, pin: str) -> None:
        hashed = self._s._hash_pin(pin)
        self._s.save_pin_hash(self._pin_key_path, hashed)
        self._pin_hash = hashed

    def _open_or_create(self, pin: str) -> "SettingsVault | tuple[bool, str, bool]":
        """The vault opened (or first created) with ``pin``, or the error reply for the page."""
        try:
            if self.vault_path.is_file():
                vault = SettingsVault.open(self.vault_path, pin, accept_older=self._accept_older)
                left_out = missing_files(vault, self.settings_path)
                if left_out:
                    log.warning("Settings vault does not hold %d file(s) its settings name: refusing", len(left_out))
                    return (
                        False,
                        "Your settings name a file that is not in the encrypted vault ("
                        + ", ".join(p.name for p in left_out[:3])
                        + "). Starting would read it as plain text, so the app stops here. "
                        "Restore the vault, or restart with --reset-settings-vault to start again from the template.",
                        True,
                    )
                if vault.legacy:
                    vault.save()  # rewrite an older vault with folder-relative names
            elif was_made(self.vault_path) and not self._reset_vault:
                # The vault was made on this computer and is gone: do not rebuild it from the plain
                # template files, which anyone with file access can edit (R2-C-1).
                log.warning("Settings vault %s is missing but was created before: refusing to rebuild it", self.vault_path.name)
                return (
                    False,
                    f"Your encrypted settings file ({self.vault_path.name}) is missing. Restore it from a backup and "
                    "restart, or restart with --reset-settings-vault to start again from the plain template "
                    "(your saved settings are then lost).",
                    True,
                )
            else:
                if self._reset_vault and was_made(self.vault_path):
                    log.warning("Settings vault reset to the template at the user's request")
                # First time with the vault: encrypt the current plain settings files into it.
                vault = SettingsVault.create(self.vault_path, pin, collect_settings_files(self.settings_path))
        except ModuleError as exc:
            return False, self._vault_problem(exc), True
        except (OSError, ValueError) as exc:
            log.warning("Settings vault could not be created: %s", exc)
            return False, "Your settings could not be encrypted. Check the settings file and restart the app.", True
        return vault

    def _finish(self, vault: SettingsVault, message: str) -> tuple[bool, str, bool]:
        self.vault = vault
        file_overlay.set_provider(vault)
        self._attempts.record_success()
        self._unlocked.set()
        log.info("Settings vault unlocked")
        return True, message, True

    @staticmethod
    def _vault_problem(exc: ModuleError) -> str:
        log.warning("Settings vault could not be opened: %s", exc.code)
        if exc.code == "vault_key_missing":
            return (
                "Your settings vault needs its key from the system keystore, and the keystore no longer has it. "
                "Restore the keystore, or delete app_settings.vault to start again from the template."
            )
        if exc.code == "vault_rollback":
            return (
                "This settings vault is an older copy than the one this computer last saved. "
                "Restore the newest copy, or restart with --accept-older-settings-vault to use this one."
            )
        if exc.code == "vault_locked":
            return "Your settings vault did not open with this pincode: it was changed outside the app."
        return "Your settings vault is damaged. Restore it, or delete app_settings.vault to start again."
