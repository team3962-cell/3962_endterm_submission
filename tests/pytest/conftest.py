"""Shared test settings.

Receipt polling (NEW-06) waits up to 60 s on a real RPC. Tests that do not set
``receipt_poll_timeout_s`` / ``receipt_poll_interval_s`` in the tool config get a short
window here instead, so production code needs no test-only branch.

Keystore isolation (FIX55): every test gets a fresh in-memory ``keyring`` backend so no
test ever reads from or writes to the real user's OS keystore.
"""
import keyring
import keyring.backend
import keyring.errors
import pytest


class InMemoryKeyring(keyring.backend.KeyringBackend):
    """Minimal in-memory keyring backend for tests."""

    priority = 10

    def __init__(self) -> None:
        self._store: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str):
        return self._store.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self._store[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        if (service, username) not in self._store:
            raise keyring.errors.PasswordDeleteError("Password not found")
        del self._store[(service, username)]


@pytest.fixture(autouse=True)
def _isolated_in_memory_keyring():
    from access_layer.app import secrets_store

    previous = keyring.get_keyring()
    mem = InMemoryKeyring()
    keyring.set_keyring(mem)
    secrets_store.reset_state()
    try:
        yield mem
    finally:
        keyring.set_keyring(previous)
        secrets_store.reset_state()


@pytest.fixture(autouse=True)
def _restore_network_settings():
    """The network mode is process-wide (``net.transport.configure``), and ``AppSession(network=...)``
    sets it. Put back whatever was there so one test's Tor mode or own-IP fallback cannot reach a
    later session built without ``network=`` (TESTFIX01)."""
    from access_layer.net import transport

    previous = transport.current_settings()
    try:
        yield
    finally:
        transport.configure(previous)


@pytest.fixture(autouse=True)
def _short_receipt_polling(monkeypatch):
    from access_layer.dag import executor

    monkeypatch.setattr(executor, "RECEIPT_POLL_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(executor, "RECEIPT_POLL_INTERVAL_SECONDS", 0.01)


@pytest.fixture(autouse=True)
def _disable_ocr_by_default(monkeypatch):
    """Keep the default test suite fast; OCR tests opt in by removing this env var."""
    monkeypatch.setenv("ACCESS_LAYER_OCR", "0")
