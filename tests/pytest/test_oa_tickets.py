"""Stdlib Privacy Pass ticket-code redemption (replaces oa-sdk's privacypass_py path)."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Any, Optional

import pytest
from Crypto.Hash import SHA384
from Crypto.PublicKey import RSA
from Crypto.Signature import pss

from access_layer.app import oa_tickets as ot

REPO_ROOT = (Path(__file__).resolve().parents[2] / "source")

# Live issuer key from GET https://org.openanonymity.ai/api/ticket/issue/public-key (29 Nov 2026).
LIVE_PUBLIC_KEY = (
    "MIIBUjA9BgkqhkiG9w0BAQowMKANMAsGCWCGSAFlAwQCAqEaMBgGCSqGSIb3DQEBCDALBglghkgBZQMEAgKiAwIBMAOCAQ8A"
    "MIIBCgKCAQEAxyREi9FQlBwLy5jDjudbo6dUko2dupbh5OSiZ48A2QoPyvqbiuRXFq1gjySlvKcb2SyHd65TRhnJ3ky4raTn"
    "RxVmNjlAz1u9F9l3ISQZBUwhZl4AWvAmce6ALsii3ga8ALj5fs4nGc1wlwqJKbgM-n8T4qQZei-0M64XgtER5brSmes4aWpq"
    "XQBB3cg45klLGEXn0uEMT2bt8Y6hvr430Ihh1WWak3CfLEHwGKMch_E1O8HD6F11uo5hNd25VXpOs3b5sCkDv62SiPSWqya4"
    "8BE-b34vwfYNPACVQBCFQjlvdsm-PJWGYWMHoyNqbqnS7bELXnLm73fksv5jN6gJJwIDAQAB"
)
LIVE_KEY_ID = "9886af4a2bd4ac779dea97de79e830ee86ec203ec9523b12e7565de60a45f5fe"

CODE_3 = "abcdEFGHijklMNOPqrst0003"  # last four hex digits: 3 tickets


@pytest.fixture(scope="module")
def rsa_key() -> RSA.RsaKey:
    return RSA.generate(2048)


def _pub_b64(key: RSA.RsaKey) -> str:
    return base64.urlsafe_b64encode(key.publickey().export_key(format="DER")).decode()


class FakeIssuer:
    """Plays org.openanonymity.ai: publishes a key and blind-signs TokenRequests."""

    def __init__(self, key: RSA.RsaKey, *, fail_post: Optional[tuple[int, Any]] = None) -> None:
        self.key = key
        self.pub = _pub_b64(key)
        self.key_id = hashlib.sha256(base64.urlsafe_b64decode(self.pub)).hexdigest()
        self.fail_post = fail_post
        self.posts: list[dict[str, Any]] = []
        self.crash_after_sign = False

    def __call__(self, method: str, url: str, body: Optional[dict[str, Any]], timeout: float) -> tuple[int, Any]:
        if method == "GET" and url.endswith("/api/ticket/issue/public-key"):
            return 200, {"public_key": self.pub, "key_id": self.key_id, "algorithm": "RSA-PSS", "can_issue": True}
        assert method == "POST" and url.endswith("/api/alpha-register")
        assert body is not None
        self.posts.append(body)
        if self.fail_post:
            return self.fail_post
        if body.get("expected_key_id") != self.key_id:
            return 422, {"detail": "key mismatch"}
        signed = []
        for index, b64 in body["blinded_requests"]:
            req = ot.b64url_decode(b64)
            assert len(req) == 2 + 1 + 256
            assert req[:2] == b"\x00\x02"
            assert req[2] == bytes.fromhex(self.key_id)[-1]
            z = int.from_bytes(req[3:], "big")
            sig = pow(z, self.key.d, self.key.n).to_bytes(256, "big")
            signed.append([index, ot.b64url_encode(sig)])
        if self.crash_after_sign:
            self.crash_after_sign = False
            raise ot.TicketRedeemError("unreachable", "connection reset after server signed")
        return 200, {"signed_responses": signed, "key_id": self.key_id, "expires_at": "2027-11-29T00:00:00Z"}


def test_parses_live_rsassa_pss_issuer_key() -> None:
    key = ot.parse_issuer_public_key(LIVE_PUBLIC_KEY)
    assert key.key_id_hex == LIVE_KEY_ID
    assert key.e == 65537
    assert key.n.bit_length() == 2048


def test_parses_rsa_encryption_spki(rsa_key: RSA.RsaKey) -> None:
    key = ot.parse_issuer_public_key(_pub_b64(rsa_key))
    assert (key.n, key.e) == (rsa_key.n, rsa_key.e)


def test_token_challenge_matches_rfc9578_layout() -> None:
    ch = ot.token_challenge("x")
    assert ch == b"\x00\x02" + b"\x00\x01" + b"x" + b"\x00" + b"\x00\x00"


def test_blind_sign_finalize_verifies_with_independent_pss(rsa_key: RSA.RsaKey) -> None:
    key = ot.parse_issuer_public_key(_pub_b64(rsa_key))
    req, state = ot.create_token_request(key, ot.token_challenge())
    z = int.from_bytes(req[3:], "big")
    blind_sig = pow(z, rsa_key.d, rsa_key.n).to_bytes(256, "big")
    token = ot.finalize_token(key, state, blind_sig)

    assert len(token) == 2 + 32 + 32 + 32 + 256
    assert token[:2] == b"\x00\x02"
    assert token[34:66] == hashlib.sha256(ot.token_challenge()).digest()
    assert token[66:98] == key.key_id
    # pycryptodome's RSASSA-PSS (SHA-384, MGF1-SHA-384, salt 48) accepts the unblinded signature.
    pss.new(rsa_key.publickey(), salt_bytes=48).verify(SHA384.new(token[:98]), token[98:])


def test_finalize_rejects_a_bad_signature(rsa_key: RSA.RsaKey) -> None:
    key = ot.parse_issuer_public_key(_pub_b64(rsa_key))
    _, state = ot.create_token_request(key, ot.token_challenge())
    with pytest.raises(ValueError, match="does not verify"):
        ot.finalize_token(key, state, (12345).to_bytes(256, "big"))


def test_blinded_request_is_unlinkable_to_the_token(rsa_key: RSA.RsaKey) -> None:
    key = ot.parse_issuer_public_key(_pub_b64(rsa_key))
    a, sa = ot.create_token_request(key, ot.token_challenge())
    b, sb = ot.create_token_request(key, ot.token_challenge())
    assert a != b and sa.token_input != sb.token_input
    assert sa.token_input[2:34] not in a  # nonce never leaves in clear


@pytest.mark.parametrize(
    "raw",
    [CODE_3, "abcd-EFGH-ijkl-MNOP-qrst-0003", f"https://chat.openanonymity.ai/?tickets={CODE_3}"],
)
def test_normalize_ticket_code(raw: str) -> None:
    assert ot.normalize_ticket_code(raw) == CODE_3
    assert ot.ticket_count_for_code(CODE_3) == 3


@pytest.mark.parametrize("raw", ["", "short", "abcdEFGHijklMNOPqrst0000", "abcdEFGHijklMNOPqrstzzzz"])
def test_normalize_ticket_code_rejects_bad_codes(raw: str) -> None:
    with pytest.raises(ot.TicketRedeemError):
        ot.normalize_ticket_code(raw)


def test_redeem_end_to_end_writes_oa_sdk_ticket_file(tmp_path: Path, rsa_key: RSA.RsaKey) -> None:
    issuer = FakeIssuer(rsa_key)
    out = tmp_path / "tickets.json"
    result = ot.redeem_ticket_code(CODE_3, out, http=issuer)

    assert result.tickets_issued == 3 and result.tickets_added == 3
    (body,) = issuer.posts
    assert set(body) == {"credential", "blinded_requests", "expected_key_id"}
    assert body["credential"] == CODE_3
    assert body["expected_key_id"] == issuer.key_id
    assert [i for i, _ in body["blinded_requests"]] == [0, 1, 2]
    assert all(len(s) == 348 and s.endswith("=") for _, s in body["blinded_requests"])

    from access_layer.app import secrets_store

    payload = secrets_store.read_encrypted_json(out)
    active = payload["data"]["tickets"]["active"]
    assert len(active) == 3 and payload["data"]["tickets"]["archived"] == []
    for t in active:
        token = ot.b64url_decode(t["finalized_ticket"])
        pss.new(rsa_key.publickey(), salt_bytes=48).verify(SHA384.new(token[:98]), token[98:])
        assert t["status"] == "active"
    if os.name == "posix":  # Windows has no owner-only mode bits; S_IMODE reads 0o666 there
        assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert not ot.pending_path_for(out).exists()


def test_redeem_appends_and_dedupes(tmp_path: Path, rsa_key: RSA.RsaKey) -> None:
    out = tmp_path / "tickets.json"
    out.write_text(json.dumps({"data": {"tickets": {"active": [{"finalized_ticket": "old"}], "archived": []}}}))
    ot.redeem_ticket_code(CODE_3, out, http=FakeIssuer(rsa_key))
    from access_layer.app import secrets_store

    assert len(secrets_store.read_encrypted_json(out)["data"]["tickets"]["active"]) == 4


def test_crash_after_server_signs_resumes_without_reusing_the_code(tmp_path: Path, rsa_key: RSA.RsaKey) -> None:
    issuer = FakeIssuer(rsa_key)
    issuer.crash_after_sign = True
    out = tmp_path / "tickets.json"
    with pytest.raises(ot.TicketRedeemError):
        ot.redeem_ticket_code(CODE_3, out, http=issuer)
    pending = ot.pending_path_for(out)
    assert pending.exists()
    if os.name == "posix":  # Windows has no owner-only mode bits; S_IMODE reads 0o666 there
        assert stat.S_IMODE(pending.stat().st_mode) == 0o600

    result = ot.redeem_ticket_code(CODE_3, out, http=issuer)
    assert result.resumed and result.tickets_issued == 3
    # The retry resent the very same blinded requests, so the server sees one redemption.
    assert issuer.posts[0] == issuer.posts[1]
    assert not pending.exists()


def test_used_code_clears_pending_and_reports(tmp_path: Path, rsa_key: RSA.RsaKey) -> None:
    out = tmp_path / "tickets.json"
    issuer = FakeIssuer(rsa_key, fail_post=(400, {"detail": "Code already redeemed"}))
    with pytest.raises(ot.TicketRedeemError, match="already redeemed"):
        ot.redeem_ticket_code(CODE_3, out, http=issuer)
    assert not ot.pending_path_for(out).exists()
    assert not out.exists()


def test_transient_failure_keeps_pending(tmp_path: Path, rsa_key: RSA.RsaKey) -> None:
    out = tmp_path / "tickets.json"
    issuer = FakeIssuer(rsa_key, fail_post=(503, {"detail": "Failed to issue tickets"}))
    with pytest.raises(ot.TicketRedeemError, match="503"):
        ot.redeem_ticket_code(CODE_3, out, http=issuer)
    assert ot.pending_path_for(out).exists()


def test_pending_for_another_code_blocks(tmp_path: Path, rsa_key: RSA.RsaKey) -> None:
    out = tmp_path / "tickets.json"
    ot.pending_path_for(out).write_text(json.dumps({"code": "zzzzEFGHijklMNOPqrst0001"}))
    with pytest.raises(ot.TicketRedeemError) as exc:
        ot.redeem_ticket_code(CODE_3, out, http=FakeIssuer(rsa_key))
    assert exc.value.code == "pending_other_code"


def test_issuer_key_id_mismatch_is_refused(tmp_path: Path, rsa_key: RSA.RsaKey) -> None:
    issuer = FakeIssuer(rsa_key)
    issuer.key_id = "00" * 32
    with pytest.raises(ot.TicketRedeemError) as exc:
        ot.redeem_ticket_code(CODE_3, tmp_path / "t.json", http=issuer)
    assert exc.value.code == "issuer_key"
    assert issuer.posts == []


def test_tickets_file_secrets_are_picked_up_for_redaction(tmp_path: Path, rsa_key: RSA.RsaKey) -> None:
    from access_layer.app.session import _extract_ticket_secrets_from_file

    out = tmp_path / "tickets.json"
    ot.redeem_ticket_code(CODE_3, out, http=FakeIssuer(rsa_key))
    found = set(_extract_ticket_secrets_from_file(out))
    from access_layer.app import secrets_store

    for t in secrets_store.read_encrypted_json(out)["data"]["tickets"]["active"]:
        assert t["finalized_ticket"] in found


def test_module_never_imports_privacypass() -> None:
    src = (REPO_ROOT / "src" / "access_layer" / "app" / "oa_tickets.py").read_text(encoding="utf-8")
    code_lines = [ln for ln in src.splitlines() if ln.lstrip().startswith(("import ", "from "))]
    assert not any("privacypass" in ln or "oa_sdk" in ln for ln in code_lines)


def test_no_requirements_file_pulls_privacypass_py_or_oa_sdk() -> None:
    for req in REPO_ROOT.glob("requirements*.txt"):
        for ln in req.read_text(encoding="utf-8").splitlines():
            line = ln.split("#")[0].strip().lower()
            assert "privacypass" not in line, req
            assert "blind-signatures" not in line, req
            assert "oa-sdk" not in line, req


# ---------------------------------------------------------------------------
# Key lease (/api/request_key)
# ---------------------------------------------------------------------------


def _ticket_file(tmp_path: Path, tokens: list[str]) -> Path:
    p = tmp_path / "tickets.json"
    p.write_text(json.dumps({"data": {"tickets": {
        "active": [{"finalized_ticket": t, "status": "active"} for t in tokens], "archived": []}}}))
    return p


class FakeStation:
    def __init__(self, replies: list[tuple[int, Any]]) -> None:
        self.replies = list(replies)
        self.headers: list[str] = []

    def __call__(self, method: str, url: str, body: Optional[dict[str, Any]], timeout: float) -> tuple[int, Any]:
        assert method == "POST" and url == "https://org.openanonymity.ai/api/request_key"
        assert body is not None
        self.headers.append(body["__headers__"]["Authorization"])
        return self.replies.pop(0)


def _state(p: Path) -> tuple[list[str], list[tuple[str, str]]]:
    from access_layer.app import secrets_store

    t = secrets_store.read_encrypted_json(p)["data"]["tickets"]
    return [x["finalized_ticket"] for x in t["active"]], [(x["finalized_ticket"], x["status"]) for x in t["archived"]]


def test_lease_spends_one_ticket_and_archives_it(tmp_path: Path) -> None:
    p = _ticket_file(tmp_path, ["T1", "T2"])
    station = FakeStation([(200, {"key": "sk-or-xyz", "expires_at_unix": 1795028400, "station_id": "s1"})])
    lease = ot.request_unlinkable_key(p, http=station)
    assert lease["key"] == "sk-or-xyz"
    assert station.headers == ["InferenceTicket token=T1"]
    assert _state(p) == (["T2"], [("T1", "consumed")])
    assert ot.count_active_tickets(p) == 1


def test_lease_with_several_tickets_uses_tokens_header(tmp_path: Path) -> None:
    p = _ticket_file(tmp_path, ["T1", "T2", "T3"])
    station = FakeStation([(200, {"key": "k"})])
    ot.request_unlinkable_key(p, ticket_count=3, http=station)
    assert station.headers == ["InferenceTicket tokens=T1,T2,T3"]


def test_lease_skips_a_spent_ticket(tmp_path: Path) -> None:
    p = _ticket_file(tmp_path, ["T1", "T2"])
    station = FakeStation([(401, {"detail": "Ticket already spent"}), (200, {"key": "k2"})])
    assert ot.request_unlinkable_key(p, http=station)["key"] == "k2"
    assert _state(p) == ([], [("T1", "used"), ("T2", "consumed")])


def test_lease_retires_tickets_of_an_invalidated_issuer_key(tmp_path: Path) -> None:
    old = ot.b64url_encode(b"\x00\x02" + bytes(64) + b"\x11" * 32 + bytes(256))
    new = ot.b64url_encode(b"\x00\x02" + bytes(64) + b"\x22" * 32 + bytes(256))
    old2 = ot.b64url_encode(b"\x00\x02" + b"\x01" * 64 + b"\x11" * 32 + bytes(256))
    p = _ticket_file(tmp_path, [old, old2, new])
    station = FakeStation([
        (401, {"error_code": "TICKET_KEY_INVALIDATED", "invalidated_key_id": "11" * 32,
               "message": "Ticket signing key has already been invalidated"}),
        (200, {"key": "k"}),
    ])
    ot.request_unlinkable_key(p, http=station)
    active, archived = _state(p)
    assert active == []
    assert station.headers[1] == f"InferenceTicket token={new}"
    assert sorted(s for _, s in archived) == ["consumed", "invalidated", "invalidated"]


def test_lease_exhausted(tmp_path: Path) -> None:
    p = _ticket_file(tmp_path, [])
    with pytest.raises(ot.TicketRedeemError) as exc:
        ot.request_unlinkable_key(p, http=FakeStation([]))
    assert exc.value.code == "tickets_exhausted"


def test_lease_server_error_keeps_tickets(tmp_path: Path) -> None:
    p = _ticket_file(tmp_path, ["T1"])
    with pytest.raises(ot.TicketRedeemError) as exc:
        ot.request_unlinkable_key(p, http=FakeStation([(503, {"detail": "station down"})]))
    assert exc.value.code == "unreachable"
    assert _state(p) == (["T1"], [])


def test_model_ticket_cost() -> None:
    def prices(method: str, url: str, body: Any, timeout: float) -> tuple[int, Any]:
        assert url == "https://org.openanonymity.ai/chat/model-tickets"
        return 200, {"google/gemini-2.5-flash": 1, "google/gemini-2.5-pro": 3}

    assert ot.fetch_model_ticket_cost("google/gemini-2.5-pro", http=prices) == 3
    with pytest.raises(ot.TicketRedeemError) as exc:
        ot.fetch_model_ticket_cost("google/gemini-2.0-flash", http=prices)
    assert exc.value.code == "model_not_available"
    assert ot.fetch_model_ticket_cost("x", http=lambda *a: (503, None)) is None


def test_redeem_same_code_twice_is_idempotent_locally(tmp_path: Path, rsa_key: RSA.RsaKey) -> None:
    issuer = FakeIssuer(rsa_key)
    out = tmp_path / "tickets.json"
    code = "abcdefghij12345678900002"
    first = ot.redeem_ticket_code(code, out, http=issuer)
    assert first.tickets_added == 2
    assert first.already_redeemed is False
    assert len(issuer.posts) == 1

    # Re-submitting the same code (or share link) must not hit the server again (which would 409).
    second = ot.redeem_ticket_code(f"https://openanonymity.ai/?tickets={code}", out, http=issuer)
    assert second.already_redeemed is True
    assert second.tickets_added == 0
    assert len(issuer.posts) == 1
    assert ot.count_active_tickets(out) == 2
