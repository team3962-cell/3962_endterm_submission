"""OS keystore storage and AES-GCM encrypted secret files (FIX55).

Uses ``keyring`` (Windows Credential Manager, macOS Keychain, Linux Secret Service /
KWallet) under one service name (``"access-layer"``). Values too large for a single
keystore entry (such as OA chat ticket files, which can exceed Windows Credential
Manager's ~2.5 KB limit) are stored on disk encrypted with AES-256-GCM using a random
256-bit file key held in the keystore.

When no usable keystore exists (e.g. headless Linux, ``keyring.backends.fail.Keyring``,
or any keyring error), falls back cleanly to plain ``.env`` / owner-only files and logs
a single plain-language notice.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
import secrets
import tempfile
from typing import Any, Callable, Iterable, Optional

from Crypto.Cipher import AES

log = logging.getLogger(__name__)

SERVICE_NAME = "access-layer"
PIN_SECRET_NAME = "KIBO_PIN_HASH"
TICKETS_FILE_KEY_NAME = "OA_TICKETS_FILE_KEY"
# Name used before OA chat was renamed from "zkAPI" (4 Dec 2026); still read so old ticket files open.
LEGACY_TICKETS_FILE_KEY_NAME = "ZKAPI_TICKETS_FILE_KEY"
FALLBACK_NOTICE = "No system keystore found; your keys are kept in files on this computer."

KNOWN_API_KEY_ENVS: frozenset[str] = frozenset(
    {
        "ACCESS_LAYER_LLM_API_KEY",
        "ACCESS_LAYER_OPENAI_API_KEY",
        "ACCESS_LAYER_XAI_API_KEY",
        "ACCESS_LAYER_ANTHROPIC_API_KEY",
        "TAVILY_API_KEY",
        "ANKR_API_KEY",
        "DRPC_API_KEY",
    }
)

_ENC_MAGIC = b"ALENC1\x00\x00"
_NONCE_LEN = 12
_TAG_LEN = 16
_KEY_LEN = 32
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

_fallback_warned = False


def reset_state() -> None:
    """Reset per-process warning state (intended for tests)."""
    global _fallback_warned
    _fallback_warned = False


def fallback_warned() -> bool:
    """Return True if the keystore fallback warning has been emitted."""
    return _fallback_warned


def _warn_fallback_once() -> None:
    global _fallback_warned
    if not _fallback_warned:
        _fallback_warned = True
        log.warning(FALLBACK_NOTICE)


def _import_keyring():
    try:
        import keyring
        import keyring.backends.fail
        import keyring.errors

        return keyring
    except Exception:  # noqa: BLE001
        return None


def _is_fail_backend(backend: Any, keyring_mod: Any) -> bool:
    if backend is None:
        return True
    try:
        if isinstance(backend, keyring_mod.backends.fail.Keyring):
            return True
    except Exception:  # noqa: BLE001
        pass
    cls = type(backend)
    mod_name = (getattr(cls, "__module__", "") or "").lower()
    cls_name = (getattr(cls, "__name__", "") or "").lower()
    if mod_name.endswith(".fail") or mod_name.endswith(".null"):
        return True
    if cls_name in ("failkeyring", "nullkeyring"):
        return True
    return False


def available() -> bool:
    """Return True if a usable OS keystore backend is available."""
    kr = _import_keyring()
    if kr is None:
        _warn_fallback_once()
        return False
    try:
        backend = kr.get_keyring()
    except Exception:  # noqa: BLE001
        _warn_fallback_once()
        return False
    if _is_fail_backend(backend, kr):
        _warn_fallback_once()
        return False
    return True


def get_checked(name: str) -> tuple[Optional[str], bool]:
    """Read a secret from the OS keystore, returning ``(value, read_ok)``.

    ``read_ok`` is ``True`` when the keystore was queried cleanly (including when no
    usable keystore backend is installed or the secret is absent), and ``False`` when an
    available keystore raised an error while reading.
    """
    if not isinstance(name, str) or not name.strip():
        return None, True
    if not available():
        return None, True
    kr = _import_keyring()
    if kr is None:
        return None, True
    try:
        val = kr.get_password(SERVICE_NAME, name.strip())
    except Exception:  # noqa: BLE001
        _warn_fallback_once()
        return None, False
    if not isinstance(val, str):
        return None, True
    return (val if val else None), True


def get(name: str) -> Optional[str]:
    """Read a secret from the OS keystore, or return None if absent or unavailable."""
    val, _read_ok = get_checked(name)
    return val


def set(name: str, value: str) -> bool:  # noqa: A001 - matches spec API
    """Store a secret in the OS keystore. Returns True on success, False on fallback/error."""
    if not isinstance(name, str) or not name.strip() or not isinstance(value, str) or not value:
        return False
    if not available():
        return False
    kr = _import_keyring()
    if kr is None:
        return False
    try:
        kr.set_password(SERVICE_NAME, name.strip(), value)
    except Exception:  # noqa: BLE001
        _warn_fallback_once()
        return False
    return True


def delete(name: str) -> bool:
    """Remove a secret from the OS keystore. Returns True if removed or already absent."""
    if not isinstance(name, str) or not name.strip():
        return False
    if not available():
        return False
    kr = _import_keyring()
    if kr is None:
        return False
    try:
        kr.delete_password(SERVICE_NAME, name.strip())
        return True
    except kr.errors.PasswordDeleteError:
        return True
    except Exception:  # noqa: BLE001
        _warn_fallback_once()
        return False


# ---------------------------------------------------------------------------
# AES-256-GCM encrypted files backed by a keystore-held 256-bit key
# ---------------------------------------------------------------------------


def is_encrypted_bytes(data: bytes) -> bool:
    """Return True if ``data`` starts with our AES-GCM encrypted file header."""
    return isinstance(data, (bytes, bytearray)) and bytes(data).startswith(_ENC_MAGIC)


def _decode_file_key(raw_hex: Optional[str]) -> Optional[bytes]:
    if not isinstance(raw_hex, str) or not raw_hex.strip():
        return None
    try:
        key = bytes.fromhex(raw_hex.strip())
    except ValueError:
        return None
    return key if len(key) == _KEY_LEN else None


def get_file_key(key_name: str = TICKETS_FILE_KEY_NAME) -> Optional[bytes]:
    """Return the 256-bit file key from the keystore, or None if absent/unavailable."""
    key = _decode_file_key(get(key_name))
    if key is None and key_name == TICKETS_FILE_KEY_NAME:
        key = _decode_file_key(get(LEGACY_TICKETS_FILE_KEY_NAME))
    return key


def get_or_create_file_key(key_name: str = TICKETS_FILE_KEY_NAME) -> Optional[bytes]:
    """Return the existing 256-bit file key or create, store, and read-back a new one."""
    if not available():
        return None
    existing = get_file_key(key_name)
    if existing is not None:
        return existing
    new_key = secrets.token_bytes(_KEY_LEN)
    new_hex = new_key.hex()
    if not set(key_name, new_hex):
        return None
    if get(key_name) != new_hex:
        log.warning("Could not confirm keystore read-back for %s", key_name)
        return None
    return new_key


def encrypt_bytes(plaintext: bytes, key: bytes) -> bytes:
    if len(key) != _KEY_LEN:
        raise ValueError("AES-256-GCM key must be 32 bytes")
    nonce = secrets.token_bytes(_NONCE_LEN)
    cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
    ciphertext, tag = cipher.encrypt_and_digest(plaintext)
    return _ENC_MAGIC + nonce + tag + ciphertext


def decrypt_bytes(blob: bytes, key: bytes) -> bytes:
    if len(key) != _KEY_LEN:
        raise ValueError("AES-256-GCM key must be 32 bytes")
    min_len = len(_ENC_MAGIC) + _NONCE_LEN + _TAG_LEN
    if not is_encrypted_bytes(blob) or len(blob) < min_len:
        raise ValueError("Not a valid encrypted secret file")
    offset = len(_ENC_MAGIC)
    nonce = blob[offset : offset + _NONCE_LEN]
    tag = blob[offset + _NONCE_LEN : offset + _NONCE_LEN + _TAG_LEN]
    ciphertext = blob[offset + _NONCE_LEN + _TAG_LEN :]
    cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
    return cipher.decrypt_and_verify(ciphertext, tag)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_encrypted_json(path: Path, payload: Any, *, key_name: str = TICKETS_FILE_KEY_NAME) -> bool:
    """Atomically write ``payload`` as AES-GCM encrypted JSON when keystore is available.

    Falls back to owner-only plain JSON when no keystore is available. Returns True if
    encrypted, False if written in plain fallback mode.
    """
    plaintext = json.dumps(payload, indent=2).encode("utf-8")
    key = get_or_create_file_key(key_name)
    if key is not None:
        _atomic_write_bytes(path, encrypt_bytes(plaintext, key))
        return True
    _atomic_write_bytes(path, plaintext)
    return False


def read_encrypted_json(path: Path, *, key_name: str = TICKETS_FILE_KEY_NAME) -> Any:
    """Read JSON from ``path``, transparently decrypting if encrypted."""
    raw = path.read_bytes()
    if is_encrypted_bytes(raw):
        key = get_file_key(key_name)
        if key is None:
            raise ValueError(
                f"Cannot decrypt {path.name}: file key {key_name!r} is not available in the system keystore"
            )
        plaintext = decrypt_bytes(raw, key)
        return json.loads(plaintext.decode("utf-8"))
    return json.loads(raw.decode("utf-8"))


# ---------------------------------------------------------------------------
# Startup migration (copy -> read-back confirm -> remove old copy)
# ---------------------------------------------------------------------------


def _parse_env_assignment(raw_line: str) -> Optional[tuple[str, str]]:
    line = raw_line.strip()
    if not line or line.startswith("#") or "=" not in line:
        return None
    key, raw_value = line.split("=", 1)
    key = key.strip()
    if key.startswith("export "):
        key = key[len("export ") :].strip()
    if not _ENV_NAME_RE.fullmatch(key):
        return None
    raw_value = raw_value.strip()
    if len(raw_value) >= 2 and raw_value[0] == raw_value[-1] and raw_value[0] in ("'", '"'):
        quote = raw_value[0]
        inner = raw_value[1:-1]
        raw_value = re.sub(r'\\(["\\])', r"\1", inner) if quote == '"' else inner
    return key, raw_value


def migrate_env_file(env_path: Path, secret_names: Iterable[str]) -> list[str]:
    """Move listed secret names from ``.env`` into the OS keystore.

    For each matching assignment, copies the value into the keystore, reads it back to
    confirm, and only then replaces the line in ``.env`` with
    ``# <NAME> moved to the system keystore``. Leaves any entry untouched if anything fails.
    """
    names = frozenset(n.strip() for n in secret_names if isinstance(n, str) and _ENV_NAME_RE.fullmatch(n.strip()))
    if not names or not env_path.is_file() or not available():
        return []
    try:
        orig_lines = env_path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as exc:
        log.warning("Could not read %s for keystore migration: %s", env_path, exc)
        return []

    migrated: list[str] = []
    new_lines: list[str] = []
    changed = False

    for line in orig_lines:
        parsed = _parse_env_assignment(line)
        if parsed is None:
            new_lines.append(line)
            continue
        key, value = parsed
        if key not in names or not value:
            new_lines.append(line)
            continue
        existing = get(key)
        confirmed = False
        if existing is not None:
            # Already in keystore; keep keystore value and confirm it reads back.
            confirmed = get(key) == existing
        else:
            if set(key, value) and get(key) == value:
                confirmed = True
        if confirmed:
            new_lines.append(f"# {key} moved to the system keystore")
            if key not in migrated:
                migrated.append(key)
            changed = True
        else:
            log.warning("Could not migrate %s to the system keystore; keeping it in %s", key, env_path.name)
            new_lines.append(line)

    if changed:
        try:
            _atomic_write_bytes(env_path, ("\n".join(new_lines) + "\n").encode("utf-8"))
        except OSError as exc:
            log.warning("Could not update %s after keystore migration: %s", env_path, exc)
            return []
        log.info("Migrated secrets from %s to the system keystore: %s", env_path.name, ", ".join(sorted(migrated)))
    return migrated


def migrate_pin_file(
    pin_key_path: Path,
    is_valid_fn: Callable[[str], bool],
    *,
    secret_name: str = PIN_SECRET_NAME,
) -> Optional[str]:
    """Move a valid PIN hash from ``.pin.key`` into the OS keystore and delete the file.

    Only deletes ``.pin.key`` after reading the hash back from the keystore to confirm.
    """
    if not pin_key_path.is_file() or not available():
        return None
    try:
        raw = pin_key_path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError) as exc:
        log.warning("Could not read %s for keystore migration: %s", pin_key_path, exc)
        return None
    if not raw or not is_valid_fn(raw):
        return None

    existing = get(secret_name)
    if existing and is_valid_fn(existing):
        target = existing
    else:
        if not set(secret_name, raw) or get(secret_name) != raw:
            log.warning("Could not migrate PIN hash to the system keystore; keeping %s", pin_key_path.name)
            return None
        target = raw

    if get(secret_name) != target:
        log.warning("Keystore read-back failed for PIN hash; keeping %s", pin_key_path.name)
        return None

    try:
        pin_key_path.unlink()
    except OSError as exc:
        log.warning("PIN hash saved to keystore, but could not remove %s: %s", pin_key_path.name, exc)
    else:
        log.info("Migrated PIN hash from %s to the system keystore", pin_key_path.name)
    return target


def migrate_ticket_file(ticket_path: Path, *, key_name: str = TICKETS_FILE_KEY_NAME) -> bool:
    """Encrypt a plain-JSON ticket file in place using a keystore-held AES-256-GCM key.

    Reads the encrypted temporary file back and decrypts it to verify before replacing
    the plain file. Leaves the plain file intact if anything fails.
    """
    if not ticket_path.is_file() or not available():
        return False
    try:
        raw = ticket_path.read_bytes()
    except OSError as exc:
        log.warning("Could not read %s for encryption migration: %s", ticket_path, exc)
        return False
    if is_encrypted_bytes(raw):
        return False
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False
    if not isinstance(payload, dict):
        return False

    key = get_or_create_file_key(key_name)
    if key is None:
        log.warning("Could not obtain keystore file key; leaving %s unencrypted", ticket_path.name)
        return False

    encrypted = encrypt_bytes(json.dumps(payload, indent=2).encode("utf-8"), key)
    tmp_path: Optional[Path] = None
    try:
        ticket_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=ticket_path.name + ".", suffix=".tmp", dir=str(ticket_path.parent)
        )
        tmp_path = Path(tmp_name)
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        with os.fdopen(fd, "wb") as fh:
            fh.write(encrypted)
            fh.flush()
            os.fsync(fh.fileno())
        # Read back and decrypt using the key read back from the keystore before replacing.
        verify_key = get_file_key(key_name)
        if verify_key is None:
            raise ValueError("Keystore file key could not be read back")
        roundtrip = json.loads(decrypt_bytes(tmp_path.read_bytes(), verify_key).decode("utf-8"))
        if roundtrip != payload:
            raise ValueError("Encrypted ticket file round-trip mismatch")
        os.replace(tmp_path, ticket_path)
        tmp_path = None
        log.info("Encrypted %s with a key stored in the system keystore", ticket_path.name)
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("Could not encrypt %s; leaving plain file intact: %s", ticket_path.name, exc)
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        return False
