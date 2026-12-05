"""Settings vault: the settings, policy and address-book files, encrypted with a key from the PIN.

What it holds:
    One file, ``app_settings.vault`` next to the settings file, holding the text of the settings file,
    the policy file and every address-book file it names. While the app runs, these are served from the
    decrypted copy in memory (core/file_overlay.py) and every save on the page re-encrypts the vault.
    The plain JSON files are only the first-run template: once the vault exists, editing them changes
    nothing, and the vault itself cannot be edited without the PIN.

Key:
    key = HMAC-SHA256(device_key, PBKDF2-SHA256(PIN, salt, 200,000 rounds))
    - The PIN part means the vault opens only with the PIN.
    - device_key is a random 256-bit key in the OS keystore (``KIBO_SETTINGS_VAULT_KEY``). A 6-digit
      PIN alone has only a million values, so a copied vault could be tried offline; with the device key
      the copy is useless off this computer. Without a usable keystore (headless) the PIN part is used
      alone, and a notice is logged.
    - AES-256-GCM encrypts and authenticates the contents; the header (version, salt, whether the
      device key is used) is authenticated too, so changing any byte makes the vault refuse to open.

Changing the PIN (Settings -> Reset Password) re-encrypts the vault: the old PIN must open it first,
then it is written again under a new salt and the new PIN. There is no way around the PIN: if it is
forgotten, the vault cannot be opened (delete it to start again from the template).

File names inside the vault are relative to the settings folder, so moving or renaming the folder keeps
the vault working (older vaults with absolute names are remapped on open and rewritten).

Rollback and deletion: every save raises a generation number kept inside the vault and mirrored in the
system keystore (``KIBO_SETTINGS_VAULT_GEN_<vault id>``). An older copy of the vault is refused. The
keystore also notes that a vault was made for the folder, so a deleted vault is never silently rebuilt
from the plain template files. Without a keystore these two checks are off (a notice is logged).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
from pathlib import Path
from typing import Callable, Optional

from Crypto.Cipher import AES

from . import secrets_store
from ..core import ModuleError

log = logging.getLogger(__name__)

MOD = "app.settings_vault"
VAULT_SUFFIX = ".vault"
DEVICE_KEY_NAME = "KIBO_SETTINGS_VAULT_KEY"
PBKDF2_ROUNDS = 200_000
_MAGIC = b"KIBO-SETTINGS-VAULT\n"
_VERSION = 1
_PAYLOAD_VERSION = 2
GEN_KEY_PREFIX = "KIBO_SETTINGS_VAULT_GEN_"
MADE_KEY_PREFIX = "KIBO_SETTINGS_VAULT_MADE_"
_NONCE_LEN = 12
_TAG_LEN = 16


def vault_path_for(settings_path: str | Path) -> Path:
    return Path(settings_path).with_suffix(VAULT_SUFFIX)


def _err(code: str, message: str) -> ModuleError:
    return ModuleError(MOD, code, message)


def _norm(path: str | Path) -> Path:
    return Path(path).expanduser().resolve()


def _derive_key(pin: str, salt: bytes, device_key: Optional[bytes]) -> bytes:
    stretched = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, PBKDF2_ROUNDS, dklen=32)
    if device_key is None:
        return stretched
    return hmac.new(device_key, stretched, hashlib.sha256).digest()


def _device_key(*, create: bool) -> Optional[bytes]:
    if not secrets_store.available():
        return None
    if create:
        return secrets_store.get_or_create_file_key(DEVICE_KEY_NAME)
    return secrets_store.get_file_key(DEVICE_KEY_NAME)


def _folder_tag(vault_path: Path) -> str:
    folder = str(Path(vault_path).expanduser().resolve().parent)
    return hashlib.sha256(folder.encode("utf-8")).hexdigest()[:16]


def was_made(vault_path: Path) -> bool:
    """True when a vault was created for this folder before (noted in the system keystore)."""
    return bool(secrets_store.available() and secrets_store.get(MADE_KEY_PREFIX + _folder_tag(vault_path)))


def _mark_made(vault_path: Path, vid: str) -> None:
    if secrets_store.available() and not secrets_store.set(MADE_KEY_PREFIX + _folder_tag(vault_path), vid):
        log.warning("The keystore could not note that the settings vault exists")


def _mirror_gen(vid: str) -> int:
    if not secrets_store.available():
        return 0
    try:
        return max(0, int(secrets_store.get(GEN_KEY_PREFIX + vid) or 0))
    except ValueError:
        return 0


def _set_mirror_gen(vid: str, gen: int) -> None:
    if secrets_store.available() and not secrets_store.set(GEN_KEY_PREFIX + vid, str(gen)):
        log.warning("The keystore could not record the settings vault generation")


def _named_paths(data: dict, sp: Path) -> list[tuple[str, Path]]:
    """(kind, path) of the policy and address-book files a settings file names."""

    def _rel(raw: object) -> Optional[Path]:
        if not isinstance(raw, str) or not raw.strip():
            return None
        p = Path(raw.strip()).expanduser()
        return _norm(p if p.is_absolute() else sp.parent / p)

    out: list[tuple[str, Path]] = []
    for key in ("policy", "address_book"):
        p = _rel(data.get(key))
        if p is not None:
            out.append((key, p))
    books = data.get("address_books")
    if isinstance(books, dict):
        for raw in books.values():
            p = _rel(raw)
            if p is not None:
                out.append(("address_books", p))
    return out


def collect_settings_files(settings_path: str | Path) -> dict[Path, str]:
    """The settings file plus the policy and address-book files it names (missing books start empty)."""
    sp = _norm(settings_path)
    text = sp.read_text(encoding="utf-8")
    data = json.loads(text)
    if not isinstance(data, dict):
        raise _err("bad_settings", "the settings file must contain a JSON object")
    files: dict[Path, str] = {sp: text}
    for kind, p in _named_paths(data, sp):
        if kind == "address_books":
            files[p] = p.read_text(encoding="utf-8") if p.is_file() else "{}\n"
        elif p.is_file():
            files[p] = p.read_text(encoding="utf-8")
    return files


def missing_files(vault: "SettingsVault", settings_path: str | Path) -> list[Path]:
    """Files the vault's own settings name that exist on disk but are not in the vault.

    Such a file would be read as plain text and written back as plain text: refuse to start instead.
    """
    sp = _norm(settings_path)
    if not vault.holds(sp):
        return [sp]
    try:
        data = json.loads(vault.read(sp))
    except (ValueError, OSError):
        return [sp]
    if not isinstance(data, dict):
        return [sp]
    return [p for _k, p in _named_paths(data, sp) if not vault.holds(p) and p.exists()]


def _staged_path(path: Path) -> Path:
    return Path(str(path) + ".new")


def _remap_legacy(path: Path, files: dict[Path, str]) -> dict[Path, str]:
    """Old vaults keyed files by absolute path. Re-root them on the folder the vault is in now."""
    root = _norm(path).parent
    anchor = next((p for p in files if p.stem == Path(path).stem and p.suffix != VAULT_SUFFIX), None)
    if anchor is None:
        return files
    old_root = anchor.parent
    out: dict[Path, str] = {}
    for p, t in files.items():
        try:
            out[_norm(root / p.relative_to(old_root))] = t
        except ValueError:
            out[p] = t
    return out


class SettingsVault:
    """The decrypted settings files of one vault, and the means to save them encrypted again."""

    def __init__(
        self,
        path: Path,
        files: dict[Path, str],
        key: bytes,
        salt: bytes,
        uses_device_key: bool,
        vid: Optional[str] = None,
        gen: int = 0,
        legacy: bool = False,
    ):
        self.path = path
        self._files = {_norm(p): t for p, t in files.items()}
        self._key = key
        self._salt = salt
        self._uses_device_key = uses_device_key
        self._vid = vid or secrets.token_hex(8)
        self._gen = gen
        self.legacy = legacy  # opened from a vault that used absolute file names
        self._lock = threading.Lock()

    @property
    def generation(self) -> int:
        return self._gen

    # ------------------------------------------------------------------ file provider (core.file_overlay)

    def holds(self, path: Path) -> bool:
        return _norm(path) in self._files

    def read(self, path: Path) -> str:
        with self._lock:
            return self._files[_norm(path)]

    def write(self, path: Path, text: str) -> None:
        """Save ``text``; if the write fails the in-memory copy is put back (memory never leads disk)."""
        key = _norm(path)
        with self._lock:
            had, old = key in self._files, self._files.get(key)
            self._files[key] = text
            try:
                self._save_locked()
            except BaseException:
                if had:
                    self._files[key] = old  # type: ignore[assignment]
                else:
                    self._files.pop(key, None)
                raise

    def save(self) -> None:
        with self._lock:
            self._save_locked()

    # ------------------------------------------------------------------ create / open / re-key

    @classmethod
    def create(cls, path: Path, pin: str, files: dict[Path, str]) -> "SettingsVault":
        device_key = _device_key(create=True)
        if device_key is None:
            log.warning("No system keystore: the settings vault is protected by the PIN alone")
        salt = secrets.token_bytes(16)
        vault = cls(path, files, _derive_key(pin, salt, device_key), salt, device_key is not None)
        with vault._lock:
            vault._save_locked()
        _mark_made(path, vault._vid)
        log.info("Settings vault created at %s (%d files)", path, len(vault._files))
        return vault

    @classmethod
    def open(cls, path: Path, pin: str, *, accept_older: bool = False) -> "SettingsVault":
        staged = _staged_path(path)
        try:
            vault = cls._open_file(path, pin, accept_older=accept_older)
        except ModuleError as exc:
            if exc.code != "vault_locked" or not staged.is_file():
                raise
            # A Reset Password that stopped half way: the new vault was written but not moved in place.
            vault = cls._open_file(staged, pin, accept_older=accept_older)
            vault.path = path
            os.replace(staged, path)
            log.warning("Finished an interrupted password change")
            return vault
        if staged.is_file():
            staged.unlink(missing_ok=True)  # the change never got as far as the stored password
        return vault

    @classmethod
    def _open_file(cls, path: Path, pin: str, *, accept_older: bool) -> "SettingsVault":
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise _err("vault_unreadable", f"the settings vault could not be read: {exc}") from None
        header, nonce, tag, ciphertext = cls._split(raw)
        try:
            meta = json.loads(header.decode("utf-8"))
            if meta.get("v") != _VERSION:
                raise ValueError("version")
            salt = bytes.fromhex(meta["salt"])
            uses_device_key = bool(meta["device_key"])
        except (ValueError, KeyError, TypeError, UnicodeDecodeError, json.JSONDecodeError):
            raise _err("vault_damaged", "the settings vault header is damaged") from None
        device_key = _device_key(create=False) if uses_device_key else None
        if uses_device_key and device_key is None:
            raise _err(
                "vault_key_missing",
                "the settings vault needs its key from the system keystore, and the keystore no longer has it",
            )
        key = _derive_key(pin, salt, device_key)
        cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
        cipher.update(_MAGIC + header)
        try:
            plaintext = cipher.decrypt_and_verify(ciphertext, tag)
        except ValueError:
            raise _err(
                "vault_locked",
                "the settings vault did not open with this PIN (wrong PIN, or the vault was changed)",
            ) from None
        root = _norm(path).parent
        try:
            payload = json.loads(plaintext.decode("utf-8"))
            raw_files = payload["files"]
            if not all(isinstance(k, str) and isinstance(t, str) for k, t in raw_files.items()):
                raise ValueError("text")
            vid = payload.get("vid") or None
            gen = payload.get("gen", 0)
            if vid is not None and not isinstance(vid, str):
                raise ValueError("vid")
            if isinstance(gen, bool) or not isinstance(gen, int) or gen < 0:
                raise ValueError("gen")
            legacy = not payload.get("rel")
            if legacy:
                files = _remap_legacy(path, {Path(k): t for k, t in raw_files.items()})
            else:
                files = {_norm(root / k): t for k, t in raw_files.items()}
        except (ValueError, KeyError, TypeError, AttributeError, UnicodeDecodeError, json.JSONDecodeError):
            raise _err("vault_damaged", "the settings vault contents are damaged") from None
        if vid is not None:
            seen = _mirror_gen(vid)
            if gen < seen and not accept_older:
                raise _err(
                    "vault_rollback",
                    f"this settings vault is an older copy (generation {gen}, this computer has seen {seen})",
                )
            if gen > seen or accept_older:
                _set_mirror_gen(vid, gen)
            _mark_made(path, vid)
        return cls(path, files, key, salt, uses_device_key, vid=vid, gen=gen, legacy=legacy)

    def rekey(
        self,
        old_pin: str,
        new_pin: str,
        *,
        between: Optional[Callable[[], None]] = None,
        undo: Optional[Callable[[], None]] = None,
    ) -> None:
        """Re-encrypt under ``new_pin``; the old PIN must open the vault on disk first.

        Two steps so that a crash or a failure never leaves a vault no stored PIN opens:
        the new vault is written beside the old one, ``between()`` stores the new PIN hash (it may
        raise: nothing has changed yet), then the new vault replaces the old one. If the move fails,
        ``undo()`` puts the old PIN hash back. A restart after a stop in the middle finishes the job
        (see ``open``).
        """
        SettingsVault.open(self.path, old_pin)  # proves the old PIN against the vault on disk
        staged = _staged_path(self.path)
        with self._lock:
            # The in-memory files are the newest (every save already went to disk with the old key).
            device_key = _device_key(create=True)
            salt = secrets.token_bytes(16)
            key = _derive_key(new_pin, salt, device_key)
            gen = self._write(key, salt, device_key is not None, to=staged)
            hash_started = False
            try:
                if between is not None:
                    hash_started = True
                    between()
                os.replace(staged, self.path)
            except BaseException:
                staged.unlink(missing_ok=True)
                if hash_started and undo is not None:
                    try:
                        undo()
                    except Exception:  # noqa: BLE001
                        log.error("The old password hash could not be put back after a failed change")
                raise
            self._key, self._salt, self._uses_device_key, self._gen = key, salt, device_key is not None, gen
            _set_mirror_gen(self._vid, gen)
        log.info("Settings vault re-encrypted with the new PIN")

    # ------------------------------------------------------------------ storage

    @staticmethod
    def _split(raw: bytes) -> tuple[bytes, bytes, bytes, bytes]:
        if not raw.startswith(_MAGIC):
            raise _err("vault_damaged", "this is not a settings vault file")
        rest = raw[len(_MAGIC) :]
        nl = rest.find(b"\n")
        if nl <= 0 or len(rest) < nl + 1 + _NONCE_LEN + _TAG_LEN:
            raise _err("vault_damaged", "the settings vault file is truncated")
        header = rest[:nl]
        body = rest[nl + 1 :]
        return header, body[:_NONCE_LEN], body[_NONCE_LEN : _NONCE_LEN + _TAG_LEN], body[_NONCE_LEN + _TAG_LEN :]

    def _save_locked(self) -> None:
        gen = self._write(self._key, self._salt, self._uses_device_key)
        self._gen = gen
        _set_mirror_gen(self._vid, gen)

    def _rel_key(self, p: Path) -> str:
        try:
            return Path(os.path.relpath(p, _norm(self.path).parent)).as_posix()
        except ValueError:  # another drive on Windows: keep the full path
            return str(p)

    def _write(self, key: bytes, salt: bytes, uses_device_key: bool, *, to: Optional[Path] = None) -> int:
        """Write the vault (to ``to`` if given); return the generation written."""
        gen = self._gen + 1
        header = json.dumps(
            {"v": _VERSION, "salt": salt.hex(), "device_key": uses_device_key},
            separators=(",", ":"),
        ).encode("utf-8")
        payload = json.dumps(
            {
                "v": _PAYLOAD_VERSION,
                "rel": True,
                "vid": self._vid,
                "gen": gen,
                "files": {self._rel_key(p): t for p, t in self._files.items()},
            }
        ).encode("utf-8")
        nonce = secrets.token_bytes(_NONCE_LEN)
        cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
        cipher.update(_MAGIC + header)
        ciphertext, tag = cipher.encrypt_and_digest(payload)
        secrets_store._atomic_write_bytes(to or self.path, _MAGIC + header + b"\n" + nonce + tag + ciphertext)
        return gen
