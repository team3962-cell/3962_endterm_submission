"""Local WebSocket bridge between the access layer and the browser wallet page.

Purpose:
    Accept a single authenticated browser-page WebSocket connection on 127.0.0.1,
    forward unsigned SignRequests and user questions one at a time keyed by
    run_id, relay prompts/status/stop messages for the app session, and cache
    bounded idempotent SignRequest results per run. Python never holds keys or signs.

Inputs:
    - SignRequest, node_id, run_id, timeout passed to BridgeServer.request().
    - text, options, run_id, timeout passed to BridgeServer.question().
    - run_id, phase, detail passed to BridgeServer.send_status().
    - JSON protocol v1 messages ("hello", "result", "prompt", "answer", "stop", "pong") from the page.

Outputs:
    - BridgeResult containing id, status, hash, receipt, signature, error, account.
    - BridgeAttachment containing decoded doc bytes (`kind="doc"`).
    - BridgePrompt containing id, text, account, chain_id, attachments, reader.
    - str answer from BridgeServer.question().

Failure codes (ModuleError with module="bridge"):
    - non_loopback_host: host other than 127.0.0.1 passed to BridgeServer.
    - bad_config: invalid BridgeServer configuration (e.g. max_runs < 1).
    - bad_run_id: missing, non-string, or empty run_id.
    - bad_node_id: missing, non-string, or empty node_id.
    - bad_request: transaction without tx, typed_data without typed_data, or unknown kind.
    - bad_question: empty question text, empty/invalid options, or duplicate options.
    - bad_question_id: missing, non-string, or empty question_id.
    - bad_status_phase: unknown status phase.
    - request_changed: repeated (run_id, node_id) with a different SignRequest.
    - not_connected: no wallet page connected or WebSocket send failed.
    - timeout: request or question did not complete within timeout.
    - run_forgotten: forget_run() was called while the request or question was pending.
    - run_stopped: page sent stop for the active run.
    - wallet_changed: wallet account or chain changed mid-run.
    - stopped: BridgeServer.stop() called while waiting.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
from collections import OrderedDict
from dataclasses import dataclass
import hmac
import json
import logging
import secrets
import threading
from typing import Any, Literal, Optional, Sequence
from urllib.parse import parse_qs, urlsplit

from pydantic import BaseModel, Field
from websockets.asyncio.server import ServerConnection, serve
from websockets.http11 import Request

from access_layer.core.abi import check_address
from access_layer.core.contracts import SignRequest
from access_layer.core.errors import ModuleError

log = logging.getLogger("access_layer.bridge")

PROTOCOL_VERSION = 1
MAX_MESSAGE_BYTES = 64 * 1024
MAX_PROMPT_CHARS = 4000
MAX_ANSWER_TEXT_CHARS = 500
MAX_ATTACHMENTS = 2
MAX_DOC_BYTES = 2 * 1024 * 1024
MAX_PROMPT_MESSAGE_BYTES = MAX_ATTACHMENTS * (((MAX_DOC_BYTES + 2) // 3) * 4) + MAX_MESSAGE_BYTES
_ALLOWED_DOC_MIMES = frozenset(
    ("text/plain", "text/markdown", "text/csv", "application/pdf")
)
MAX_STORED_RUNS = 20
DEFAULT_REQUEST_TIMEOUT_SECONDS = 300.0
DEFAULT_ORIGINS = ("http://127.0.0.1:5173", "http://localhost:5173")
_STATUSES = ("success", "reverted", "rejected", "pending", "error")
_FINAL_STATUSES = frozenset(("success", "reverted", "rejected"))
_STATUS_PHASES = ("tagging", "planning", "checking", "running", "done", "error")
_PROMPT_KEYS = frozenset({"v", "type", "id", "text", "attachments", "reader", "preview", "ask_before_every", "rpc", "rpc_verify", "model", "cloud_model", "exchange"})
_DOC_KEYS = frozenset({"kind", "mime", "data_b64"})


class BridgeResult(BaseModel):
    id: str
    status: Literal["success", "reverted", "rejected", "pending", "error"]
    hash: Optional[str] = None
    receipt: dict[str, Any] = Field(default_factory=dict)
    signature: Optional[str] = None
    error: Optional[str] = None
    account: Optional[str] = None


class BridgeAttachment(BaseModel):
    kind: Literal["doc"]
    mime: Optional[str] = None
    data: Optional[bytes] = Field(default=None, repr=False)


class BridgePrompt(BaseModel):
    id: str
    text: str
    account: str
    chain_id: int
    attachments: list[BridgeAttachment] = Field(default_factory=list)
    reader: Literal["local", "cloud"] = "local"
    preview: bool = False
    ask_before_every: Optional[bool] = None
    rpc: Optional[str] = None
    rpc_verify: Optional[bool] = None
    model: Optional[str] = None
    cloud_model: Optional[str] = None
    exchange: Optional[str] = None


@dataclass
class _StoredEntry:
    request: SignRequest
    result: BridgeResult


@dataclass
class _TimedOutEntry:
    run_id: str
    node_id: str
    request: SignRequest


def _err(code: str, message: str, **details: Any) -> ModuleError:
    return ModuleError("bridge", code, message, details)


def _validate_nonempty(value: Any, code: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _err(code, f"{label} must be a non-empty string", **{label: value})
    return value


def _sanitize_rpc_options(options: Optional[Sequence[dict[str, Any]]]) -> Optional[list[dict[str, Any]]]:
    if options is None:
        return None
    out: list[dict[str, Any]] = []
    for o in options:
        entry: dict[str, Any] = {
            "id": str(o["id"]),
            "label": str(o["label"]),
            "kind": str(o.get("kind") or "local"),
        }
        if o.get("chain_id") is not None:
            entry["chain_id"] = int(o["chain_id"])
        out.append(entry)
    return out


def _sanitize_model_options(options: Optional[Sequence[dict[str, Any]]]) -> Optional[list[dict[str, str]]]:
    if options is None:
        return None
    return [
        {"id": str(o["id"]), "label": str(o["label"]), "kind": str(o["kind"])}
        for o in options
    ]


def _sanitize_exchange_options(options: Optional[Sequence[dict[str, Any]]]) -> Optional[list[dict[str, Any]]]:
    if options is None:
        return None
    out: list[dict[str, Any]] = []
    for o in options:
        entry: dict[str, Any] = {
            "id": str(o["id"]),
            "label": str(o["label"]),
        }
        if o.get("chain_id") is not None:
            entry["chain_id"] = int(o["chain_id"])
        out.append(entry)
    return out


class BridgeServer:
    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8765,
        allowed_origins: tuple[str, ...] = DEFAULT_ORIGINS,
        token: Optional[str] = None,
        max_runs: int = MAX_STORED_RUNS,
        cloud_reader_available: Optional[bool] = None,
        rpc_options: Optional[Sequence[dict[str, Any]]] = None,
        rpc_default: Optional[str] = None,
        model_options: Optional[Sequence[dict[str, Any]]] = None,
        model_default: Optional[str] = None,
        cloud_model_default: Optional[str] = None,
        exchange_options: Optional[Sequence[dict[str, Any]]] = None,
        exchange_default: Optional[str] = None,
        ask_before_every_signing: Optional[bool] = None,
    ):
        if host != "127.0.0.1":
            raise _err("non_loopback_host", "bridge only binds to 127.0.0.1", host=host)
        if max_runs < 1:
            raise _err("bad_config", "max_runs must be >= 1", max_runs=max_runs)
        self.host = host
        self.port = port
        self.allowed_origins = tuple(allowed_origins)
        self.token = token or secrets.token_urlsafe(32)
        self._max_runs = max_runs
        self._server = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._loop_thread_id: Optional[int] = None
        self._conn: Optional[ServerConnection] = None
        self._connected = asyncio.Event()
        self._request_lock = asyncio.Lock()
        self._pending: dict[str, asyncio.Future[BridgeResult]] = {}
        self._pending_questions: dict[str, tuple[tuple[str, ...], bool, asyncio.Future[str]]] = {}
        self._timed_out: OrderedDict[str, _TimedOutEntry] = OrderedDict()
        self._active_key: Optional[tuple[str, str]] = None
        self._active_request: Optional[SignRequest] = None
        self._active_wallet_pending: bool = False
        self._active_question_key: Optional[tuple[str, str]] = None
        self._question_seq: dict[str, int] = {}
        self._results: OrderedDict[str, dict[str, _StoredEntry]] = OrderedDict()
        self._prompt_queue: asyncio.Queue[Optional[BridgePrompt]] = asyncio.Queue()
        self._run_active: bool = False
        self._active_run_id: Optional[str] = None
        self._run_account: Optional[str] = None
        self._run_chain_id: Optional[int] = None
        self._run_cancel_reason: Optional[tuple[str, str]] = None
        self.account: Optional[str] = None
        self.chain_id: Optional[int] = None
        self.wallet: Optional[str] = None
        self._cloud_reader_available: Optional[bool] = (
            bool(cloud_reader_available) if cloud_reader_available is not None else None
        )
        self._rpc_options: Optional[list[dict[str, Any]]] = _sanitize_rpc_options(rpc_options)
        self._rpc_default: Optional[str] = str(rpc_default) if rpc_default is not None else None
        self._model_options: Optional[list[dict[str, str]]] = _sanitize_model_options(model_options)
        self._model_default: Optional[str] = str(model_default) if model_default is not None else None
        self._cloud_model_default: Optional[str] = (
            str(cloud_model_default) if cloud_model_default is not None else None
        )
        self._exchange_options: Optional[list[dict[str, Any]]] = _sanitize_exchange_options(exchange_options)
        self._exchange_default: Optional[str] = str(exchange_default) if exchange_default is not None else None
        self._ask_before_every_signing: Optional[bool] = (
            bool(ask_before_every_signing) if ask_before_every_signing is not None else None
        )

    # ---------- lifecycle ----------
    def page_url(self, page_origin: str | None = None) -> str:
        origin = page_origin or self.allowed_origins[0]
        return f"{origin}/#token={self.token}&port={self.port}"

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._loop_thread_id = threading.get_ident()
        self._server = await serve(
            self._handler,
            self.host,
            self.port,
            process_request=self._process_request,
            max_size=MAX_PROMPT_MESSAGE_BYTES,
            ping_interval=20,
        )
        if self.port == 0:
            self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        self._connected.clear()
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_exception(_err("stopped", "bridge stopped"))
        for *_qmeta, fut in list(self._pending_questions.values()):
            if not fut.done():
                fut.set_exception(_err("stopped", "bridge stopped"))
        self._run_active = False
        self._active_run_id = None
        self._run_account = None
        self._run_chain_id = None
        self._run_cancel_reason = None
        self._prompt_queue.put_nowait(None)
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        self._loop = None
        self._loop_thread_id = None

    async def wait_connected(self, timeout: float | None = None) -> None:
        try:
            await asyncio.wait_for(self._connected.wait(), timeout)
        except asyncio.TimeoutError:
            raise _err("not_connected", "no wallet page connected", timeout=timeout) from None

    # ---------- handshake ----------
    def _process_request(self, connection: ServerConnection, request: Request):
        ok = False
        try:
            q = parse_qs(urlsplit(request.path).query)
            given = (q.get("token") or [""])[0]
            origin = request.headers.get("Origin", "")
            token_ok = hmac.compare_digest(given.encode(), self.token.encode())
            origin_ok = origin in self.allowed_origins
            busy = self._conn is not None
            ok = token_ok and origin_ok and not busy
        except Exception:  # noqa: BLE001
            ok = False
        if not ok:
            log.warning("bridge handshake refused")
            return connection.respond(403, "Forbidden\n")
        return None

    # ---------- connection ----------
    async def _handler(self, ws: ServerConnection) -> None:
        if self._conn is not None:  # race guard: one page at a time
            await ws.close(1008, "busy")
            return
        self._conn = ws
        try:
            async for raw in ws:
                self._on_message(raw)
        except Exception as e:  # noqa: BLE001
            log.warning("bridge connection error: %s", e)
        finally:
            self._conn = None
            self._connected.clear()
            self.account = None
            self.chain_id = None
            self.wallet = None
            if self._active_run_id is not None:
                self._cancel_active_run("not_connected", "wallet page disconnected", send_cancel=False)
            elif self._run_active or not self._prompt_queue.empty():
                self._run_active = False
                self._run_account = None
                self._run_chain_id = None
                self._run_cancel_reason = None
                self._drain_pending_prompts()

    def _drain_pending_prompts(self) -> None:
        while True:
            try:
                item = self._prompt_queue.get_nowait()
            except Exception:
                break
            if item is None:
                self._prompt_queue.put_nowait(None)
                break

    async def _send_json(self, payload: dict[str, Any]) -> None:
        conn = self._conn
        if conn is None:
            return
        try:
            await conn.send(json.dumps(payload))
        except Exception as exc:  # noqa: BLE001
            log.warning("bridge: failed to send %s: %s", payload.get("type"), exc)

    def _schedule_send(self, payload: dict[str, Any]) -> None:
        if self._conn is None or self._loop is None or self._loop.is_closed():
            return
        try:
            self._loop.create_task(self._send_json(payload))
        except RuntimeError:
            pass

    def _hello_reply_payload(self) -> Optional[dict[str, Any]]:
        if (
            self._cloud_reader_available is None
            and self._rpc_options is None
            and self._model_options is None
            and self._exchange_options is None
            and self._ask_before_every_signing is None
        ):
            return None
        payload: dict[str, Any] = {
            "v": PROTOCOL_VERSION,
            "type": "hello",
        }
        if self._cloud_reader_available is not None:
            payload["cloud_reader_available"] = self._cloud_reader_available
        if self._rpc_options is not None:
            payload["rpc_options"] = [dict(o) for o in self._rpc_options]
        if self._rpc_default is not None:
            payload["rpc_default"] = self._rpc_default
        if self._model_options is not None:
            payload["model_options"] = [dict(o) for o in self._model_options]
        if self._model_default is not None:
            payload["model_default"] = self._model_default
        if self._cloud_model_default is not None:
            payload["cloud_model_default"] = self._cloud_model_default
        if self._exchange_options is not None:
            payload["exchange_options"] = [dict(o) for o in self._exchange_options]
        if self._exchange_default is not None:
            payload["exchange_default"] = self._exchange_default
        if self._ask_before_every_signing is not None:
            payload["ask_before_every_signing"] = self._ask_before_every_signing
        return payload

    def _send_hello_reply(self) -> None:
        payload = self._hello_reply_payload()
        if payload is not None:
            self._schedule_send(payload)

    def _push_hello_reply(self) -> None:
        payload = self._hello_reply_payload()
        if payload is None or self._conn is None or self._loop is None or self._loop.is_closed():
            return
        if self._loop_thread_id == threading.get_ident():
            self._schedule_send(payload)
        else:
            try:
                self._loop.call_soon_threadsafe(self._schedule_send, payload)
            except RuntimeError:
                pass

    def set_cloud_reader_available(self, available: bool) -> None:
        """Record whether cloud reading is configured and notify a connected page."""
        self._cloud_reader_available = bool(available)
        self._push_hello_reply()

    def set_ask_before_every_signing(self, value: bool) -> None:
        """Record the default ask_before_every_signing setting and notify a connected page."""
        self._ask_before_every_signing = bool(value)
        self._push_hello_reply()

    def set_provider_options(
        self,
        *,
        rpc_options: Optional[Sequence[dict[str, Any]]] = None,
        rpc_default: Optional[str] = None,
        model_options: Optional[Sequence[dict[str, Any]]] = None,
        model_default: Optional[str] = None,
        cloud_model_default: Optional[str] = None,
        exchange_options: Optional[Sequence[dict[str, Any]]] = None,
        exchange_default: Optional[str] = None,
    ) -> None:
        """Record sanitized provider options (ids/labels/kinds/chain_ids only) and notify a connected page."""
        self._rpc_options = _sanitize_rpc_options(rpc_options)
        self._rpc_default = str(rpc_default) if rpc_default is not None else None
        self._model_options = _sanitize_model_options(model_options)
        self._model_default = str(model_default) if model_default is not None else None
        self._cloud_model_default = (
            str(cloud_model_default) if cloud_model_default is not None else None
        )
        self._exchange_options = _sanitize_exchange_options(exchange_options)
        self._exchange_default = str(exchange_default) if exchange_default is not None else None
        self._push_hello_reply()

    def _cancel_active_run(self, bridge_code: str, message: str, *, send_cancel: bool) -> None:
        reason_code = "stopped" if bridge_code == "run_stopped" else bridge_code
        if self._run_cancel_reason is None:
            self._run_cancel_reason = (reason_code, message)
        rid = self._active_run_id
        if rid is None:
            return
        if self._active_key is not None and self._active_key[0] == rid:
            wire_id = f"{self._active_key[0]}:{self._active_key[1]}"
            fut = self._pending.get(wire_id)
            if fut is not None and not fut.done():
                fut.set_exception(_err(bridge_code, message, run_id=rid, node_id=self._active_key[1]))
            if send_cancel and self._loop is not None and not self._loop.is_closed():
                try:
                    self._loop.create_task(self._send_cancel(wire_id))
                except RuntimeError:
                    pass
        if self._active_question_key is not None and self._active_question_key[0] == rid:
            q_wire_id = self._active_question_key[1]
            entry = self._pending_questions.get(q_wire_id)
            if entry is not None and not entry[-1].done():
                entry[-1].set_exception(_err(bridge_code, message, run_id=rid, question_id=q_wire_id))
            if send_cancel and self._loop is not None and not self._loop.is_closed():
                try:
                    self._loop.create_task(self._send_cancel(q_wire_id))
                except RuntimeError:
                    pass

    def _send_prompt_error(self, code: str, message: str, *, run: str = "") -> None:
        self._schedule_send(
            {
                "v": PROTOCOL_VERSION,
                "type": "status",
                "run": run,
                "phase": "error",
                "detail": {
                    "module": "bridge",
                    "code": code,
                    "message": message,
                },
            }
        )

    @staticmethod
    def _parse_prompt_attachments(
        raw_attachments: Any,
    ) -> tuple[list[BridgeAttachment], Optional[tuple[str, str]]]:
        if raw_attachments is None:
            return [], None
        if not isinstance(raw_attachments, list):
            return [], ("bad_prompt", "prompt attachments must be a list")
        if len(raw_attachments) > MAX_ATTACHMENTS:
            return [], ("too_many_attachments", f"at most {MAX_ATTACHMENTS} attachments are allowed")
        parsed: list[BridgeAttachment] = []
        for item in raw_attachments:
            if not isinstance(item, dict):
                return [], ("bad_prompt", "each attachment must be an object")
            kind = item.get("kind")
            if kind == "doc":
                if set(item.keys()) != _DOC_KEYS:
                    return [], ("bad_prompt", "doc attachment has invalid fields")
                mime = item.get("mime")
                data_b64 = item.get("data_b64")
                if not isinstance(mime, str) or not mime.strip() or not isinstance(data_b64, str):
                    return [], ("bad_prompt", "doc attachment requires non-empty mime and base64 string")
                base_mime = mime.split(";", 1)[0].strip().lower()
                if base_mime not in _ALLOWED_DOC_MIMES:
                    return [], (
                        "unsupported_attachment_type",
                        f"unsupported attachment MIME type: {mime!r}",
                    )
                try:
                    raw_bytes = base64.b64decode(data_b64, validate=True)
                except (binascii.Error, ValueError):
                    return [], ("bad_prompt", "doc attachment has invalid base64 data")
                if len(raw_bytes) == 0:
                    return [], ("bad_prompt", "doc attachment data must not be empty")
                if len(raw_bytes) > MAX_DOC_BYTES:
                    return [], ("attachment_too_large", "doc attachment exceeds maximum decoded size")
                parsed.append(BridgeAttachment(kind="doc", mime=mime.strip(), data=raw_bytes))
            else:
                return [], ("bad_prompt", "unsupported attachment kind")
        return parsed, None

    def _on_message(self, raw: Any) -> None:
        try:
            if isinstance(raw, bytes):
                raw_len = len(raw)
                if raw_len > MAX_PROMPT_MESSAGE_BYTES:
                    log.warning("bridge: oversized message dropped")
                    return
                raw = raw.decode("utf-8")
            elif isinstance(raw, str):
                raw_bytes = raw.encode("utf-8")
                raw_len = len(raw_bytes)
                if raw_len > MAX_PROMPT_MESSAGE_BYTES:
                    log.warning("bridge: oversized message dropped")
                    return
            else:
                log.warning("bridge: non-text message dropped")
                return
            msg = json.loads(raw)
            if not isinstance(msg, dict) or msg.get("v") != PROTOCOL_VERSION:
                log.warning("bridge: malformed/unknown-version message dropped")
                return
            t = msg.get("type")
            if t != "prompt" and raw_len > MAX_MESSAGE_BYTES:
                log.warning("bridge: oversized message dropped")
                return
            if t == "hello":
                addr = msg.get("address")
                cid = msg.get("chainId")
                if addr is None or (isinstance(addr, str) and not addr.strip()):
                    had_active_id = self._active_run_id is not None
                    had_queued = self._run_active and not had_active_id
                    self._connected.clear()
                    self.account = None
                    self.chain_id = None
                    self.wallet = None
                    if had_active_id:
                        self._cancel_active_run(
                            "not_connected",
                            "wallet disconnected",
                            send_cancel=True,
                        )
                    elif had_queued or not self._prompt_queue.empty():
                        self._run_active = False
                        self._run_account = None
                        self._run_chain_id = None
                        self._run_cancel_reason = None
                        self._drain_pending_prompts()
                    self._send_hello_reply()
                    return
                try:
                    check_address(addr, "hello.address")
                except ModuleError:
                    log.warning("bridge: bad hello dropped")
                    return
                if not isinstance(cid, int) or isinstance(cid, bool) or cid <= 0:
                    log.warning("bridge: bad hello dropped")
                    return
                changed = (
                    self._run_active
                    and self._active_run_id is not None
                    and self._run_account is not None
                    and self._run_chain_id is not None
                    and (addr.lower() != self._run_account.lower() or cid != self._run_chain_id)
                )
                self.account = addr
                self.chain_id = cid
                w = msg.get("wallet")
                self.wallet = str(w)[:64] if w is not None else None
                self._connected.set()
                self._send_hello_reply()
                if changed:
                    self._cancel_active_run(
                        "wallet_changed",
                        "wallet account or chain changed during run",
                        send_cancel=True,
                    )
            elif t == "prompt":
                if not set(msg.keys()).issubset(_PROMPT_KEYS):
                    log.warning("bridge: prompt with unexpected fields rejected")
                    self._send_prompt_error("bad_prompt", "prompt has unexpected fields")
                    return
                pid = msg.get("id")
                text = msg.get("text")
                if not isinstance(pid, str) or not pid.strip() or not isinstance(text, str):
                    log.warning("bridge: malformed prompt rejected")
                    self._send_prompt_error("bad_prompt", "prompt requires non-empty id and string text")
                    return
                if len(text) > MAX_PROMPT_CHARS:
                    log.warning("bridge: oversized prompt text rejected")
                    self._send_prompt_error(
                        "bad_prompt",
                        f"prompt text exceeds maximum length ({MAX_PROMPT_CHARS} characters)",
                    )
                    return
                raw_reader = msg.get("reader", "local")
                if "reader" in msg and (not isinstance(raw_reader, str) or raw_reader not in ("local", "cloud")):
                    log.warning("bridge: prompt with invalid reader rejected")
                    self._send_prompt_error("bad_prompt", "prompt reader must be 'local' or 'cloud'")
                    return
                reader_val: Literal["local", "cloud"] = "cloud" if raw_reader == "cloud" else "local"
                raw_preview = msg.get("preview", False)
                if "preview" in msg and not isinstance(raw_preview, bool):
                    log.warning("bridge: prompt with non-bool preview rejected")
                    self._send_prompt_error("bad_prompt", "prompt preview must be a boolean")
                    return
                preview_val = bool(raw_preview)
                ask_before_every_val: Optional[bool] = None
                if "ask_before_every" in msg:
                    raw_ask_before_every = msg.get("ask_before_every")
                    if not isinstance(raw_ask_before_every, bool):
                        log.warning("bridge: prompt with non-bool ask_before_every rejected")
                        self._send_prompt_error("bad_prompt", "prompt ask_before_every must be a boolean")
                        return
                    ask_before_every_val = raw_ask_before_every
                rpc_val: Optional[str] = None
                if "rpc" in msg:
                    raw_rpc = msg.get("rpc")
                    if not isinstance(raw_rpc, str) or not raw_rpc.strip():
                        log.warning("bridge: prompt with invalid rpc rejected")
                        self._send_prompt_error("bad_prompt", "prompt rpc must be a non-empty string")
                        return
                    rpc_val = raw_rpc.strip()
                    if self._rpc_options is not None and rpc_val not in {o["id"] for o in self._rpc_options}:
                        log.warning("bridge: prompt with unknown rpc rejected")
                        self._send_prompt_error("bad_prompt", f"unknown rpc option: {rpc_val!r}")
                        return
                rpc_verify_val: Optional[bool] = None
                if "rpc_verify" in msg:
                    raw_rpc_verify = msg.get("rpc_verify")
                    if not isinstance(raw_rpc_verify, bool):
                        log.warning("bridge: prompt with non-bool rpc_verify rejected")
                        self._send_prompt_error("bad_prompt", "prompt rpc_verify must be a boolean")
                        return
                    rpc_verify_val = raw_rpc_verify
                model_val: Optional[str] = None
                if "model" in msg:
                    raw_model = msg.get("model")
                    if not isinstance(raw_model, str) or not raw_model.strip():
                        log.warning("bridge: prompt with invalid model rejected")
                        self._send_prompt_error("bad_prompt", "prompt model must be a non-empty string")
                        return
                    model_val = raw_model.strip()
                    if self._model_options is not None:
                        local_ids = {o["id"] for o in self._model_options if o["kind"] == "local"}
                        if model_val not in local_ids:
                            log.warning("bridge: prompt with unknown model rejected")
                            self._send_prompt_error("bad_prompt", f"unknown model option: {model_val!r}")
                            return
                cloud_model_val: Optional[str] = None
                if "cloud_model" in msg:
                    raw_cloud_model = msg.get("cloud_model")
                    if not isinstance(raw_cloud_model, str) or not raw_cloud_model.strip():
                        log.warning("bridge: prompt with invalid cloud_model rejected")
                        self._send_prompt_error("bad_prompt", "prompt cloud_model must be a non-empty string")
                        return
                    cloud_model_val = raw_cloud_model.strip()
                    if self._model_options is not None:
                        cloud_ids = {o["id"] for o in self._model_options if o["kind"] == "cloud"}
                        if cloud_model_val not in cloud_ids:
                            log.warning("bridge: prompt with unknown cloud_model rejected")
                            self._send_prompt_error("bad_prompt", f"unknown cloud_model option: {cloud_model_val!r}")
                            return
                exchange_val: Optional[str] = None
                if "exchange" in msg:
                    raw_exchange = msg.get("exchange")
                    if not isinstance(raw_exchange, str) or not raw_exchange.strip():
                        log.warning("bridge: prompt with invalid exchange rejected")
                        self._send_prompt_error("bad_prompt", "prompt exchange must be a non-empty string")
                        return
                    exchange_val = raw_exchange.strip()
                    if self._exchange_options is not None and exchange_val not in {o["id"] for o in self._exchange_options}:
                        log.warning("bridge: prompt with unknown exchange rejected")
                        self._send_prompt_error("bad_prompt", f"unknown exchange option: {exchange_val!r}")
                        return
                if not self._connected.is_set() or self.account is None or self.chain_id is None:
                    self._send_prompt_error("not_connected", "wallet is not connected")
                    return
                if self._run_active or not self._prompt_queue.empty():
                    self._send_prompt_error(
                        "busy",
                        "a run is already active",
                        run="",
                    )
                    return
                if "attachments" in msg:
                    if msg["attachments"] is None:
                        log.warning("bridge: null prompt attachments rejected")
                        self._send_prompt_error("bad_prompt", "prompt attachments must be a list")
                        return
                    attachments, err = self._parse_prompt_attachments(msg["attachments"])
                    if err is not None:
                        code, err_msg = err
                        log.warning("bridge: prompt rejected (%s)", code)
                        self._send_prompt_error(code, err_msg)
                        return
                else:
                    attachments = []
                self._run_active = True
                self._run_cancel_reason = None
                self._run_account = self.account
                self._run_chain_id = self.chain_id
                self._prompt_queue.put_nowait(
                    BridgePrompt(
                        id=pid,
                        text=text,
                        account=self.account,
                        chain_id=self.chain_id,
                        attachments=attachments,
                        reader=reader_val,
                        preview=preview_val,
                        ask_before_every=ask_before_every_val,
                        rpc=rpc_val,
                        rpc_verify=rpc_verify_val,
                        model=model_val,
                        cloud_model=cloud_model_val,
                        exchange=exchange_val,
                    )
                )
            elif t == "answer":
                if set(msg.keys()) - {"v", "type", "id", "value", "text"}:
                    log.warning("bridge: answer with unexpected fields dropped")
                    return
                qid = msg.get("id")
                val = msg.get("value")
                if not isinstance(qid, str) or not isinstance(val, str):
                    log.warning("bridge: malformed answer dropped")
                    return
                entry = self._pending_questions.get(qid)
                if entry is None:
                    log.warning("bridge: answer for unknown or already answered question dropped")
                    return
                options, is_text_input, fut = entry
                if fut.done():
                    log.warning("bridge: answer for already answered question dropped")
                    return
                if not is_text_input:
                    if "text" in msg:
                        log.warning("bridge: unexpected text field on button answer dropped")
                        return
                    if val == "__text__" or val not in options:
                        log.warning("bridge: answer value not in offered options dropped")
                        return
                    fut.set_result(val)
                else:
                    if val == "__text__":
                        raw_text = msg.get("text")
                        if not isinstance(raw_text, str):
                            log.warning("bridge: text answer missing string text field dropped")
                            return
                        if (
                            not (1 <= len(raw_text) <= MAX_ANSWER_TEXT_CHARS)
                            or not (1 <= len(raw_text.strip()) <= MAX_ANSWER_TEXT_CHARS)
                        ):
                            log.warning("bridge: text answer out of length bounds dropped")
                            return
                        fut.set_result(raw_text)
                    else:
                        if "text" in msg:
                            log.warning("bridge: unexpected text field on option answer dropped")
                            return
                        if val not in options:
                            log.warning("bridge: answer value not in offered options dropped")
                            return
                        fut.set_result("" if val == "Cancel request" else val)
            elif t == "stop":
                rid = msg.get("id")
                if not isinstance(rid, str) or not rid.strip():
                    log.warning("bridge: malformed stop dropped")
                    return
                if not self._run_active or self._active_run_id is None or rid != self._active_run_id:
                    log.warning("bridge: stop for unknown/inactive run dropped")
                    return
                self._cancel_active_run("run_stopped", "run stopped by user", send_cancel=True)
            elif t == "wallet_pending":
                wid = msg.get("id")
                if not isinstance(wid, str) or not wid.strip():
                    log.warning("bridge: malformed wallet_pending dropped")
                    return
                if (
                    self._active_key is not None
                    and f"{self._active_key[0]}:{self._active_key[1]}" == wid
                    and wid in self._pending
                ):
                    self._active_wallet_pending = True
                else:
                    log.warning("bridge: wallet_pending for unknown or inactive id dropped")
                return
            elif t == "result":
                rid = msg.get("id")
                if not isinstance(rid, str):
                    log.warning("bridge: result for unknown id dropped")
                    return
                status = msg.get("status")
                if not isinstance(status, str) or status not in _STATUSES:
                    log.warning("bridge: bad status dropped")
                    return
                receipt = msg.get("receipt")
                res = BridgeResult(
                    id=rid,
                    status=status,
                    hash=msg.get("hash") if isinstance(msg.get("hash"), str) else None,
                    receipt=receipt if isinstance(receipt, dict) else {},
                    signature=msg.get("signature") if isinstance(msg.get("signature"), str) else None,
                    error=str(msg["error"])[:2000] if msg.get("error") is not None else None,
                    account=self.account,
                )
                fut = self._pending.get(rid)
                if fut is not None and not fut.done():
                    fut.set_result(res)
                    return
                timed_out = self._timed_out.get(rid)
                if timed_out is not None:
                    self._timed_out.pop(rid, None)
                    if res.status in _FINAL_STATUSES:
                        self._store_result(timed_out.run_id, timed_out.node_id, timed_out.request, res)
                    return
                log.warning("bridge: result for unknown id dropped")
                return
            elif t == "pong":
                pass
            else:
                log.warning("bridge: unknown message type dropped")
        except Exception as e:  # noqa: BLE001
            log.warning("bridge: message dropped (%s)", e)

    # ---------- storage ----------
    def _lookup_result(self, run_id: str, node_id: str, sign_request: SignRequest) -> Optional[BridgeResult]:
        run_entries = self._results.get(run_id)
        if run_entries is None or node_id not in run_entries:
            return None
        entry = run_entries[node_id]
        if entry.request != sign_request:
            raise _err(
                "request_changed",
                "SignRequest does not match stored request for this run_id and node_id",
                run_id=run_id,
                node_id=node_id,
            )
        self._results.move_to_end(run_id)
        return entry.result

    def _store_result(self, run_id: str, node_id: str, sign_request: SignRequest, result: BridgeResult) -> None:
        run_entries = self._results.get(run_id)
        if run_entries is None:
            run_entries = {}
            self._results[run_id] = run_entries
        else:
            self._results.move_to_end(run_id)
        run_entries[node_id] = _StoredEntry(request=sign_request.model_copy(deep=True), result=result)
        while len(self._results) > self._max_runs:
            evicted_run_id, _ = self._results.popitem(last=False)
            self._drop_timed_out_for_run(evicted_run_id)

    def _drop_timed_out_for_run(self, run_id: str) -> None:
        stale_ids = [wid for wid, entry in self._timed_out.items() if entry.run_id == run_id]
        for wid in stale_ids:
            self._timed_out.pop(wid, None)

    def _record_timed_out(self, wire_id: str, run_id: str, node_id: str, sign_request: SignRequest) -> None:
        self._timed_out[wire_id] = _TimedOutEntry(
            run_id=run_id,
            node_id=node_id,
            request=sign_request.model_copy(deep=True),
        )
        self._timed_out.move_to_end(wire_id)
        max_timed_out = max(self._max_runs * 10, 100)
        while len(self._timed_out) > max_timed_out:
            self._timed_out.popitem(last=False)

    async def _send_cancel(self, wire_id: str) -> None:
        conn = self._conn
        if conn is None:
            return
        try:
            await conn.send(json.dumps({"v": PROTOCOL_VERSION, "type": "cancel", "id": wire_id}))
        except Exception as exc:  # noqa: BLE001
            log.warning("bridge: failed to send cancel for %s: %s", wire_id, exc)

    def _forget_run_on_loop(self, run_id: str, *, schedule_cancel: bool) -> list[str]:
        self._results.pop(run_id, None)
        self._drop_timed_out_for_run(run_id)
        self._question_seq.pop(run_id, None)
        cancel_ids: list[str] = []
        if self._active_key is not None and self._active_key[0] == run_id:
            active_wire_id = f"{self._active_key[0]}:{self._active_key[1]}"
            fut = self._pending.get(active_wire_id)
            if fut is not None and not fut.done():
                fut.set_exception(
                    _err("run_forgotten", "run was forgotten", run_id=run_id, node_id=self._active_key[1])
                )
            cancel_ids.append(active_wire_id)
        if self._active_question_key is not None and self._active_question_key[0] == run_id:
            q_wire_id = self._active_question_key[1]
            entry = self._pending_questions.get(q_wire_id)
            if entry is not None and not entry[-1].done():
                entry[-1].set_exception(
                    _err("run_forgotten", "run was forgotten", run_id=run_id, question_id=q_wire_id)
                )
            cancel_ids.append(q_wire_id)
        if schedule_cancel and cancel_ids and self._loop is not None and not self._loop.is_closed():
            for wid in cancel_ids:
                try:
                    self._loop.create_task(self._send_cancel(wid))
                except RuntimeError:
                    pass
        return cancel_ids

    async def _forget_run_async(self, run_id: str) -> None:
        cancel_ids = self._forget_run_on_loop(run_id, schedule_cancel=False)
        for wid in cancel_ids:
            await self._send_cancel(wid)

    def _run_on_loop_sync(self, on_loop_fn: Any, offline_fn: Any, coro_fn: Any) -> None:
        loop = self._loop
        loop_thread_id = self._loop_thread_id
        if loop is not None and not loop.is_closed() and loop.is_running():
            if threading.get_ident() == loop_thread_id:
                on_loop_fn()
            else:
                try:
                    asyncio.run_coroutine_threadsafe(coro_fn(), loop).result(timeout=5)
                except RuntimeError:
                    offline_fn()
        else:
            offline_fn()

    def forget_run(self, run_id: str) -> None:
        _validate_nonempty(run_id, "bad_run_id", "run_id")
        self._run_on_loop_sync(
            lambda: self._forget_run_on_loop(run_id, schedule_cancel=True),
            lambda: self._forget_run_on_loop(run_id, schedule_cancel=False),
            lambda: self._forget_run_async(run_id),
        )

    def _begin_run_on_loop(self, run_id: str, account: Optional[str], chain_id: Optional[int]) -> None:
        self._run_active = True
        self._active_run_id = run_id
        self._run_cancel_reason = None
        if account is not None:
            self._run_account = account
        elif self._run_account is None:
            self._run_account = self.account
        if chain_id is not None:
            self._run_chain_id = chain_id
        elif self._run_chain_id is None:
            self._run_chain_id = self.chain_id

    def begin_run(self, run_id: str, account: Optional[str] = None, chain_id: Optional[int] = None) -> None:
        _validate_nonempty(run_id, "bad_run_id", "run_id")

        async def _coro() -> None:
            self._begin_run_on_loop(run_id, account, chain_id)

        self._run_on_loop_sync(
            lambda: self._begin_run_on_loop(run_id, account, chain_id),
            lambda: self._begin_run_on_loop(run_id, account, chain_id),
            _coro,
        )

    def _end_run_on_loop(self, run_id: str, *, schedule_cancel: bool) -> list[str]:
        cancel_ids = self._forget_run_on_loop(run_id, schedule_cancel=schedule_cancel)
        if self._active_run_id == run_id or self._active_run_id is None:
            self._run_active = False
            self._active_run_id = None
            self._run_account = None
            self._run_chain_id = None
            self._run_cancel_reason = None
        return cancel_ids

    def end_run(self, run_id: str) -> None:
        _validate_nonempty(run_id, "bad_run_id", "run_id")

        async def _coro() -> None:
            for wid in self._end_run_on_loop(run_id, schedule_cancel=False):
                await self._send_cancel(wid)

        self._run_on_loop_sync(
            lambda: self._end_run_on_loop(run_id, schedule_cancel=True),
            lambda: self._end_run_on_loop(run_id, schedule_cancel=False),
            _coro,
        )

    def run_cancel_reason(self, run_id: str) -> Optional[tuple[str, str]]:
        if self._active_run_id == run_id:
            return self._run_cancel_reason
        return None

    def _check_run_cancelled(self, run_id: str) -> None:
        if self._active_run_id == run_id and self._run_cancel_reason is not None:
            reason_code, message = self._run_cancel_reason
            bridge_code = "run_stopped" if reason_code == "stopped" else reason_code
            raise _err(bridge_code, message, run_id=run_id)

    # ---------- API ----------
    async def next_prompt(self, timeout: Optional[float] = None) -> BridgePrompt:
        try:
            coro = self._prompt_queue.get()
            item = await (asyncio.wait_for(coro, timeout) if timeout is not None else coro)
        except asyncio.TimeoutError:
            raise _err("timeout", "timed out waiting for prompt", timeout=timeout) from None
        if item is None:
            raise _err("stopped", "bridge stopped")
        return item

    async def send_status(self, run_id: str, phase: str, detail: Optional[dict[str, Any]] = None) -> None:
        if not isinstance(phase, str) or phase not in _STATUS_PHASES:
            raise _err("bad_status_phase", f"unknown status phase {phase!r}", phase=phase)
        payload = {
            "v": PROTOCOL_VERSION,
            "type": "status",
            "run": run_id,
            "phase": phase,
            "detail": detail if detail is not None else {},
        }
        if self._conn is None:
            log.warning("bridge: status %s dropped (no connection)", phase)
            return
        await self._send_json(payload)

    async def send_preview_card(
        self,
        sign_request: SignRequest,
        node_id: str,
        run_id: str,
        step: int,
    ) -> None:
        _validate_nonempty(run_id, "bad_run_id", "run_id")
        _validate_nonempty(node_id, "bad_node_id", "node_id")
        wire_id = f"{run_id}:{node_id}"
        payload = self._build_payload(wire_id, run_id, node_id, sign_request)
        payload["type"] = "preview_card"
        payload["run"] = run_id
        payload["step"] = step
        if self._conn is None:
            log.warning("bridge: preview_card %s dropped (no connection)", wire_id)
            return
        await self._send_json(payload)

    async def send_preview_totals(self, run_id: str, lines: Sequence[str]) -> None:
        _validate_nonempty(run_id, "bad_run_id", "run_id")
        payload = {
            "v": PROTOCOL_VERSION,
            "type": "preview_totals",
            "run": run_id,
            "lines": [str(line) for line in lines],
        }
        if self._conn is None:
            log.warning("bridge: preview_totals dropped (no connection)")
            return
        await self._send_json(payload)

    async def question(
        self,
        text: str,
        options: Sequence[str],
        run_id: str,
        timeout: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
        question_id: Optional[str] = None,
        *,
        input: Optional[str] = None,
    ) -> str:
        _validate_nonempty(run_id, "bad_run_id", "run_id")
        if not isinstance(text, str) or not text.strip():
            raise _err("bad_question", "question text must be a non-empty string", run_id=run_id)
        if input is not None and input != "text":
            raise _err("bad_question", "question input must be 'text' or None", run_id=run_id)
        if isinstance(options, (str, bytes)) or not isinstance(options, (list, tuple)) or not options:
            raise _err("bad_question", "question options must be a non-empty list of strings", run_id=run_id)
        clean_opts: list[str] = []
        for opt in options:
            if not isinstance(opt, str) or not opt:
                raise _err("bad_question", "each question option must be a non-empty string", run_id=run_id)
            clean_opts.append(opt)
        if len(set(clean_opts)) != len(clean_opts):
            raise _err("bad_question", "duplicate question options", run_id=run_id)
        if question_id is None:
            seq = self._question_seq.get(run_id, 0) + 1
            self._question_seq[run_id] = seq
            qid = f"q{seq}"
        else:
            qid = _validate_nonempty(question_id, "bad_question_id", "question_id")
        wire_id = f"{run_id}:{qid}"
        payload: dict[str, Any] = {
            "v": PROTOCOL_VERSION,
            "type": "question",
            "id": wire_id,
            "text": text,
            "options": clean_opts,
        }
        if input == "text":
            payload["input"] = "text"
        sent = False
        timed_out_or_cancelled = False
        try:
            async with asyncio.timeout(timeout):
                async with self._request_lock:
                    self._check_run_cancelled(run_id)
                    if self._conn is None or not self._connected.is_set():
                        raise _err("not_connected", "no wallet page connected", run_id=run_id, question_id=qid)
                    fut: asyncio.Future[str] = asyncio.get_running_loop().create_future()
                    self._pending_questions[wire_id] = (tuple(clean_opts), input == "text", fut)
                    self._active_question_key = (run_id, wire_id)
                    try:
                        try:
                            sent = True
                            try:
                                await self._conn.send(json.dumps(payload))
                            except Exception as exc:
                                sent = False
                                raise _err(
                                    "not_connected",
                                    f"failed to send question to wallet page: {exc}",
                                    run_id=run_id,
                                    question_id=qid,
                                ) from exc
                            return await fut
                        except asyncio.CancelledError:
                            timed_out_or_cancelled = True
                            raise
                    finally:
                        self._pending_questions.pop(wire_id, None)
                        self._active_question_key = None
                        if sent and timed_out_or_cancelled:
                            await self._send_cancel(wire_id)
        except TimeoutError:
            raise _err(
                "timeout",
                "wallet page did not answer question in time",
                run_id=run_id,
                question_id=qid,
                timeout=timeout,
            ) from None

    def _build_payload(self, wire_id: str, run_id: str, node_id: str, sign_request: SignRequest) -> dict[str, Any]:
        auto_flag = bool(
            isinstance(sign_request.display, dict)
            and isinstance(sign_request.display.get("summary"), dict)
            and sign_request.display["summary"].get("auto_approved") is True
        )
        payload: dict[str, Any] = {
            "v": PROTOCOL_VERSION,
            "type": "request",
            "id": wire_id,
            "kind": sign_request.kind,
            "chain_id": sign_request.chain_id,
            "summary": sign_request.summary,
            "display": sign_request.display,
            "auto": auto_flag,
        }
        if sign_request.kind == "transaction":
            if not sign_request.tx:
                raise _err("bad_request", "transaction request without tx", run_id=run_id, node_id=node_id)
            payload["tx"] = sign_request.tx
        elif sign_request.kind == "typed_data":
            if not sign_request.typed_data:
                raise _err("bad_request", "typed_data request without typed_data", run_id=run_id, node_id=node_id)
            payload["typed_data"] = sign_request.typed_data
        else:
            raise _err("bad_request", f"unknown sign request kind {sign_request.kind!r}", run_id=run_id, node_id=node_id)
        return payload

    async def request(
        self,
        sign_request: SignRequest,
        node_id: str,
        run_id: str,
        timeout: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
    ) -> BridgeResult:
        _validate_nonempty(run_id, "bad_run_id", "run_id")
        _validate_nonempty(node_id, "bad_node_id", "node_id")

        cached = self._lookup_result(run_id, node_id, sign_request)
        if cached is not None:
            return cached

        if self._active_key == (run_id, node_id) and self._active_request != sign_request:
            raise _err(
                "request_changed",
                "SignRequest does not match pending request for this run_id and node_id",
                run_id=run_id,
                node_id=node_id,
            )

        wire_id = f"{run_id}:{node_id}"
        timed_out_entry = self._timed_out.get(wire_id)
        if timed_out_entry is not None and timed_out_entry.request != sign_request:
            raise _err(
                "request_changed",
                "SignRequest does not match timed-out request for this run_id and node_id",
                run_id=run_id,
                node_id=node_id,
            )

        payload = self._build_payload(wire_id, run_id, node_id, sign_request)
        sent = False
        timed_out_or_cancelled = False
        wallet_pending = False

        try:
            async with asyncio.timeout(timeout):
                async with self._request_lock:
                    self._check_run_cancelled(run_id)
                    cached = self._lookup_result(run_id, node_id, sign_request)
                    if cached is not None:
                        return cached
                    if self._conn is None or not self._connected.is_set():
                        raise _err("not_connected", "no wallet page connected", run_id=run_id, node_id=node_id)

                    fut: asyncio.Future[BridgeResult] = asyncio.get_running_loop().create_future()
                    self._pending[wire_id] = fut
                    self._active_key = (run_id, node_id)
                    self._active_request = sign_request.model_copy(deep=True)
                    self._active_wallet_pending = False
                    try:
                        try:
                            sent = True
                            try:
                                await self._conn.send(json.dumps(payload))
                            except Exception as exc:
                                sent = False
                                raise _err(
                                    "not_connected",
                                    f"failed to send request to wallet page: {exc}",
                                    run_id=run_id,
                                    node_id=node_id,
                                ) from exc
                            res = await fut
                        except asyncio.CancelledError:
                            timed_out_or_cancelled = True
                            raise
                    finally:
                        wallet_pending = self._active_wallet_pending
                        self._active_wallet_pending = False
                        self._pending.pop(wire_id, None)
                        self._active_key = None
                        self._active_request = None
                        if sent and timed_out_or_cancelled:
                            self._record_timed_out(wire_id, run_id, node_id, sign_request)
                            await self._send_cancel(wire_id)
        except TimeoutError:
            raise _err(
                "timeout",
                "wallet did not respond in time",
                run_id=run_id,
                node_id=node_id,
                timeout=timeout,
                wallet_pending=wallet_pending,
            ) from None

        if res.status in _FINAL_STATUSES:
            self._store_result(run_id, node_id, sign_request, res)
            self._timed_out.pop(wire_id, None)
        return res
