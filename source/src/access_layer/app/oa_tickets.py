"""Redeem an Open Anonymity ticket code into a local tickets file, with the standard library only.

Why this exists: oa-sdk's ticket-code path (``oa_sdk.tickets.issuer``) imports ``privacypass_py``,
which Open Anonymity never published to PyPI. The ``privacypass-py`` name on PyPI is a malicious
package (GHSA-45w4-c62g-5g5v). Never install it, and never install ``oa-sdk[blind-signatures]``.

This module does the same job as the OA web app (oa-chat, MIT licence,
``chat/application/ticketCodeRedeemer.js`` and ``chat/services/privacyPass.js``):

1. ``GET  {org}/api/ticket/issue/public-key``  -> issuer RSA-PSS public key and its key id.
2. Blind one Privacy Pass token request per ticket (RFC 9578 token type 0x0002, blind RSA
   RSABSSA-SHA384-PSS-Deterministic from RFC 9474). The number of tickets is the last four hex
   digits of the code.
3. ``POST {org}/api/alpha-register`` with ``{"credential", "blinded_requests", "expected_key_id"}``.
4. Unblind each signature, check it against the issuer key, and write the finalized tickets in
   the file shape oa-sdk reads (``{"data": {"tickets": {"active": [...], "archived": [...]}}}``).

Spending tickets for a key (``/api/request_key``) still goes through ``oa.request_unlinkable_key``
in ``session.OaChatLlm``; that path is plain HTTP and never imports ``privacypass_py``.

The blinding secrets are written to ``<out>.pending.json`` before the code is sent. The code is
single use, so if the process dies after the server signs, running the same command again
finishes from that file instead of losing the tickets.

Command line::

    python -m access_layer.app.oa_tickets <code-or-share-link> --out .oa_tickets.json
"""
from __future__ import annotations

import argparse
import base64
import contextvars
import datetime as _dt
import functools
import hashlib
import json
import math
import os
import re
import secrets
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Optional, Sequence

from ..core import ModuleError
from ..net import transport
from . import secrets_store

DEFAULT_ORG_API_BASE = "https://org.openanonymity.ai"

_STATION_OBSERVER: contextvars.ContextVar[Optional[Callable[[str, str], None]]] = contextvars.ContextVar(
    "oa_tickets_station_observer", default=None
)


@contextmanager
def observe_station_calls(observer: Callable[[str, str], None]) -> Iterator[None]:
    """Install a per-context observer notified when the OA ticket station is contacted."""
    token = _STATION_OBSERVER.set(observer)
    try:
        yield
    finally:
        _STATION_OBSERVER.reset(token)


def notify_station_call(url: str, purpose: str) -> None:
    """Notify any active station observer of an outbound OA ticket station call."""
    observer = _STATION_OBSERVER.get()
    if observer is not None:
        observer(url, purpose)

TOKEN_TYPE = 0x0002  # RFC 9578 blind RSA, Nk = 256
NK = 256
SALT_LEN = 48  # RSABSSA-SHA384-PSS-*: sLen = hLen = 48
HASH_LEN = 48
NONCE_LEN = 32

# The OA web app uses this exact TokenChallenge (issuer name, empty redemption context, no origin
# info). The server does not check it, but its SHA-256 is inside every finalized ticket and is seen
# at redemption. Using the same bytes keeps our tickets indistinguishable from browser tickets, so
# they stay in the same anonymity set. Do not change it.
OA_CHALLENGE_ISSUER_NAME = (
    "if you found this, email hi@openanonymity.ai with code OA-BLIND-2026 -- we need you :D"
)

_OID_RSA_ENCRYPTION = "1.2.840.113549.1.1.1"
_OID_RSASSA_PSS = "1.2.840.113549.1.1.10"

# A common browser User-Agent: naming our app would mark our requests and shrink the
# anonymity set (C14, FIX51).
_USER_AGENT = transport.GENERIC_USER_AGENT  # the same one as every other request (FIX62)


