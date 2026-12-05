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
    - JSON protocol v1 messages ("hello", "pin_auth", "lock", "result", "prompt", "answer", "stop", "pong") from the page.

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
import json
import logging
import re
import secrets
import threading
from typing import Any, Callable, Literal, Optional, Sequence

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
MAX_DOC_BYTES = 15 * 1024 * 1024  # scans and phone photos are often 2-12 MB (was 2 MB)
MAX_PROMPT_MESSAGE_BYTES = MAX_ATTACHMENTS * (((MAX_DOC_BYTES + 2) // 3) * 4) + MAX_MESSAGE_BYTES
_ALLOWED_DOC_MIMES = frozenset(
    ("text/plain", "text/csv", "application/pdf", "image/png", "image/jpeg")
)
MAX_STORED_RUNS = 20
DEFAULT_BRIDGE_PORT = 8765
DEFAULT_REQUEST_TIMEOUT_SECONDS = 300.0
DEFAULT_ORIGINS = ("http://127.0.0.1:5173", "http://localhost:5173")
_STATUSES = ("success", "reverted", "rejected", "pending", "error")
_FINAL_STATUSES = frozenset(("success", "reverted", "rejected"))
_STATUS_PHASES = ("tagging", "planning", "checking", "running", "done", "error")
_PROMPT_KEYS = frozenset({"v", "type", "id", "text", "attachments", "reader", "preview", "ask_before_every", "rpc", "rpc_verify", "model", "cloud_model", "exchange", "search", "permit2_expiry"})
_LIST_MODELS_KEYS = frozenset({"v", "type", "request_id", "target", "api_key", "option_id"})
_TOKEN_LOOKUP_KEYS = frozenset({"v", "type", "request_id", "chain_id", "address"})
# Remembered composer choices (page -> app); ids are checked against the configured options.
_DEFAULTS_KEYS = frozenset(
    {"v", "type", "rpc", "model", "cloud_model", "exchange", "search", "rpc_verify", "preview", "reader", "wallet"}
)
_SETUP_KEYS = frozenset({
    "v",
    "type",
    "cloud_threshold",
    "cloud_planner_ask",
    "allow_remote_extractor",
    "ask_before_every_signing",
    "cloud_model",
    "model",
    "base_url",
    "timeout_seconds",
    "api_key",
    "clear_api_key",
    "search",
    "search_api_key",
    "clear_search_api_key",
    "ticket_code",
    "clear_ticket_code",
    "provider",
    "local_model",
    "permit_expiry_seconds",
    "permit_expiry_mode",
    "reasoning_effort",
    "policy_caps",
    "auto_approve_limit",
    "address_book",
    "blocklist",
    "enabled_tools",
    "address_book_chain_id",
    "planner_mode",
    "receipt_source",
    "network_mode",
    "own_ip_fallback",
    "add_token",
    "remove_token",
})
_TICKET_INFO_KEYS = frozenset({"active", "spent_recent", "spent_total", "window_seconds", "key_expires_at", "key_cost"})
_PIN_AUTH_KEYS = frozenset({"v", "type", "mode", "pin", "old_pin", "new_pin"})
_LOCK_KEYS = frozenset({"v", "type"})
_DOC_KEYS = frozenset({"kind", "mime", "data_b64"})
_DOC_OPTIONAL_KEYS = frozenset({"name"})


class BridgeResult(BaseModel):
    id: str
    status: Literal["success", "reverted", "rejected", "pending", "error"]
    hash: Optional[str] = None
    block_number: Optional[int] = None
    block_hash: Optional[str] = None
    receipt: dict[str, Any] = Field(default_factory=dict)
    signature: Optional[str] = None
    error: Optional[str] = None
    account: Optional[str] = None


class BridgeAttachment(BaseModel):
    kind: Literal["doc"]
    mime: Optional[str] = None
    data: Optional[bytes] = Field(default=None, repr=False)
    name: Optional[str] = None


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
    search: Optional[str] = None
    # Unix time the Permit2 permission ends, picked on the page for this request ("Set every time").
    permit2_expiry: Optional[int] = None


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
        if o.get("helios") is False:
            entry["helios"] = False  # the node cannot be verified with Helios (no recent eth_getProof)
        if o.get("tor") is False:
            entry["tor"] = False  # the node doesn't work over Tor (skips Tor attempts, asks once per prompt)
        out.append(entry)
    return out


def _sanitize_model_options(options: Optional[Sequence[dict[str, Any]]]) -> Optional[list[dict[str, Any]]]:
    if options is None:
        return None
    out: list[dict[str, Any]] = []
    for o in options:
        entry: dict[str, Any] = {"id": str(o["id"]), "label": str(o["label"]), "kind": str(o["kind"])}
        if o.get("tor") is False:
            entry["tor"] = False
        out.append(entry)
    return out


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


def _sanitize_search_options(options: Optional[Sequence[dict[str, Any]]]) -> Optional[list[dict[str, Any]]]:
    if options is None:
        return None
    out: list[dict[str, Any]] = []
    for o in options:
        kind = str(o["kind"])
        available = bool(o.get("available", True))
        entry: dict[str, Any] = {
            "id": str(o["id"]),
            "label": str(o["label"]),
            "kind": kind,
            "available": available,
        }
        if kind == "tavily":
            entry["has_key"] = bool(o.get("has_key", available))
            if isinstance(o.get("key_source"), str) and o["key_source"] in ("session", "saved", "keystore", "env", "none"):
                entry["key_source"] = o["key_source"]
        if o.get("reason") is not None:
            entry["reason"] = str(o["reason"])
        out.append(entry)
    return out


class BridgeServer:
    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = DEFAULT_BRIDGE_PORT,
        allowed_origins: tuple[str, ...] = DEFAULT_ORIGINS,
        max_runs: int = MAX_STORED_RUNS,
        cloud_reader_available: Optional[bool] = None,
        rpc_options: Optional[Sequence[dict[str, Any]]] = None,
        rpc_default: Optional[str] = None,
        model_options: Optional[Sequence[dict[str, Any]]] = None,
        model_default: Optional[str] = None,
        cloud_model_default: Optional[str] = None,
        exchange_options: Optional[Sequence[dict[str, Any]]] = None,
        exchange_default: Optional[str] = None,
        search_options: Optional[Sequence[dict[str, Any]]] = None,
        search_default: Optional[str] = None,
        ask_before_every_signing: Optional[bool] = None,
        pin_required: bool = False,
    ):
        if host != "127.0.0.1":
            raise _err("non_loopback_host", "bridge only binds to 127.0.0.1", host=host)
        if max_runs < 1:
            raise _err("bad_config", "max_runs must be >= 1", max_runs=max_runs)
        self.host = host
        self.port = port
        self.allowed_origins = tuple(allowed_origins)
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
        # Which page prompt each run answers: every status carries it, so the page can tell a
        # stale run (one it cleared, or one from before a reconnect) from the prompt it is waiting for.
        self._last_dequeued_prompt_id: Optional[str] = None
        self._queued_prompt_id: Optional[str] = None
        self._run_prompt_ids: dict[str, str] = {}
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
        self._search_options: Optional[list[dict[str, Any]]] = _sanitize_search_options(search_options)
        self._search_default: Optional[str] = str(search_default) if search_default is not None else None
        self._ask_before_every_signing: Optional[bool] = (
            bool(ask_before_every_signing) if ask_before_every_signing is not None else None
        )
        self._setup_handler: Optional[Callable[[dict[str, Any]], str]] = None
        self._defaults_handler: Optional[Callable[[dict[str, Any]], str]] = None
        self._models_handler: Optional[Callable[[dict[str, Any]], list[dict[str, Any]]]] = None
        # Set once the app session registers its model-list handler (after the PIN unlocks the settings).
        self._models_handler_ready = threading.Event()
        self._token_lookup_handler: Optional[Callable[[dict[str, Any]], dict[str, Any]]] = None
        self._runtime_setup: Optional[dict[str, Any]] = None
        self._pin_required: bool = bool(pin_required)
        self._pin_configured: Optional[bool] = None
        self._pin_verified: bool = False
        self._session_id: Optional[str] = None
        self._in_pin_auth: bool = False
        self._pin_handler: Optional[Callable[[dict[str, Any]], tuple[bool, str, bool]]] = None

    # ---------- lifecycle ----------
    def page_url(self, page_origin: str | None = None) -> str:
        origin = (page_origin or self.allowed_origins[0]).rstrip("/")
        if self.port != DEFAULT_BRIDGE_PORT:
            return f"{origin}/?port={self.port}"
        return origin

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
        self._pin_verified = False
        self._session_id = None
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
            origin = request.headers.get("Origin", "")
            origin_ok = origin in self.allowed_origins
            busy = self._conn is not None
            ok = origin_ok and not busy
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
            self._pin_verified = False
            self._session_id = None
            if self._active_run_id is not None:
                self._cancel_active_run("not_connected", "wallet page disconnected", send_cancel=False)
            elif self._last_dequeued_prompt_id is not None:
                self._cancel_active_run("not_connected", "wallet page disconnected", send_cancel=False)
                self._drain_pending_prompts()
            elif self._run_active or not self._prompt_queue.empty():
                self._run_active = False
                self._run_account = None
                self._run_chain_id = None
                self._run_cancel_reason = None
                self._drain_pending_prompts()

    def _drain_pending_prompts(self) -> list[str]:
        drained: list[str] = []
        while True:
            try:
                item = self._prompt_queue.get_nowait()
            except Exception:
                break
            if item is None:
                self._prompt_queue.put_nowait(None)
                break
            drained.append(item.id)
        self._queued_prompt_id = None
        return drained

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
        if self._needs_pin_verification():
            payload: dict[str, Any] = {
                "v": PROTOCOL_VERSION,
                "type": "hello",
                "locked": True,
            }
            if self._pin_configured is not None:
                payload["pin_configured"] = self._pin_configured
            return payload
        if (
            self._cloud_reader_available is None
            and self._rpc_options is None
            and self._model_options is None
            and self._exchange_options is None
            and self._search_options is None
            and self._ask_before_every_signing is None
            and self._runtime_setup is None
            and self._pin_configured is None
            and not self._pin_required
        ):
            return None
        payload = {
            "v": PROTOCOL_VERSION,
            "type": "hello",
        }
        if self._pin_required or self._pin_configured is not None:
            payload["locked"] = False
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
        if self._search_options is not None:
            payload["search_options"] = [dict(o) for o in self._search_options]
        if self._search_default is not None:
            payload["search_default"] = self._search_default
        if self._ask_before_every_signing is not None:
            payload["ask_before_every_signing"] = self._ask_before_every_signing
        if self._runtime_setup is not None:
            payload["cloud_setup"] = dict(self._runtime_setup)
        if self._pin_configured is not None:
            payload["pin_configured"] = self._pin_configured
        return payload

    def _send_hello_reply(self) -> None:
        payload = self._hello_reply_payload()
        if payload is not None:
            self._schedule_send(payload)

    def _push_hello_reply(self) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        if self._loop_thread_id == threading.get_ident():
            self._send_hello_reply()
        else:
            try:
                loop.call_soon_threadsafe(self._send_hello_reply)
            except RuntimeError:
                pass

    def set_cloud_reader_available(self, available: bool) -> None:
        """Record whether cloud reading is configured and notify a connected page."""
        self._cloud_reader_available = bool(available)
        self._push_hello_reply()

    def set_models_handler(self, handler: Callable[[dict[str, Any]], list[dict[str, Any]]]) -> None:
        """Register the model-list handler (it fetches from the provider; runs off the event loop)."""
        self._models_handler = handler
        self._models_handler_ready.set()

    def set_token_lookup_handler(self, handler: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
        """Register the ERC-20 token-lookup handler (reads RPC off the event loop)."""
        self._token_lookup_handler = handler

    def set_defaults_handler(self, handler: Callable[[dict[str, Any]], str]) -> None:
        """Register the handler that remembers the page's composer choices (no secrets)."""
        self._defaults_handler = handler

    def _send_defaults_result(self, ok: bool, message: str) -> None:
        self._schedule_send({"v": PROTOCOL_VERSION, "type": "defaults_result", "ok": bool(ok), "message": message[:300]})

    def set_setup_handler(self, handler: Callable[[dict[str, Any]], str]) -> None:
        """Register the temporary page-setup handler. The handler must not log secrets."""
        self._setup_handler = handler

    def set_runtime_setup(
        self,
        *,
        cloud_threshold: int,
        cloud_planner_ask: bool,
        allow_remote_extractor: bool,
        ask_before_every_signing: bool,
        models: Sequence[dict[str, Any]],
        policy_caps: Optional[dict[str, dict[str, str]]] = None,
        auto_approve_limit: Optional[dict[str, str]] = None,
        local_models: Optional[Sequence[dict[str, Any]]] = None,
        permit_expiry_seconds: Optional[int] = None,
        max_permit_deadline_seconds: Optional[int] = None,
        permit_expiry_mode: Optional[str] = None,
        address_book: Optional[dict[str, str]] = None,
        address_books: Optional[dict[int, dict[str, str]]] = None,
        blocklist: Optional[list[str]] = None,
        planner_mode: Optional[str] = None,
        receipt_source: Optional[str] = None,
        network: Optional[dict[str, Any]] = None,
        tokens: Optional[dict[str, Sequence[dict[str, Any]]]] = None,
        helios: Optional[dict[str, Any]] = None,
        page_defaults: Optional[dict[str, Any]] = None,
        tools: Optional[Sequence[dict[str, Any]]] = None,
    ) -> None:
        """Publish non-secret cloud setup values and notify a connected page."""
        safe_models: list[dict[str, Any]] = []
        for item in models:
            safe_models.append(
                {
                    "id": str(item["id"]),
                    "label": str(item["label"]),
                    "kind": str(item["kind"]),
                    "base_url": str(item["base_url"]),
                    "model": str(item["model"]),
                    "timeout_seconds": item["timeout_seconds"],
                    "key_set": bool(item.get("key_set")),
                    "active_tickets": (
                        int(item["active_tickets"])
                        if isinstance(item.get("active_tickets"), int)
                        and not isinstance(item.get("active_tickets"), bool)
                        else None
                    ),
                    "reasoning_effort": (
                        str(item["reasoning_effort"])
                        if isinstance(item.get("reasoning_effort"), str) and item["reasoning_effort"]
                        else None
                    ),
                    "efforts": (
                        [str(e) for e in item["efforts"] if isinstance(e, str)]
                        if isinstance(item.get("efforts"), (list, tuple))
                        else []
                    ),
                    **({"tor": False} if item.get("tor") is False else {}),
                    # OA chat ticket counts and the live key lease's end time (numbers only, no ticket or key).
                    **(
                        {
                            "tickets": {
                                k: int(v)
                                for k, v in item["tickets"].items()
                                if k in _TICKET_INFO_KEYS and isinstance(v, (int, float)) and not isinstance(v, bool)
                            }
                        }
                        if isinstance(item.get("tickets"), dict)
                        else {}
                    ),
                }
            )
        runtime_setup: dict[str, Any] = {
            "cloud_threshold": int(cloud_threshold),
            "cloud_planner_ask": bool(cloud_planner_ask),
            "allow_remote_extractor": bool(allow_remote_extractor),
            "ask_before_every_signing": bool(ask_before_every_signing),
            "models": safe_models,
        }
        if isinstance(permit_expiry_seconds, int) and not isinstance(permit_expiry_seconds, bool):
            runtime_setup["permit_expiry_seconds"] = permit_expiry_seconds
        if isinstance(max_permit_deadline_seconds, int) and not isinstance(max_permit_deadline_seconds, bool):
            runtime_setup["max_permit_deadline_seconds"] = max_permit_deadline_seconds
        if permit_expiry_mode in ("default", "ask"):
            runtime_setup["permit_expiry_mode"] = permit_expiry_mode
        if local_models is not None:
            def _num(v: Any) -> Any:
                return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None

            runtime_setup["local_models"] = [
                {
                    "id": str(item["id"]),
                    "label": str(item["label"]),
                    "base_url": str(item["base_url"]),
                    "model": str(item["model"]),
                    "temperature": _num(item.get("temperature")),
                    "effective_temperature": _num(item.get("effective_temperature")),
                    "top_p": _num(item.get("top_p")),
                    "max_tokens": _num(item.get("max_tokens")),
                    "repeat_penalty": _num(item.get("repeat_penalty")),
                    "n_ctx": _num(item.get("n_ctx")),
                }
                for item in local_models
            ]
        if policy_caps is not None:
            runtime_setup["policy_caps"] = {
                str(sym): {
                    "per_request": str(vals["per_request"]),
                    "per_recipient": str(vals["per_recipient"]),
                }
                for sym, vals in policy_caps.items()
            }
        if auto_approve_limit is not None:
            runtime_setup["auto_approve_limit"] = {
                str(sym): str(val) for sym, val in auto_approve_limit.items()
            }
        if address_book is not None:
            runtime_setup["address_book"] = {
                str(name): str(addr) for name, addr in address_book.items()
            }
        if address_books:
            # Per-network books; the page shows the one for the wallet's chain.
            runtime_setup["address_books"] = {
                str(int(cid)): {str(name): str(addr) for name, addr in book.items()}
                for cid, book in address_books.items()
            }
        if blocklist is not None:
            # Settings -> Blocklist: addresses a request may never contain.
            runtime_setup["blocklist"] = [str(addr) for addr in blocklist]
        if planner_mode in ("local", "cloud"):
            runtime_setup["planner_mode"] = planner_mode
        if receipt_source in ("wallet", "public"):
            runtime_setup["receipt_source"] = receipt_source
        if isinstance(network, dict):
            # FIX44: mode, own-IP fallback, SOCKS address and whether Tor answered. No secrets.
            runtime_setup["network"] = {
                k: network[k] for k in ("mode", "own_ip_fallback", "socks", "tor_ok", "tor_detail") if k in network
            }
        if isinstance(helios, dict) and isinstance(helios.get("ok"), bool):
            # Whether the Helios binary can run here, checked at start-up. No secrets.
            runtime_setup["helios"] = {"ok": helios["ok"], "detail": str(helios.get("detail", ""))[:300]}
        if tokens is not None:
            safe_tokens: dict[str, list[dict[str, Any]]] = {}
            for cid, items in tokens.items():
                safe_list: list[dict[str, Any]] = []
                for item in items:
                    safe_list.append(
                        {
                            "symbol": str(item["symbol"]),
                            "address": str(item["address"]) if item.get("address") is not None else None,
                            "decimals": int(item["decimals"]),
                            "name": str(item.get("name") or ""),
                            "builtin": bool(item.get("builtin", False)),
                        }
                    )
                safe_tokens[str(cid)] = safe_list
            runtime_setup["tokens"] = safe_tokens
        if page_defaults:
            # Remembered composer switches (Helios verify, preview).
            runtime_setup["page_defaults"] = {
                str(k): v
                for k, v in page_defaults.items()
                if isinstance(v, bool)
                or (k == "reader" and v in ("local", "cloud"))
                or (k == "wallet" and isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9._-]{1,80}", v) is not None)
            }
        if tools is not None:
            # Settings -> Tools: names, kinds, short descriptions and on/off state only.
            runtime_setup["tools"] = [
                {
                    "name": str(t["name"])[:64],
                    "kind": str(t.get("kind") or "")[:16],
                    "description": str(t.get("description") or "")[:400],
                    "enabled": bool(t.get("enabled", True)),
                }
                for t in tools
                if isinstance(t, dict) and isinstance(t.get("name"), str)
            ]
        self._runtime_setup = runtime_setup
        self._push_hello_reply()

    def _send_model_list(
        self,
        request_id: str,
        target: str,
        ok: bool,
        models: list[dict[str, Any]],
        message: str,
        *,
        code: Optional[str] = None,
    ) -> None:
        payload: dict[str, Any] = {
            "v": PROTOCOL_VERSION,
            "type": "model_list",
            "request_id": request_id,
            "target": target,
            "ok": bool(ok),
            "models": models,
            "message": message[:300],
        }
        if code is not None:
            payload["code"] = code
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(self._schedule_send, payload)
        except RuntimeError:
            pass

    def _run_list_models(
        self,
        handler: Optional[Callable[[dict[str, Any]], list[dict[str, Any]]]],
        msg: dict[str, Any],
        *,
        wait_seconds: float = 30.0,
    ) -> None:
        request_id, target = msg["request_id"], msg["target"]
        if handler is None:
            self._models_handler_ready.wait(wait_seconds)
            handler = self._models_handler
            if handler is None:
                self._send_model_list(
                    request_id, target, False, [], "The app is still starting. Open this list again in a moment."
                )
                return
        try:
            models = handler(msg)
        except ModuleError as exc:
            self._send_model_list(request_id, target, False, [], exc.message)
            return
        except Exception:
            log.warning("bridge: list_models failed")
            self._send_model_list(request_id, target, False, [], "Could not load the model list.")
            return
        self._send_model_list(request_id, target, True, models, f"{len(models)} models")

    def _send_token_info(
        self,
        request_id: str,
        ok: bool,
        *,
        token: Optional[dict[str, Any]] = None,
        code: Optional[str] = None,
        message: Optional[str] = None,
    ) -> None:
        payload: dict[str, Any] = {
            "v": PROTOCOL_VERSION,
            "type": "token_info",
            "request_id": request_id,
            "ok": bool(ok),
        }
        if ok and token is not None:
            payload["token"] = {
                "chain_id": int(token["chain_id"]),
                "address": str(token["address"]),
                "symbol": str(token["symbol"]),
                "name": str(token.get("name") or ""),
                "decimals": int(token["decimals"]),
            }
        else:
            if code is not None:
                payload["code"] = str(code)
            if message is not None:
                payload["message"] = str(message)[:300]
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(self._schedule_send, payload)
        except RuntimeError:
            pass

    def _run_token_lookup(self, handler: Callable[[dict[str, Any]], dict[str, Any]], msg: dict[str, Any]) -> None:
        request_id = msg["request_id"]
        try:
            token = handler(msg)
        except ModuleError as exc:
            self._send_token_info(request_id, False, code=exc.code, message=exc.message)
            return
        except Exception:
            log.warning("bridge: token_lookup failed")
            self._send_token_info(request_id, False, code="rpc_error", message="Could not look up token.")
            return
        self._send_token_info(request_id, True, token=token)

    def _send_setup_result(self, ok: bool, message: str, *, code: Optional[str] = None) -> None:
        payload: dict[str, Any] = {
            "v": PROTOCOL_VERSION,
            "type": "setup_result",
            "ok": bool(ok),
            "message": message[:300],
        }
        if code is not None:
            payload["code"] = code
        self._schedule_send(payload)

    def set_pin_configured(self, configured: bool) -> None:
        """Record whether a pincode hash is configured and notify a connected page."""
        self._pin_configured = bool(configured)
        if not self._in_pin_auth:
            self._push_hello_reply()

    def set_pin_handler(self, handler: Callable[[dict[str, Any]], tuple[bool, str, bool]]) -> None:
        """Register the pincode setup/login handler. Must never log the raw PIN."""
        self._pin_handler = handler

    def _send_pin_result(self, ok: bool, message: str, pin_configured: Optional[bool]) -> None:
        payload: dict[str, Any] = {
            "v": PROTOCOL_VERSION,
            "type": "pin_result",
            "ok": bool(ok),
            "message": message[:300],
        }
        if pin_configured is not None:
            payload["pin_configured"] = bool(pin_configured)
        self._schedule_send(payload)

    def _needs_pin_verification(self) -> bool:
        return (self._pin_required or self._pin_configured is True) and not self._pin_verified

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
        search_options: Optional[Sequence[dict[str, Any]]] = None,
        search_default: Optional[str] = None,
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
        self._search_options = _sanitize_search_options(search_options)
        self._search_default = str(search_default) if search_default is not None else None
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

    def _send_prompt_error(
        self,
        code: str,
        message: str,
        *,
        run: str = "",
        prompt: Optional[str] = None,
    ) -> None:
        payload: dict[str, Any] = {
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
        if prompt is not None:
            payload["prompt"] = prompt
        self._schedule_send(payload)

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
                name = item.get("name") or item.get("filename")
                if name is not None and isinstance(name, str) and name.strip().lower().endswith((".md", ".markdown")):
                    return [], (
                        "unsupported_attachment_type",
                        f"unsupported attachment type: {name}",
                    )
                keys = set(item.keys())
                if not _DOC_KEYS <= keys or keys - _DOC_KEYS - _DOC_OPTIONAL_KEYS:
                    return [], ("bad_prompt", "doc attachment has invalid fields")
                raw_name = item.get("name")
                if raw_name is not None and not isinstance(raw_name, str):
                    return [], ("bad_prompt", "doc attachment name must be a string")
                stored_name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else None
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
                parsed.append(
                    BridgeAttachment(kind="doc", mime=mime.strip(), data=raw_bytes, name=stored_name)
                )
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
                    elif self._last_dequeued_prompt_id is not None:
                        self._cancel_active_run(
                            "not_connected",
                            "wallet disconnected",
                            send_cancel=True,
                        )
                        self._drain_pending_prompts()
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
                    if self._active_run_id is not None:
                        self._cancel_active_run(
                            "wallet_changed",
                            "wallet account or chain changed during run",
                            send_cancel=True,
                        )
                    else:
                        drained = self._drain_pending_prompts()
                        if drained:
                            self._run_active = False
                            self._run_account = None
                            self._run_chain_id = None
                            self._run_cancel_reason = None
                            self._send_prompt_error(
                                "wallet_changed",
                                "wallet account or chain changed during run",
                                run="",
                                prompt=drained[-1],
                            )
                        else:
                            # Prompt was just dequeued by next_prompt() before begin_run():
                            # record the cancel reason so begin_run() preserves it and cancels before planning.
                            self._cancel_active_run(
                                "wallet_changed",
                                "wallet account or chain changed during run",
                                send_cancel=True,
                            )
            elif t == "pin_auth":
                if not set(msg.keys()).issubset(_PIN_AUTH_KEYS):
                    log.warning("bridge: pin_auth with unexpected fields rejected")
                    self._send_pin_result(False, "Invalid pincode request.", self._pin_configured)
                    return
                pin_handler = self._pin_handler
                if pin_handler is None:
                    self._send_pin_result(False, "Pincode check is not available.", self._pin_configured)
                    return
                if msg.get("mode") == "change" and self._needs_pin_verification():
                    self._send_pin_result(False, "Enter your pincode before changing your password.", self._pin_configured)
                    return
                self._in_pin_auth = True
                try:
                    ok, note, configured = pin_handler(msg)
                except ModuleError as exc:
                    self._send_pin_result(False, exc.message, self._pin_configured)
                    return
                except Exception:
                    log.warning("bridge: pin_auth failed")
                    self._send_pin_result(False, "Pincode check failed.", self._pin_configured)
                    return
                finally:
                    self._in_pin_auth = False
                was_verified = self._pin_verified
                self._pin_configured = bool(configured)
                if ok and msg.get("mode") != "change":
                    self._pin_verified = True
                    if not was_verified:
                        self._session_id = secrets.token_urlsafe(32)
                self._send_pin_result(
                    bool(ok),
                    note if isinstance(note, str) and note.strip() else ("Verified." if ok else "Pincode rejected."),
                    self._pin_configured,
                )
                if ok and not was_verified and msg.get("mode") != "change":
                    self._send_hello_reply()
            elif self._needs_pin_verification():
                if t == "setup":
                    self._send_setup_result(
                        False,
                        "Enter your pincode before changing settings.",
                        code="pin_required",
                    )
                    return
                if t == "list_models":
                    rid_raw, target_raw = msg.get("request_id"), msg.get("target")
                    if (
                        isinstance(rid_raw, str)
                        and 0 < len(rid_raw) <= 64
                        and isinstance(target_raw, str)
                        and 0 < len(target_raw) <= 64
                    ):
                        self._send_model_list(
                            rid_raw,
                            target_raw,
                            False,
                            [],
                            "Enter your pincode first.",
                            code="pin_required",
                        )
                        return
                if t == "token_lookup":
                    rid_raw = msg.get("request_id")
                    if isinstance(rid_raw, str) and 0 < len(rid_raw) <= 64:
                        self._send_token_info(
                            rid_raw,
                            False,
                            code="pin_required",
                            message="Enter your pincode first.",
                        )
                        return
                self._send_prompt_error(
                    "pin_required",
                    "Enter your pincode before running a request."
                    if t == "prompt"
                    else "Enter your pincode first.",
                )
                return
            elif t == "lock":
                if not set(msg.keys()).issubset(_LOCK_KEYS):
                    log.warning("bridge: lock with unexpected fields dropped")
                    return
                self._pin_verified = False
                self._session_id = None
                if self._active_run_id is not None:
                    self._cancel_active_run("run_stopped", "session locked by user", send_cancel=True)
                elif self._last_dequeued_prompt_id is not None:
                    self._cancel_active_run("run_stopped", "session locked by user", send_cancel=True)
                    self._drain_pending_prompts()
                elif self._run_active or not self._prompt_queue.empty():
                    self._run_active = False
                    self._run_account = None
                    self._run_chain_id = None
                    self._run_cancel_reason = None
                    self._drain_pending_prompts()
                self._send_hello_reply()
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
                permit2_expiry_val: Optional[int] = None
                if "permit2_expiry" in msg:
                    raw_p2 = msg.get("permit2_expiry")
                    if isinstance(raw_p2, bool) or not isinstance(raw_p2, int) or raw_p2 <= 0:
                        log.warning("bridge: prompt with invalid permit2_expiry rejected")
                        self._send_prompt_error("bad_prompt", "prompt permit2_expiry must be a positive whole number")
                        return
                    permit2_expiry_val = raw_p2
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
                        cloud_ids = {o["id"] for o in self._model_options if o["kind"] in ("cloud", "oa")}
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
                search_val: Optional[str] = None
                if "search" in msg:
                    raw_search = msg.get("search")
                    if not isinstance(raw_search, str) or not raw_search.strip():
                        log.warning("bridge: prompt with invalid search rejected")
                        self._send_prompt_error("bad_prompt", "prompt search must be a non-empty string")
                        return
                    search_val = raw_search.strip()
                    if self._search_options is not None and search_val not in {o["id"] for o in self._search_options}:
                        log.warning("bridge: prompt with unknown search rejected")
                        self._send_prompt_error("bad_prompt", f"unknown search option: {search_val!r}")
                        return
                if self._needs_pin_verification():
                    self._send_prompt_error("pin_required", "Enter your pincode before running a request.")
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
                self._queued_prompt_id = pid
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
                        search=search_val,
                        permit2_expiry=permit2_expiry_val,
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
                if not self._run_active:
                    log.warning("bridge: stop for unknown/inactive run dropped")
                    return
                if self._active_run_id is not None:
                    active_prompt_id = self._run_prompt_ids.get(self._active_run_id)
                    if rid != self._active_run_id and rid != active_prompt_id:
                        log.warning("bridge: stop for unknown/inactive run dropped")
                        return
                    self._cancel_active_run("run_stopped", "run stopped by user", send_cancel=True)
                elif rid == self._queued_prompt_id or rid == self._last_dequeued_prompt_id:
                    drained = self._drain_pending_prompts()
                    if drained:
                        self._run_active = False
                        self._run_account = None
                        self._run_chain_id = None
                        self._run_cancel_reason = None
                        self._send_prompt_error("stopped", "run stopped by user", run="", prompt=drained[-1])
                    else:
                        self._cancel_active_run("run_stopped", "run stopped by user", send_cancel=True)
                else:
                    log.warning("bridge: stop for unknown/inactive run dropped")
                    return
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
                block_number: Optional[int] = None
                if "block_number" in msg and msg["block_number"] is not None:
                    raw_bn = msg["block_number"]
                    if isinstance(raw_bn, bool) or not isinstance(raw_bn, int) or raw_bn < 0:
                        log.warning("bridge: bad block_number dropped")
                        return
                    block_number = raw_bn
                block_hash: Optional[str] = None
                if "block_hash" in msg and msg["block_hash"] is not None:
                    raw_bh = msg["block_hash"]
                    if (
                        not isinstance(raw_bh, str)
                        or len(raw_bh) != 66
                        or not raw_bh.startswith(("0x", "0X"))
                        or not all(c in "0123456789abcdefABCDEF" for c in raw_bh[2:])
                    ):
                        log.warning("bridge: bad block_hash dropped")
                        return
                    block_hash = raw_bh
                receipt = msg.get("receipt")
                res = BridgeResult(
                    id=rid,
                    status=status,
                    hash=msg.get("hash") if isinstance(msg.get("hash"), str) else None,
                    block_number=block_number,
                    block_hash=block_hash,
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
            elif t == "list_models":
                rid_raw, target_raw = msg.get("request_id"), msg.get("target")
                if (
                    not set(msg.keys()).issubset(_LIST_MODELS_KEYS)
                    or not isinstance(rid_raw, str)
                    or not 0 < len(rid_raw) <= 64
                    or not isinstance(target_raw, str)
                    or not 0 < len(target_raw) <= 64
                ):
                    log.warning("bridge: bad list_models rejected")
                    return
                if self._needs_pin_verification():
                    self._send_model_list(rid_raw, target_raw, False, [], "Enter your pincode first.")
                    return
                # Network call: keep it off the event loop. Right after the PIN the app session may still
                # be loading the settings; the worker waits for it instead of failing the request.
                threading.Thread(
                    target=self._run_list_models, args=(None, dict(msg)), daemon=True, name="list-models"
                ).start()
            elif t == "token_lookup":
                rid_raw = msg.get("request_id")
                cid_raw = msg.get("chain_id")
                addr_raw = msg.get("address")
                if (
                    not set(msg.keys()).issubset(_TOKEN_LOOKUP_KEYS)
                    or not isinstance(rid_raw, str)
                    or not 0 < len(rid_raw) <= 64
                    or isinstance(cid_raw, bool)
                    or not isinstance(cid_raw, int)
                    or cid_raw <= 0
                    or not isinstance(addr_raw, str)
                    or not 0 < len(addr_raw) <= 128
                ):
                    log.warning("bridge: bad token_lookup rejected")
                    return
                if self._needs_pin_verification():
                    self._send_token_info(rid_raw, False, code="pin_required", message="Enter your pincode first.")
                    return
                lookup_handler = self._token_lookup_handler
                if lookup_handler is None:
                    self._send_token_info(rid_raw, False, code="rpc_error", message="Token lookup is not available.")
                    return
                # RPC call: keep it off the event loop.
                threading.Thread(
                    target=self._run_token_lookup,
                    args=(lookup_handler, dict(msg)),
                    daemon=True,
                    name="token-lookup",
                ).start()
            elif t == "defaults":
                if set(msg.keys()) - _DEFAULTS_KEYS:
                    log.warning("bridge: defaults with unexpected fields rejected")
                    self._send_defaults_result(False, "defaults has unexpected fields")
                    return
                if self._needs_pin_verification():
                    self._send_defaults_result(False, "Enter your pincode first.")
                    return
                defaults_handler = self._defaults_handler
                if defaults_handler is None:
                    self._send_defaults_result(False, "remembering choices is not available")
                    return
                try:
                    note = defaults_handler(dict(msg))
                except ModuleError as exc:
                    self._send_defaults_result(False, exc.message)
                    return
                except Exception:  # noqa: BLE001
                    log.warning("bridge: saving the composer choices failed")
                    self._send_defaults_result(False, "saving the choices failed")
                    return
                self._send_defaults_result(True, note)
            elif t == "setup":
                extra_keys = sorted(str(k) for k in set(msg.keys()) - _SETUP_KEYS)
                if extra_keys:
                    shown = ", ".join(extra_keys[:6]) + ("..." if len(extra_keys) > 6 else "")
                    log.warning("bridge: setup with unexpected fields rejected: %s", shown)
                    self._send_setup_result(
                        False,
                        f"setup has unexpected fields: {shown}. Restart the access layer server if you updated the UI.",
                    )
                    return
                if self._needs_pin_verification():
                    self._send_setup_result(False, "Enter your pincode before changing settings.", code="pin_required")
                    return
                if self._run_active:
                    self._send_setup_result(False, "a run is already active")
                    return
                handler = self._setup_handler
                if handler is None:
                    self._send_setup_result(False, "setup is not available")
                    return
                try:
                    note = handler(msg)
                except ModuleError as exc:
                    self._send_setup_result(False, exc.message, code=exc.code)
                    return
                except Exception:
                    log.warning("bridge: setup failed")
                    self._send_setup_result(False, "setup failed")
                    return
                self._send_setup_result(True, note if isinstance(note, str) and note.strip() else "Saved.")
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
        prev_active_run_id = self._active_run_id
        self._run_active = True
        self._active_run_id = run_id
        if self._last_dequeued_prompt_id is not None:
            self._run_prompt_ids[run_id] = self._last_dequeued_prompt_id
            self._last_dequeued_prompt_id = None
            while len(self._run_prompt_ids) > 32:  # runs that never sent done/error
                self._run_prompt_ids.pop(next(iter(self._run_prompt_ids)))
        if prev_active_run_id is not None:
            self._run_cancel_reason = None
        if account is not None:
            self._run_account = account
        elif self._run_account is None:
            self._run_account = self.account
        if chain_id is not None:
            self._run_chain_id = chain_id
        elif self._run_chain_id is None:
            self._run_chain_id = self.chain_id
        # If the wallet switched while the prompt was between next_prompt() and begin_run(),
        # cancel immediately so it never runs against a different account or chain.
        if (
            self._run_cancel_reason is None
            and self.account is not None
            and self.chain_id is not None
            and self._run_account is not None
            and self._run_chain_id is not None
            and (self.account.lower() != self._run_account.lower() or self.chain_id != self._run_chain_id)
        ):
            self._run_cancel_reason = ("wallet_changed", "wallet account or chain changed during run")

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
        self._queued_prompt_id = None
        self._last_dequeued_prompt_id = item.id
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
        prompt_id = self._run_prompt_ids.get(run_id)
        if prompt_id is not None:
            payload["prompt"] = prompt_id
        if phase in ("done", "error"):
            self._run_prompt_ids.pop(run_id, None)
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

    async def send_run_record(self, run_id: str, record: dict[str, Any]) -> None:
        _validate_nonempty(run_id, "bad_run_id", "run_id")
        payload = {
            "v": PROTOCOL_VERSION,
            "type": "run_record",
            "run": run_id,
            "record": record,
        }
        if self._conn is None:
            log.warning("bridge: run_record dropped (no connection)")
            return
        await self._send_json(payload)

    async def question(
        self,
        text: str,
        options: Sequence[str],
        run_id: str,
        timeout: Optional[float] = DEFAULT_REQUEST_TIMEOUT_SECONDS,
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
                    if self._needs_pin_verification():
                        raise _err("pin_required", "session is locked", run_id=run_id, question_id=qid)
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
        run_account = self._run_account if self._run_account is not None else self.account
        if run_account is not None:
            payload["account"] = run_account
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
                    if self._needs_pin_verification():
                        raise _err("pin_required", "session is locked", run_id=run_id, node_id=node_id)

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
