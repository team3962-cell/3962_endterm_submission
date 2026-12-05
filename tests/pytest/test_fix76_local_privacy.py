"""Regression tests for FIX76: secret scanner (G-2), amount masking (E-3),
run record scrubbing & atomic 0600 save (G-1), and atomic .env write (C-4).
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
from typing import Any

import pytest

from access_layer.app import secrets_store
from access_layer.app.run_record import (
    RunTracking,
    build_and_scrub_run_record,
    finalize_and_save_run_record,
    save_run_record,
)
from access_layer.app.session import AppSession, _scrub
from access_layer.bridge import BridgePrompt
from access_layer.dag import DictEntry
from access_layer.front import tag_request
from access_layer.screening import secret_scanner

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
ALICE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
BOB = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"
CAROL = "0x90F79bf6EB2c4f870365E785982E1f101E93b906"


# --------------------------------------------------------------------------- #
# G-2: secret_scanner API keys, space-split hex keys, and session._scrub
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("label", "token"),
    [
        ("openrouter", "sk-or-v1-0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"),
        ("openai_proj", "sk-proj-0123456789abcdef0123456789abcdef0123456789abcdef"),
        ("anthropic", "sk-ant-api03-0123456789abcdef0123456789abcdef0123456789abcdef"),
        ("generic_sk", "sk-fakeKeyValue1234567890abcdef1234567890"),
        ("tavily", "tvly-dev-0123456789abcdef0123456789abcdef"),
    ],
)
def test_g2_secret_scanner_redacts_api_keys_whole_token(label: str, token: str) -> None:
    text = f"MY_KEY={token} please keep quiet"
    res = secret_scanner.scan_and_redact(text, "[REDACTED:{kind}]")
    assert res.found, f"expected {label} key to be detected"
    assert token not in res.clean_text
    # Ensure the prefix itself is not left behind (e.g. 'sk-or-v1-[REDACTED:...]')
    prefix = token.split("-")[0] + "-"
    assert prefix not in res.clean_text
    assert "[REDACTED:api_key]" in res.clean_text


@pytest.mark.parametrize(
    "spaced_key",
    [
        "0xac0974be c39a17e3 6ba4a6b4 d238ff94 4bacb478 cbed5efc ae784d7b f4f2ff80",
        "ac0974be\tc39a17e3\t6ba4a6b4\td238ff94\t4bacb478\tcbed5efc\tae784d7b\tf4f2ff80",
        "add ac0974be c39a17e3 6ba4a6b4 d238ff94 4bacb478 cbed5efc ae784d7b f4f2ff80",
    ],
)
def test_g2_secret_scanner_redacts_spaced_hex_private_key(spaced_key: str) -> None:
    res = secret_scanner.scan_and_redact(f"backup: {spaced_key}", "[REDACTED:{kind}]")
    assert res.found
    assert "ac0974be" not in res.clean_text
    assert "f4f2ff80" not in res.clean_text
    assert "[REDACTED:hex_private_key]" in res.clean_text


def test_g2_secret_scanner_low_entropy_spaced_hex_not_flagged() -> None:
    # Low-entropy repeated hex words should not trigger false positives.
    benign = "0000 0000 0000 0000 0000 0000 0000 0000 0000 0000 0000 0000 0000 0000 0000 0000"
    res = secret_scanner.scan_and_redact(benign, "[REDACTED:{kind}]")
    assert not res.found


def test_g2_session_scrub_runs_secret_scanner() -> None:
    fake_tavily = "tvly-dev-0123456789abcdef0123456789abcdef"
    fake_openai = "sk-proj-0123456789abcdef0123456789abcdef0123456789abcdef"
    fake_hex = "0xac0974be c39a17e3 6ba4a6b4 d238ff94 4bacb478 cbed5efc ae784d7b f4f2ff80"
    out = _scrub(f"err: {fake_tavily} and {fake_openai} and {fake_hex}", ())
    assert fake_tavily not in out
    assert fake_openai not in out
    assert "ac0974be" not in out
    assert "[REDACTED:api_key]" in out
    assert "[REDACTED:hex_private_key]" in out


# --------------------------------------------------------------------------- #
# E-3: tagger masks decimal-comma, k/m, fiat, and leftover digit tokens
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("request_text", "leaked_tokens"),
    [
        ("Send 0,05 ETH to Alice", ["0,05"]),
        ("Send 1,5 ETH to Bob", ["1,5"]),
        ("Send 2.500,75 USDC to Bob", ["2.500,75"]),
        ("Send 5k USDC to Alice", ["5k"]),
        ("Send 1.2m USDC to Bob", ["1.2m"]),
        ("Send 3 ETH (about $9,800) to Alice", ["$9,800", "9,800"]),
        ("Send 0.1 ETH to Alice tomorrow at 9pm", ["9pm"]),
        ("Pay Alice 20 USDC for the invoice due 2026-12-14", ["2026-12-14"]),
        ("Send 50 USDC to Bob, rent for flat 4B, Koramangala", ["4B"]),
    ],
)
def test_e3_tagger_masks_all_variant_amounts_and_digit_tokens(
    request_text: str, leaked_tokens: list[str]
) -> None:
    book = {"Alice": ALICE, "Bob": BOB}
    tagged = tag_request(request_text, book)
    user_block = tagged.text.split("\n", 1)[0]
    for tok in leaked_tokens:
        assert tok not in user_block, f"{tok!r} leaked in {user_block!r}"
    # No bare digits outside placeholder tags in <user>...</user>
    stripped = re.sub(r"<[a-z_]+_\d+>", "", user_block)
    assert re.search(r"\d", stripped) is None, f"digit left in {user_block!r}"


def test_e3_decimal_comma_not_silently_converted_to_integer() -> None:
    """'0,05' must never be normalized to '005' (= 5 ETH)."""
    tagged = tag_request("Send 0,05 ETH to Alice", {"Alice": ALICE})
    by_ph = {e.placeholder: e.value for e in tagged.entries}
    assert "<amount_1>" in by_ph
    assert by_ph["<amount_1>"] == "0,05"


def test_e3_standard_amounts_and_doc_numbers_keep_current_behaviour() -> None:
    tagged = tag_request("Send 2 USDC to Alice and check 1,500 ETH.", {"Alice": ALICE})
    by_ph = {e.placeholder: e.value for e in tagged.entries}
    assert by_ph["<amount_1>"] == "2"
    assert by_ph["<currency_1>"] == "USDC"
    assert by_ph["<amount_2>"] == "1500"
    assert by_ph["<currency_2>"] == "ETH"

    tagged_doc = tag_request("Pay Document 1.", {"Alice": ALICE})
    assert "Document 1" in tagged_doc.text


# --------------------------------------------------------------------------- #
# G-1: run record scrubs user account and all contacts; atomic 0600 save
# --------------------------------------------------------------------------- #


def test_g1_run_record_scrubs_user_account_and_unmentioned_contacts() -> None:
    book = {"Alice": ALICE, "Bob": BOB, "Carol": CAROL}
    rec = build_and_scrub_run_record(
        run_id="r-g1",
        started_at=datetime.now(timezone.utc),
        duration_ms=12.3,
        request_text="send 0.01 ETH to Alice",
        outcome="signed",
        dict_entries=[
            DictEntry(placeholder="<amount_1>", value="0.01", origins={"user"}),
            DictEntry(placeholder="<currency_1>", value="ETH", origins={"user"}),
            DictEntry(placeholder="<name_1>", value="Alice", origins={"user"}),
        ],
        address_book=book,
        account=ACCOUNT,
        signed=[
            {
                "step": "n1",
                "decoded": {
                    "from": ACCOUNT,
                    "to": ALICE,
                    "amount": "0.01",
                },
            }
        ],
        reader_inputs=[
            f"Invoice mentions unmentioned contact {BOB} and lowercase {CAROL.lower()} and sender {ACCOUNT.lower()}"
        ],
        logs=[f"checked balance for {ACCOUNT} and saw {BOB}"],
    )
    blob = json.dumps(rec)
    for addr in (ACCOUNT, ALICE, BOB, CAROL):
        assert addr not in blob
        assert addr.lower() not in blob.lower()
    assert rec["signed"][0]["decoded"]["from"] == "<your_account>"
    assert "<your_account>" in blob


def test_g1_finalize_uses_prompt_account_by_default(tmp_path: Path) -> None:
    class _StubRecorder:
        def to_dict(self) -> dict[str, Any]:
            return {"records": [], "local_model_calls": 0}

    prompt = BridgePrompt(id="p1", text="send 0.01 ETH to Alice", account=ACCOUNT, chain_id=31337)
    tracking = RunTracking(run_id="r-fin", prompt=prompt, recorder=_StubRecorder())
    tracking.signed.append({"step": "n1", "decoded": {"from": ACCOUNT, "to": ALICE}})
    rec = finalize_and_save_run_record(
        tracking,
        address_book={"Alice": ALICE, "Bob": BOB},
        secret_values=(),
        run_record_dir=str(tmp_path),
    )
    blob = json.dumps(rec)
    assert ACCOUNT not in blob
    assert ACCOUNT.lower() not in blob.lower()
    assert "<your_account>" in blob
    saved = tmp_path / "r-fin.json"
    assert saved.is_file()
    assert ACCOUNT not in saved.read_text(encoding="utf-8")


def test_g1_save_run_record_uses_atomic_write_and_mode_0600(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[Path, bytes]] = []
    orig = secrets_store._atomic_write_bytes

    def spy(path: Path, data: bytes) -> None:
        calls.append((path, data))
        orig(path, data)

    monkeypatch.setattr(secrets_store, "_atomic_write_bytes", spy)
    out_path = save_run_record({"id": "r-atomic", "ok": True}, tmp_path)
    assert out_path == tmp_path / "r-atomic.json"
    assert len(calls) == 1
    assert calls[0][0] == out_path
    assert json.loads(out_path.read_text(encoding="utf-8")) == {"id": "r-atomic", "ok": True}
    if os.name != "nt":
        assert stat.S_IMODE(out_path.stat().st_mode) == 0o600


# --------------------------------------------------------------------------- #
# C-4: _write_env_secret uses atomic write with 0600 from creation
# --------------------------------------------------------------------------- #


def test_c4_write_env_secret_uses_atomic_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[Path, bytes]] = []
    orig = secrets_store._atomic_write_bytes

    def spy(path: Path, data: bytes) -> None:
        calls.append((path, data))
        orig(path, data)

    monkeypatch.setattr(secrets_store, "_atomic_write_bytes", spy)
    env_file = tmp_path / ".env"
    sess = object.__new__(AppSession)
    sess._env_path = env_file
    sess._write_env_secret("FAKE_API_KEY", "fake-secret-value-12345")

    assert len(calls) == 1
    assert calls[0][0] == env_file
    assert env_file.is_file()
    content = env_file.read_text(encoding="utf-8")
    assert 'FAKE_API_KEY="fake-secret-value-12345"' in content
    if os.name != "nt":
        assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