class TicketRedeemError(Exception):
    """A redemption step failed. ``code`` is a short machine-readable reason."""

    def __init__(self, code: str, message: str, *, status: Optional[int] = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


# ---------------------------------------------------------------------------
# Encoding helpers
# ---------------------------------------------------------------------------


def b64url_encode(data: bytes) -> str:
    """Base64url with '=' padding kept, as the OA web app sends (``btoa`` then ``+/`` -> ``-_``)."""
    return base64.urlsafe_b64encode(data).decode("ascii")


def b64url_decode(value: str) -> bytes:
    s = value.strip().replace("+", "-").replace("/", "_").rstrip("=")
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _i2osp(x: int, length: int) -> bytes:
    return x.to_bytes(length, "big")


def _os2ip(b: bytes) -> int:
    return int.from_bytes(b, "big")


# ---------------------------------------------------------------------------
# Issuer public key (SubjectPublicKeyInfo, rsaEncryption or id-RSASSA-PSS)
# ---------------------------------------------------------------------------


def _der_read(buf: bytes, pos: int) -> tuple[int, bytes, int]:
    """Read one DER TLV at ``pos``. Returns (tag, value, next_pos)."""
    if pos + 2 > len(buf):
        raise ValueError("truncated DER")
    tag = buf[pos]
    length = buf[pos + 1]
    pos += 2
    if length & 0x80:
        n = length & 0x7F
        if n == 0 or n > 4 or pos + n > len(buf):
            raise ValueError("bad DER length")
        length = _os2ip(buf[pos : pos + n])
        pos += n
    end = pos + length
    if end > len(buf):
        raise ValueError("truncated DER value")
    return tag, buf[pos:end], end


def _der_oid(value: bytes) -> str:
    if not value:
        raise ValueError("empty OID")
    parts = [value[0] // 40, value[0] % 40]
    acc = 0
    for byte in value[1:]:
        acc = (acc << 7) | (byte & 0x7F)
        if not byte & 0x80:
            parts.append(acc)
            acc = 0
    return ".".join(str(p) for p in parts)


@dataclass(frozen=True)
class IssuerKey:
    n: int
    e: int
    spki_der: bytes
    key_id: bytes  # SHA-256 of the SPKI bytes exactly as the issuer published them

    @property
    def key_id_hex(self) -> str:
        return self.key_id.hex()

    @property
    def modulus_len(self) -> int:
        return (self.n.bit_length() + 7) // 8


def parse_issuer_public_key(public_key_b64: str) -> IssuerKey:
    """Parse the issuer key from ``/api/ticket/issue/public-key`` (base64url SPKI DER)."""
    der = b64url_decode(public_key_b64)
    tag, spki, end = _der_read(der, 0)
    if tag != 0x30 or end != len(der):
        raise ValueError("public key is not a single DER SEQUENCE")
    tag, alg, pos = _der_read(spki, 0)
    if tag != 0x30:
        raise ValueError("missing AlgorithmIdentifier")
    tag, oid_bytes, _ = _der_read(alg, 0)
    if tag != 0x06:
        raise ValueError("missing algorithm OID")
    oid = _der_oid(oid_bytes)
    if oid not in (_OID_RSA_ENCRYPTION, _OID_RSASSA_PSS):
        raise ValueError(f"unsupported key algorithm {oid}")
    tag, bitstr, _ = _der_read(spki, pos)
    if tag != 0x03 or not bitstr or bitstr[0] != 0:
        raise ValueError("missing subjectPublicKey BIT STRING")
    tag, rsakey, _ = _der_read(bitstr[1:], 0)
    if tag != 0x30:
        raise ValueError("RSAPublicKey is not a SEQUENCE")
    tag, n_bytes, p2 = _der_read(rsakey, 0)
    if tag != 0x02:
        raise ValueError("missing modulus")
    tag, e_bytes, _ = _der_read(rsakey, p2)
    if tag != 0x02:
        raise ValueError("missing exponent")
    key = IssuerKey(
        n=_os2ip(n_bytes),
        e=_os2ip(e_bytes),
        spki_der=der,
        key_id=hashlib.sha256(der).digest(),
    )
    if key.modulus_len != NK:
        raise ValueError(f"issuer modulus is {key.modulus_len} bytes; token type 0x0002 needs {NK}")
    if key.e < 3 or key.e % 2 == 0:
        raise ValueError("bad RSA public exponent")
    return key


# ---------------------------------------------------------------------------
# RFC 8017 EMSA-PSS with SHA-384 / MGF1-SHA-384, and RFC 9474 blind RSA
# ---------------------------------------------------------------------------


def _mgf1_sha384(seed: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        out += hashlib.sha384(seed + counter.to_bytes(4, "big")).digest()
        counter += 1
    return bytes(out[:length])


def emsa_pss_encode(message: bytes, em_bits: int, salt: bytes) -> bytes:
    em_len = (em_bits + 7) // 8
    m_hash = hashlib.sha384(message).digest()
    if em_len < HASH_LEN + len(salt) + 2:
        raise ValueError("encoding error")
    h = hashlib.sha384(b"\x00" * 8 + m_hash + salt).digest()
    ps = b"\x00" * (em_len - len(salt) - HASH_LEN - 2)
    db = ps + b"\x01" + salt
    mask = _mgf1_sha384(h, em_len - HASH_LEN - 1)
    masked = bytearray(a ^ b for a, b in zip(db, mask))
    masked[0] &= 0xFF >> (8 * em_len - em_bits)
    return bytes(masked) + h + b"\xbc"


def emsa_pss_verify(message: bytes, em: bytes, em_bits: int) -> bool:
    em_len = (em_bits + 7) // 8
    if len(em) != em_len or em_len < HASH_LEN + SALT_LEN + 2 or em[-1] != 0xBC:
        return False
    masked, h = em[: em_len - HASH_LEN - 1], em[em_len - HASH_LEN - 1 : -1]
    top_bits = 8 * em_len - em_bits
    if masked[0] & ~(0xFF >> top_bits) & 0xFF:
        return False
    db = bytearray(a ^ b for a, b in zip(masked, _mgf1_sha384(h, len(masked))))
    db[0] &= 0xFF >> top_bits
    ps_len = em_len - HASH_LEN - SALT_LEN - 2
    if any(db[:ps_len]) or db[ps_len] != 0x01:
        return False
    salt = bytes(db[-SALT_LEN:])
    m_hash = hashlib.sha384(message).digest()
    return secrets.compare_digest(hashlib.sha384(b"\x00" * 8 + m_hash + salt).digest(), h)


def rsassa_pss_verify(key: IssuerKey, message: bytes, signature: bytes) -> bool:
    if len(signature) != key.modulus_len:
        return False
    s = _os2ip(signature)
    if s >= key.n:
        return False
    em_bits = key.n.bit_length() - 1
    em = _i2osp(pow(s, key.e, key.n), (em_bits + 7) // 8)
    return emsa_pss_verify(message, em, em_bits)


@dataclass(frozen=True)
class BlindState:
    """What the client keeps secret between blinding and finalizing one ticket."""

    token_input: bytes  # token_type || nonce || challenge_digest || token_key_id
    inv: int  # r^-1 mod n


def blind(key: IssuerKey, message: bytes) -> tuple[bytes, BlindState]:
    """RFC 9474 ``Blind`` for RSABSSA-SHA384-PSS-Deterministic. Returns (blinded_msg, state)."""
    em_bits = key.n.bit_length() - 1
    encoded = emsa_pss_encode(message, em_bits, secrets.token_bytes(SALT_LEN))
    m = _os2ip(encoded)
    if math.gcd(m, key.n) != 1:
        raise ValueError("invalid input")
    while True:
        r = secrets.randbelow(key.n - 1) + 1
        if math.gcd(r, key.n) == 1:
            break
    inv = pow(r, -1, key.n)
    z = (m * pow(r, key.e, key.n)) % key.n
    return _i2osp(z, key.modulus_len), BlindState(token_input=message, inv=inv)


def finalize(key: IssuerKey, state: BlindState, blind_sig: bytes) -> bytes:
    """RFC 9474 ``Finalize``: unblind and check the signature. Returns the signature bytes."""
    if len(blind_sig) != key.modulus_len:
        raise ValueError("blind signature has the wrong length")
    z = _os2ip(blind_sig)
    if z >= key.n:
        raise ValueError("blind signature out of range")
    sig = _i2osp((z * state.inv) % key.n, key.modulus_len)
    if not rsassa_pss_verify(key, state.token_input, sig):
        raise ValueError("issuer signature does not verify")
    return sig


# ---------------------------------------------------------------------------
# RFC 9578 Privacy Pass token type 0x0002
# ---------------------------------------------------------------------------


def token_challenge(issuer_name: str = OA_CHALLENGE_ISSUER_NAME) -> bytes:
    name = issuer_name.encode("utf-8")
    return (
        TOKEN_TYPE.to_bytes(2, "big")
        + len(name).to_bytes(2, "big")
        + name
        + b"\x00"  # redemption_context length (empty)
        + b"\x00\x00"  # origin_info length (none)
    )


def create_token_request(key: IssuerKey, challenge: bytes) -> tuple[bytes, BlindState]:
    """Returns (TokenRequest bytes, state). TokenRequest = type || truncated_key_id || blinded_msg."""
    nonce = secrets.token_bytes(NONCE_LEN)
    challenge_digest = hashlib.sha256(challenge).digest()
    token_input = TOKEN_TYPE.to_bytes(2, "big") + nonce + challenge_digest + key.key_id
    blinded_msg, state = blind(key, token_input)
    request = TOKEN_TYPE.to_bytes(2, "big") + key.key_id[-1:] + blinded_msg
    return request, state


def finalize_token(key: IssuerKey, state: BlindState, token_response: bytes) -> bytes:
    """Returns the finalized Token = token_input || authenticator."""
    return state.token_input + finalize(key, state, token_response)


# ---------------------------------------------------------------------------
# Ticket codes
# ---------------------------------------------------------------------------


def normalize_ticket_code(raw: str) -> str:
    """Accept a bare code or a ``https://chat.openanonymity.ai/?tickets=<code>`` share link."""
    text = (raw or "").strip()
    if "tickets=" in text:
        parsed = urllib.parse.urlparse(text)
        values = urllib.parse.parse_qs(parsed.query).get("tickets") or urllib.parse.parse_qs(
            parsed.fragment.lstrip("?")
        ).get("tickets")
        if values:
            text = values[0]
    code = re.sub(r"[\s-]+", "", text)
    if len(code) != 24 or not re.fullmatch(r"[0-9a-fA-F]{4}", code[-4:]) or int(code[-4:], 16) == 0:
        raise TicketRedeemError("bad_code", "Invalid ticket code format (expected 24 characters).")
    return code


def ticket_count_for_code(code: str) -> int:
    return int(code[-4:], 16)


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

HttpFn = Callable[[str, str, Optional[dict[str, Any]], float], tuple[int, Any]]


def _http_json(
    method: str,
    url: str,
    body: Optional[dict[str, Any]],
    timeout: float,
    *,
    isolation: str | None = None,
) -> tuple[int, Any]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Accept", "application/json")
    req.add_header("User-Agent", _USER_AGENT)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with transport.urlopen(req, timeout=timeout, purpose="OA ticket station", isolation=isolation) as resp:
            status, raw = resp.status, resp.read()
    except ModuleError as exc:
        if exc.code in ("tor_unavailable", "tor_blocked"):
            raise TicketRedeemError(exc.code, exc.message) from exc
        raise
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TicketRedeemError("unreachable", f"{method} {url} failed: {exc}") from exc
    try:
        return status, json.loads(raw.decode("utf-8")) if raw else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        return status, raw.decode("utf-8", "replace")


def _error_from(data: Any, fallback: str) -> tuple[Optional[str], str]:
    detail = data.get("detail") if isinstance(data, dict) else None
    if isinstance(detail, str):
        return (data.get("error_code") if isinstance(data, dict) else None), detail
    src = detail if isinstance(detail, dict) else data if isinstance(data, dict) else {}
    code = src.get("error_code") or (data.get("error_code") if isinstance(data, dict) else None)
    msg = src.get("message") or src.get("error") or (data if isinstance(data, str) and data else None)
    if not msg and isinstance(detail, list):
        msg = json.dumps(detail)[:500]
    return code, str(msg or fallback)


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------


def _write_private_json(path: Path, payload: Any) -> None:
    """Write atomically (AES-GCM encrypted with a keystore-held key when available, else owner-only JSON)."""
    secrets_store.write_encrypted_json(path, payload)


def pending_path_for(out: Path) -> Path:
    return out.with_name(out.name + ".pending.json")


def _load_ticket_file(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"data": {"tickets": {"active": [], "archived": []}}}
    payload = secrets_store.read_encrypted_json(path)
    tickets = payload.get("data", {}).get("tickets") if isinstance(payload, dict) else None
    if not isinstance(tickets, dict):
        raise TicketRedeemError(
            "bad_tickets_file",
            f"{path} is not an oa-sdk tickets file; choose another --out path",
        )
    tickets.setdefault("active", [])
    tickets.setdefault("archived", [])
    return payload


def _code_hash(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def _append_tickets(
    path: Path,
    new_tickets: Sequence[dict[str, Any]],
    *,
    code_hash: Optional[str] = None,
) -> int:
    payload = _load_ticket_file(path)
    tickets = payload["data"]["tickets"]
    seen = {
        t.get("finalized_ticket")
        for bucket in ("active", "archived")
        for t in tickets[bucket]
        if isinstance(t, dict)
    }
    added = 0
    for t in new_tickets:
        if t["finalized_ticket"] not in seen:
            tickets["active"].append(t)
            seen.add(t["finalized_ticket"])
            added += 1
    if code_hash:
        hashes = tickets.setdefault("redeemed_code_hashes", [])
        if isinstance(hashes, list) and code_hash not in hashes:
            hashes.append(code_hash)
    _write_private_json(path, payload)
    return added


# ---------------------------------------------------------------------------
# Redemption
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RedeemResult:
    tickets_issued: int
    tickets_added: int
    out_path: Path
    key_id: str
    expires_at: Optional[str]
    resumed: bool
    already_redeemed: bool = False


def _fetch_issuer(org: str, http: HttpFn, timeout: float) -> tuple[str, IssuerKey]:
    status, data = http("GET", f"{org}/api/ticket/issue/public-key", None, timeout)
    if status != 200 or not isinstance(data, dict) or not isinstance(data.get("public_key"), str):
        raise TicketRedeemError("issuer_key", f"issuer public key request failed (HTTP {status})", status=status)
    key = parse_issuer_public_key(data["public_key"])
    published = data.get("key_id")
    if isinstance(published, str) and published.lower() != key.key_id_hex:
        raise TicketRedeemError("issuer_key", "issuer key_id does not match SHA-256 of its public key")
    if data.get("can_issue") is False:
        raise TicketRedeemError("issuer_key", "issuer reports it cannot issue tickets right now")
    return data["public_key"], key


def _prepare(code: str, public_key_b64: str, key: IssuerKey, pending: Path) -> dict[str, Any]:
    count = ticket_count_for_code(code)
    challenge = token_challenge()
    requests = []
    for index in range(count):
        req, state = create_token_request(key, challenge)
        requests.append(
            {
                "index": index,
                "blinded_request": b64url_encode(req),
                "token_input": b64url_encode(state.token_input),
                "inv": format(state.inv, "x"),
            }
        )
    record = {
        "version": 1,
        "code": code,
        "public_key": public_key_b64,
        "key_id": key.key_id_hex,
        "created_at": _dt.datetime.now(_dt.timezone.utc).isoformat().replace("+00:00", "Z"),
        "requests": requests,
    }
    # The code is consumed on the first successful POST; the unblinding secrets must be durable first.
    _write_private_json(pending, record)
    return record


def _finish(record: dict[str, Any], out: Path) -> tuple[int, int, Optional[str]]:
    key = parse_issuer_public_key(record["public_key"])
    response = record["response"]
    pairs = response.get("signed_responses")
    reqs = record["requests"]
    if (
        not isinstance(pairs, list)
        or len(pairs) != len(reqs)
        or any(
            not isinstance(p, list) or len(p) != 2 or not isinstance(p[0], int) or not isinstance(p[1], str)
            for p in pairs
        )
        or {p[0] for p in pairs} != {r["index"] for r in reqs}
    ):
        raise TicketRedeemError("bad_response", "issuer returned an invalid signature batch; pending file kept")
    if response.get("key_id") and str(response["key_id"]).lower() != record["key_id"]:
        raise TicketRedeemError("bad_response", "issuer signed with a different key; pending file kept")
    by_index = dict((p[0], p[1]) for p in pairs)
    tickets = []
    for r in reqs:
        state = BlindState(token_input=b64url_decode(r["token_input"]), inv=int(r["inv"], 16))
        try:
            token = finalize_token(key, state, b64url_decode(by_index[r["index"]]))
        except ValueError as exc:
            raise TicketRedeemError("bad_signature", f"ticket {r['index']}: {exc}; pending file kept") from exc
        tickets.append(
            {
                "blinded_request": r["blinded_request"],
                "signed_response": by_index[r["index"]],
                "finalized_ticket": b64url_encode(token),
                "ticket_key_id": record["key_id"],
                "created_at": record["created_at"],
                "status": "active",
            }
        )
    code_hash = _code_hash(record["code"]) if isinstance(record.get("code"), str) and record["code"] else None
    added = _append_tickets(out, tickets, code_hash=code_hash)
    expires = response.get("expires_at")
    return len(tickets), added, expires if isinstance(expires, str) else None


def redeem_ticket_code(
    code_or_link: str,
    out: str | os.PathLike[str],
    *,
    org_api_base: str = DEFAULT_ORG_API_BASE,
    http: HttpFn = _http_json,
    timeout: float = 30.0,
) -> RedeemResult:
    """Redeem a ticket code and append the finalized tickets to ``out`` (oa-sdk format)."""
    code = normalize_ticket_code(code_or_link)
    org = org_api_base.rstrip("/")
    out_path = Path(out)
    pending = pending_path_for(out_path)

    if not pending.exists() and out_path.exists():
        try:
            existing_payload = _load_ticket_file(out_path)
            hashes = existing_payload["data"]["tickets"].get("redeemed_code_hashes")
            if isinstance(hashes, list) and _code_hash(code) in hashes:
                return RedeemResult(
                    tickets_issued=0,
                    tickets_added=0,
                    out_path=out_path,
                    key_id="",
                    expires_at=None,
                    resumed=False,
                    already_redeemed=True,
                )
        except Exception:  # noqa: BLE001 - fall through to normal path
            pass

    record: Optional[dict[str, Any]] = None
    resumed = False
    if pending.exists():
        existing = secrets_store.read_encrypted_json(pending)
        if existing.get("code") != code:
            raise TicketRedeemError(
                "pending_other_code",
                f"{pending} holds an unfinished redemption of another code; finish it first "
                "(run this command with that code) or move the file away",
            )
        record, resumed = existing, True

    if record is None or "response" not in record:
        notify_station_call(f"{org}/api/alpha-register", "redeeming an OA chat ticket code")
        call_http: HttpFn = (
            functools.partial(_http_json, isolation=transport.fresh_isolation())
            if http is _http_json
            else http
        )
        public_key_b64, key = _fetch_issuer(org, call_http, timeout)
        if record is None or record.get("key_id") != key.key_id_hex:
            # A key rotation invalidates old blinded requests; the code itself is still unspent.
            record = _prepare(code, public_key_b64, key, pending)
        body = {
            "credential": code,
            "blinded_requests": [[r["index"], r["blinded_request"]] for r in record["requests"]],
            "expected_key_id": record["key_id"],
        }
        status, data = call_http(
            "POST", f"{org}/api/alpha-register", body, max(120.0, len(record["requests"]) * 0.05)
        )
        if not (200 <= status < 300) or not isinstance(data, dict):
            err_code, msg = _error_from(data, "Unable to redeem this ticket code.")
            definitive = err_code == "CODE_REDEEM_REQUEST_MISMATCH" or (
                status == 400 and re.search(r"not found|expired|already (?:used|redeemed)", msg, re.I)
            )
            if definitive:
                pending.unlink(missing_ok=True)
            raise TicketRedeemError(err_code or "redeem_failed", f"HTTP {status}: {msg}", status=status)
        record["response"] = data
        _write_private_json(pending, record)

    issued, added, expires = _finish(record, out_path)
    pending.unlink(missing_ok=True)
    return RedeemResult(
        tickets_issued=issued,
        tickets_added=added,
        out_path=out_path,
        key_id=record["key_id"],
        expires_at=expires,
        resumed=resumed,
    )


# ---------------------------------------------------------------------------
# Spending tickets for an ephemeral OpenRouter key (replaces oa.request_unlinkable_key)
# ---------------------------------------------------------------------------

_SPENT_MARKERS = ("double", "spent", "used", "already")


def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat().replace("+00:00", "Z")


def _ticket_bucket(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        payload = _load_ticket_file(path) if path.exists() else None
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
        raise TicketRedeemError("tickets_unreadable", f"{path} could not be read: {exc}") from exc
    if payload is None:
        raise TicketRedeemError("tickets_missing", f"tickets file not found at {str(path)!r}")
    return payload, payload["data"]["tickets"]


def _is_active(t: Any) -> bool:
    return (
        isinstance(t, dict)
        and isinstance(t.get("finalized_ticket"), str)
        and bool(t["finalized_ticket"].strip())
        and not t.get("consumed_at")
        and str(t.get("status") or "").lower() not in {"archived", "consumed", "used", "invalidated"}
    )


def ticket_key_id(finalized_ticket: str) -> Optional[str]:
    """Issuer key id (hex) inside a finalized RFC 9578 token, or None if it cannot be decoded."""
    try:
        raw = b64url_decode(finalized_ticket)
    except (ValueError, TypeError):
        return None
    return raw[66:98].hex() if len(raw) >= 98 else None


def count_active_tickets(ticket_file: str | os.PathLike[str]) -> int:
    _, tickets = _ticket_bucket(Path(ticket_file))
    return sum(1 for t in tickets["active"] if _is_active(t))


KEY_LEASE_SECONDS = 1200  # an OA key lease lasts about 20 minutes


def _parse_iso(value: Any) -> Optional[float]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return _dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def ticket_summary(
    ticket_file: str | os.PathLike[str], *, window_seconds: int = KEY_LEASE_SECONDS, now: Optional[float] = None
) -> dict[str, int]:
    """Counts for Settings: unspent tickets, tickets spent in the last window (one key lease), all spent.

    Reads the file only; no network. Spent means archived as consumed (bought a key) or used.
    """
    _, tickets = _ticket_bucket(Path(ticket_file))
    t_now = _dt.datetime.now(_dt.timezone.utc).timestamp() if now is None else now
    active = sum(1 for t in tickets["active"] if _is_active(t))
    spent_recent = 0
    spent_total = 0
    for t in tickets.get("archived", []):
        if not isinstance(t, dict) or str(t.get("status") or "").lower() not in {"consumed", "used"}:
            continue
        spent_total += 1
        when = _parse_iso(t.get("consumed_at"))
        if when is not None and 0 <= t_now - when <= window_seconds:
            spent_recent += 1
    return {"active": active, "spent_recent": spent_recent, "spent_total": spent_total}


def _archive(path: Path, payload: dict[str, Any], used: Sequence[dict[str, Any]], status: str) -> None:
    tickets = payload["data"]["tickets"]
    ids = {id(t) for t in used}
    stamp = _now_iso()
    keep = []
    for t in tickets["active"]:
        if id(t) in ids:
            t["status"] = status
            t["consumed_at"] = stamp
            tickets["archived"].append(t)
        else:
            keep.append(t)
    tickets["active"] = keep
    _write_private_json(path, payload)


def fetch_model_ticket_cost(
    model: str, *, org_api_base: str = DEFAULT_ORG_API_BASE, http: HttpFn = _http_json, timeout: float = 15.0
) -> Optional[int]:
    """Tickets one key lease for ``model`` costs, from the public ``/chat/model-tickets`` list.

    Returns None when the list cannot be read; raises ``model_not_available`` when OA does not
    offer the model at all (a key would be refused or useless for it).
    """
    call_http: HttpFn = (
        functools.partial(_http_json, isolation=transport.fresh_isolation())
        if http is _http_json
        else http
    )
    try:
        status, data = call_http("GET", f"{org_api_base.rstrip('/')}/chat/model-tickets", None, timeout)
    except TicketRedeemError:
        return None
    if status != 200 or not isinstance(data, dict):
        return None
    cost = data.get(model)
    if not isinstance(cost, int) or cost < 1:
        raise TicketRedeemError("model_not_available", f"Open Anonymity does not offer model {model!r}")
    return cost


def request_unlinkable_key(
    ticket_file: str | os.PathLike[str],
    *,
    ticket_count: int = 1,
    org_api_base: str = DEFAULT_ORG_API_BASE,
    http: HttpFn = _http_json,
    timeout: float = 30.0,
    max_spent_skips: int = 3,
) -> dict[str, Any]:
    """Spend ``ticket_count`` tickets for a short-lived OpenRouter key; returns the server's JSON.

    Sends ``Authorization: InferenceTicket token=...`` to ``{org}/api/request_key`` like the OA web
    app. Spent tickets go to ``archived`` with status ``consumed``. A ticket the server reports as
    already spent is archived as ``used`` and the next ones are tried (up to ``max_spent_skips``).
    """
    if ticket_count < 1:
        raise ValueError("ticket_count must be at least 1")
    isolation = transport.fresh_isolation()
    path = Path(ticket_file)
    url = f"{org_api_base.rstrip('/')}/api/request_key"
    notified = False
    for _attempt in range(max_spent_skips + 1):
        payload, tickets = _ticket_bucket(path)
        active = [t for t in tickets["active"] if _is_active(t)]
        if len(active) < ticket_count:
            raise TicketRedeemError(
                "tickets_exhausted", f"need {ticket_count} tickets, have {len(active)} active in {path}"
            )
        chosen = active[:ticket_count]
        tokens = ",".join(t["finalized_ticket"].strip() for t in chosen)
        header = f"InferenceTicket {'token' if ticket_count == 1 else 'tokens'}={tokens}"
        if not notified:
            notified = True
            notify_station_call(url, "redeeming an OA chat payment ticket for a short-lived key")
        status, data = _http_with_headers(
            "POST", url, {"Authorization": header}, http, timeout, isolation=isolation
        )
        if 200 <= status < 300 and isinstance(data, dict) and isinstance(data.get("key"), str) and data["key"]:
            _archive(path, payload, chosen, "consumed")
            return data
        err_code, msg = _error_from(data, f"HTTP {status}")
        dead_key = data.get("invalidated_key_id") if isinstance(data, dict) else None
        if err_code == "TICKET_KEY_INVALIDATED" and isinstance(dead_key, str):
            # The issuer rotated its key; every ticket signed with the old key is worthless.
            dead = [t for t in active if ticket_key_id(t["finalized_ticket"]) == dead_key.lower()]
            _archive(path, payload, dead or chosen, "invalidated")
            continue
        if status == 401 or any(m in msg.lower() for m in _SPENT_MARKERS):
            _archive(path, payload, chosen, "used")
            continue
        if status == 0 or status >= 500 or status == 429:
            raise TicketRedeemError("unreachable", f"key request failed: HTTP {status}: {msg}", status=status)
        raise TicketRedeemError("key_request_failed", f"key request failed: HTTP {status}: {msg}", status=status)
    raise TicketRedeemError("ticket_spent", f"{max_spent_skips + 1} ticket batches in a row were already spent")


def _http_with_headers(
    method: str,
    url: str,
    headers: dict[str, str],
    http: HttpFn,
    timeout: float,
    *,
    isolation: str | None = None,
) -> tuple[int, Any]:
    """Like ``http`` but with extra headers. Test doubles get them as ``body={'__headers__': ...}``."""
    if http is not _http_json:
        return http(method, url, {"__headers__": headers}, timeout)
    req = urllib.request.Request(url, data=b"", method=method)
    req.add_header("Accept", "application/json")
    req.add_header("User-Agent", _USER_AGENT)
    for k, v in headers.items():
        req.add_header(k, v)
    try:
        with transport.urlopen(req, timeout=timeout, purpose="OA ticket station", isolation=isolation) as resp:
            status, raw = resp.status, resp.read()
    except ModuleError as exc:
        if exc.code in ("tor_unavailable", "tor_blocked"):
            raise TicketRedeemError(exc.code, exc.message) from exc
        raise
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TicketRedeemError("unreachable", f"{method} {url} failed: {exc}") from exc
    try:
        return status, json.loads(raw.decode("utf-8")) if raw else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        return status, raw.decode("utf-8", "replace")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="access_layer.app.oa_tickets",
        description="Redeem an Open Anonymity ticket code into an oa-sdk tickets file (stdlib only).",
    )
    parser.add_argument("code", help="24-character ticket code, or the ?tickets=... share link")
    parser.add_argument("--out", default=".oa_tickets.json", help="tickets file (default: .oa_tickets.json)")
    parser.add_argument("--org", default=DEFAULT_ORG_API_BASE, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        result = redeem_ticket_code(args.code, args.out, org_api_base=args.org)
    except TicketRedeemError as exc:
        print(f"error ({exc.code}): {exc}", file=sys.stderr)
        return 1
    print(
        f"Redeemed {result.tickets_issued} tickets ({result.tickets_added} new) into {result.out_path}"
        + (f"; they expire {result.expires_at}" if result.expires_at else "")
        + f".\nPaste a ticket code in Settings or set OA_TICKETS_FILE={result.out_path.resolve()} in .env to use them."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
