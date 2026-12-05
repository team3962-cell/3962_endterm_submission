"""Wrong-PIN backoff kept by the backend: doubling locks, restart-proof, clock-proof, edit-proof."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from access_layer.app import secrets_store
from access_layer.app.pin_attempts import (
    ATTEMPTS_FILENAME,
    ATTEMPTS_KEY_NAME,
    MAX_LOCK_SECONDS,
    PinAttemptLimiter,
    key_name_for,
    lock_seconds_for,
)


class Clock:
    def __init__(self, start: float = 1000.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t


def _limiter(path: Path | None, clock: Clock) -> PinAttemptLimiter:
    return PinAttemptLimiter(path, clock=clock)


def test_backoff_doubles_from_the_fifth_wrong_pin_and_is_capped():
    assert [lock_seconds_for(n) for n in range(1, 5)] == [0, 0, 0, 0]
    assert [lock_seconds_for(n) for n in range(5, 10)] == [30, 60, 120, 240, 480]
    assert lock_seconds_for(12) == 3600 and lock_seconds_for(10_000) == MAX_LOCK_SECONDS


def test_lock_blocks_until_the_time_has_passed_on_the_backend_clock():
    clock = Clock()
    lim = _limiter(None, clock)
    for _ in range(4):
        assert lim.record_failure() == 0
    assert lim.record_failure() == 30
    assert lim.wait_seconds() == 30
    clock.t += 29.5
    assert lim.wait_seconds() == 1
    clock.t += 1
    assert lim.wait_seconds() == 0
    # The next wrong PIN doubles the lock instead of starting over.
    assert lim.record_failure() == 60


def test_success_resets_the_count():
    lim = _limiter(None, Clock())
    for _ in range(4):
        lim.record_failure()
    lim.record_success()
    assert lim.failures == 0 and lim.wait_seconds() == 0
    assert lim.record_failure() == 0


def test_restart_cannot_skip_the_lock(tmp_path: Path):
    path = tmp_path / ATTEMPTS_FILENAME
    clock = Clock()
    lim = _limiter(path, clock)
    for _ in range(6):
        lim.record_failure()  # 6th wrong PIN: 60 s
    clock.t += 20
    lim.close()  # app stops with 40 s left

    # A new run with a completely different clock (as after a reboot or a changed system time).
    restarted = _limiter(path, Clock(start=5.0))
    assert restarted.failures == 6
    assert restarted.wait_seconds() == 40


def test_record_is_encrypted_and_never_holds_a_date(tmp_path: Path):
    path = tmp_path / ATTEMPTS_FILENAME
    lim = _limiter(path, Clock())
    for _ in range(5):
        lim.record_failure()
    raw = path.read_bytes()
    assert secrets_store.is_encrypted_bytes(raw)
    data = json.loads(secrets_store.decrypt_bytes(raw, secrets_store.get_file_key(key_name_for(path))))
    assert data == {"v": 1, "failures": 5, "remaining": 30}


def _locked_record(tmp_path: Path) -> Path:
    path = tmp_path / ATTEMPTS_FILENAME
    lim = _limiter(path, Clock())
    for _ in range(5):
        lim.record_failure()
    lim.close()
    return path


def test_edited_record_locks_for_the_full_hour(tmp_path: Path):
    path = _locked_record(tmp_path)
    raw = bytearray(path.read_bytes())
    raw[-1] ^= 0x01  # flip one bit of the ciphertext
    path.write_bytes(bytes(raw))

    lim = _limiter(path, Clock())
    assert lim.tampered is True
    assert lim.wait_seconds() == int(MAX_LOCK_SECONDS)


def test_deleted_record_locks_for_the_full_hour(tmp_path: Path):
    path = _locked_record(tmp_path)
    path.unlink()

    lim = _limiter(path, Clock())
    assert lim.tampered is True
    assert lim.wait_seconds() == int(MAX_LOCK_SECONDS)


def test_plain_text_record_is_refused_once_the_key_exists(tmp_path: Path):
    path = _locked_record(tmp_path)
    path.write_text(json.dumps({"v": 1, "failures": 0, "remaining": 0}))

    lim = _limiter(path, Clock())
    assert lim.tampered is True
    assert lim.wait_seconds() == int(MAX_LOCK_SECONDS)


def test_first_start_is_not_treated_as_tampering(tmp_path: Path):
    lim = _limiter(tmp_path / ATTEMPTS_FILENAME, Clock())
    assert lim.tampered is False and lim.wait_seconds() == 0


def test_lock_that_ran_out_is_not_served_again_after_restart(tmp_path: Path):
    path = tmp_path / ATTEMPTS_FILENAME
    clock = Clock()
    lim = _limiter(path, clock)
    for _ in range(5):
        lim.record_failure()
    clock.t += 31
    lim.close()  # lock already over: the record keeps 0 s to serve

    assert _limiter(path, Clock()).wait_seconds() == 0


@pytest.mark.parametrize("bad", [{"v": 1, "failures": -1, "remaining": 0}, {"v": 1, "failures": 3, "remaining": 99999}])
def test_out_of_range_values_count_as_tampering(tmp_path: Path, bad: dict):
    path = tmp_path / ATTEMPTS_FILENAME
    key = secrets_store.get_or_create_file_key(ATTEMPTS_KEY_NAME)
    path.write_bytes(secrets_store.encrypt_bytes(json.dumps(bad).encode(), key))

    lim = _limiter(path, Clock())
    assert lim.tampered is True


def test_session_lock_survives_a_restart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import access_layer.app.session as session_mod
    from test_app import ALICE, _FakeAppBridge, _FakeTagged, _make_rpc, _send_plan, _send_policy
    from access_layer.app import AppSession

    clock = [100.0]
    monkeypatch.setattr(session_mod.time, "monotonic", lambda: clock[0])

    def _session() -> AppSession:
        return AppSession(
            bridge=_FakeAppBridge([]),
            tagger=lambda text, book: _FakeTagged(text="x", entries=[]),
            planner=lambda tagged, book, llm, choose: _send_plan(tagged.entries),
            llm=lambda msgs: "",
            rpc=_make_rpc({}),
            address_book={"Alice": ALICE},
            policy=_send_policy(),
            env_path=str(tmp_path / ".env"),
        )

    first = _session()
    first.apply_pin_auth({"mode": "setup", "pin": "123456"})
    for i in range(5):
        first.apply_pin_auth({"mode": "existing", "pin": f"00000{i}"})
    first.stop()

    second = _session()  # restarting the app does not clear the lock
    ok, msg, _ = second.apply_pin_auth({"mode": "existing", "pin": "123456"})
    assert ok is False and "try again in 30s" in msg.lower()

    # Reset Password shares the same lock.
    ok_c, msg_c, _ = second.apply_pin_auth({"mode": "change", "old_pin": "123456", "new_pin": "654321"})
    assert ok_c is False and "too many incorrect attempts" in msg_c.lower()


def test_fresh_clone_keeps_the_count_but_is_not_locked_for_small_counts(tmp_path: Path):
    # The count is one per computer (R2-C-4): a copied or fresh folder does not reset it.
    first = tmp_path / "checkout_a" / ATTEMPTS_FILENAME
    first.parent.mkdir()
    lim = _limiter(first, Clock())
    lim.record_failure()
    lim.close()

    second = tmp_path / "checkout_b" / ATTEMPTS_FILENAME
    second.parent.mkdir()
    fresh = _limiter(second, Clock())
    assert fresh.tampered is False and fresh.wait_seconds() == 0 and fresh.failures == 1


def test_copied_folder_cannot_reset_a_lock(tmp_path: Path):
    (tmp_path / "a").mkdir()
    path = _locked_record(tmp_path / "a")
    copy = tmp_path / "b" / ATTEMPTS_FILENAME
    copy.parent.mkdir()
    copy.write_bytes(path.read_bytes())
    assert _limiter(copy, Clock()).wait_seconds() > 0
    path.unlink()  # a checkout with no record at all
    assert _limiter(tmp_path / "c" / ATTEMPTS_FILENAME, Clock()).tampered is True


def test_older_record_put_back_over_a_newer_one_locks(tmp_path: Path):
    path = tmp_path / ATTEMPTS_FILENAME
    lim = _limiter(path, Clock())
    for _ in range(2):
        lim.record_failure()
    old = path.read_bytes()
    for _ in range(5):
        lim.record_failure()
    lim.close()
    path.write_bytes(old)  # back to 2 failures
    restored = _limiter(path, Clock())
    assert restored.failures >= 7 and restored.wait_seconds() > 0


def test_deleting_this_folders_record_still_counts_as_tampering(tmp_path: Path):
    path = _locked_record(tmp_path)
    path.unlink()
    assert _limiter(path, Clock()).tampered is True


def test_record_from_the_old_shared_key_is_read_and_moved_to_the_folder_key(tmp_path: Path):
    path = tmp_path / ATTEMPTS_FILENAME
    legacy = secrets_store.get_or_create_file_key(ATTEMPTS_KEY_NAME)
    path.write_bytes(secrets_store.encrypt_bytes(json.dumps({"v": 1, "failures": 5, "remaining": 30}).encode(), legacy))

    lim = _limiter(path, Clock())
    assert lim.tampered is False and lim.failures == 5 and lim.wait_seconds() == 30
    data = json.loads(secrets_store.decrypt_bytes(path.read_bytes(), secrets_store.get_file_key(key_name_for(path))))
    assert data["failures"] == 5


def test_record_whose_key_is_gone_is_locked(tmp_path: Path):
    # The keystore returned nothing for the key, but a record exists: not a fresh start (R2-C-4).
    path = _locked_record(tmp_path)
    secrets_store.delete(key_name_for(path))
    secrets_store.delete("KIBO_PIN_ATTEMPTS_FAILURES")
    lim = _limiter(path, Clock())
    assert lim.tampered is True and lim.wait_seconds() == int(MAX_LOCK_SECONDS)


def test_record_from_the_older_per_folder_key_is_still_read(tmp_path: Path):
    from access_layer.app.pin_attempts import _folder_key_name

    path = tmp_path / ATTEMPTS_FILENAME
    old_key = secrets_store.get_or_create_file_key(_folder_key_name(path))
    path.write_bytes(secrets_store.encrypt_bytes(json.dumps({"v": 1, "failures": 5, "remaining": 30}).encode(), old_key))
    lim = _limiter(path, Clock())
    assert lim.tampered is False and lim.failures == 5 and lim.wait_seconds() == 30
