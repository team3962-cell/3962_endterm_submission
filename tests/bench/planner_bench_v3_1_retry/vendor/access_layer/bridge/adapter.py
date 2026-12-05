"""Synchronous executor and session adapters for BridgeServer.

Purpose:
    Run BridgeServer's asyncio event loop in a daemon thread and expose blocking
    interfaces for the DAG executor (BridgeSubmitter, single-run) and the
    interactive app loop (BridgeSession, multi-run with prompts/status/questions).

Inputs:
    - BridgeServer instance, optional run_id, and default request/question timeout.
    - node_id and SignRequest passed to submit().
    - text and options passed to BridgeSession.ask_question().

Outputs:
    - wait_connected(timeout) -> connected wallet account address (str).
    - submit(...) -> plain dict with at least status, hash, receipt, signature, error.
    - BridgeSession.next_prompt() -> BridgePrompt.
    - BridgeSession.ask_question(...) -> chosen option str, or None on timeout.

Failure codes (ModuleError with module="bridge"):
    - bad_run_id: missing, non-string, or empty run_id.
    - start_failed: BridgeServer.start() raised an error.
    - not_started: adapter method called when not running.
    - Propagates non-timeout ModuleError from BridgeServer (e.g. not_connected,
      request_changed, bad_request, run_stopped, wallet_changed, stopped).
      Timeout and chain mismatch return an error dict in submit() or None in ask_question().
"""
from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any, Optional, Sequence

from access_layer.core.contracts import SignRequest
from access_layer.core.errors import ModuleError

from .server import BridgePrompt, BridgeServer, DEFAULT_REQUEST_TIMEOUT_SECONDS

log = logging.getLogger("access_layer.bridge")


def _error_dict(error: str, *, wallet_pending: Optional[bool] = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "status": "error",
        "hash": None,
        "receipt": {},
        "signature": None,
        "error": error,
    }
    if wallet_pending is not None:
        out["wallet_pending"] = wallet_pending
    return out


class _BridgeLoopRunner:
    """Shared daemon-thread asyncio loop lifecycle for synchronous bridge adapters."""

    def __init__(self, server: BridgeServer, thread_name: str) -> None:
        self.server = server
        self._thread_name = thread_name
        self._lock = threading.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._start_err: list[BaseException] = []

    def _run_loop(self, ready: threading.Event, start_err: list[BaseException]) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self.server.start())
        except BaseException as exc:  # noqa: BLE001
            start_err.append(exc)
            ready.set()
            loop.close()
            self._loop = None
            return
        loop.call_soon(ready.set)
        try:
            loop.run_forever()
        finally:
            try:
                loop.run_until_complete(self.server.stop())
            except Exception as exc:  # noqa: BLE001
                log.warning("bridge adapter stop error: %s", exc)
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()

    def start(self, details: Optional[dict[str, Any]] = None) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                ready = self._ready
                start_err = self._start_err
            else:
                ready = threading.Event()
                start_err = []
                self._ready = ready
                self._start_err = start_err
                thread = threading.Thread(
                    target=self._run_loop,
                    args=(ready, start_err),
                    daemon=True,
                    name=self._thread_name,
                )
                self._thread = thread
                thread.start()
        ready.wait()
        if start_err:
            with self._lock:
                self._thread = None
                self._loop = None
            raise ModuleError("bridge", "start_failed", str(start_err[0]), details) from start_err[0]

    def get_loop(self, details: Optional[dict[str, Any]] = None) -> asyncio.AbstractEventLoop:
        with self._lock:
            loop = self._loop
            thread = self._thread
        if loop is None or thread is None or not thread.is_alive() or loop.is_closed():
            raise ModuleError("bridge", "not_started", "bridge adapter is not running", details)
        return loop

    def wait_connected(self, timeout: float = 60, details: Optional[dict[str, Any]] = None) -> str:
        loop = self.get_loop(details)

        async def _wait() -> str:
            await self.server.wait_connected(timeout)
            account = self.server.account
            if not account:
                raise ModuleError("bridge", "not_connected", "wallet page connected without an account")
            return account

        return asyncio.run_coroutine_threadsafe(_wait(), loop).result()

    def submit_for_run(
        self,
        run_id: str,
        node_id: str,
        sign_request: SignRequest,
        timeout: float,
    ) -> dict[str, Any]:
        loop = self.get_loop({"run_id": run_id})

        async def _submit() -> dict[str, Any]:
            page_chain = self.server.chain_id
            if page_chain is None:
                return _error_dict("chain mismatch: wallet page chain_id is unknown")
            if page_chain != sign_request.chain_id:
                return _error_dict(
                    f"chain mismatch: page chain {page_chain} != request chain {sign_request.chain_id}"
                )
            res = await self.server.request(sign_request, node_id, run_id, timeout=timeout)
            return res.model_dump()

        try:
            return asyncio.run_coroutine_threadsafe(_submit(), loop).result()
        except ModuleError as exc:
            if exc.code == "timeout":
                wp = exc.details.get("wallet_pending") if isinstance(exc.details, dict) else None
                return _error_dict("timeout", wallet_pending=bool(wp) if wp is not None else False)
            raise

    def stop(self) -> None:
        with self._lock:
            loop = self._loop
            thread = self._thread
            self._loop = None
            self._thread = None
        if loop is None or thread is None:
            return
        if not loop.is_closed():
            try:
                asyncio.run_coroutine_threadsafe(self.server.stop(), loop).result(timeout=5)
            except Exception as exc:  # noqa: BLE001
                log.warning("bridge adapter server.stop error: %s", exc)
            if not loop.is_closed():
                loop.call_soon_threadsafe(loop.stop)
        if threading.current_thread() is not thread:
            thread.join(timeout=5)


class BridgeSubmitter:
    def __init__(self, server: BridgeServer, run_id: str, timeout: float = DEFAULT_REQUEST_TIMEOUT_SECONDS):
        if not isinstance(run_id, str) or not run_id.strip():
            raise ModuleError("bridge", "bad_run_id", "run_id must be a non-empty string", {"run_id": run_id})
        self.server = server
        self.run_id = run_id
        self.timeout = timeout
        self._runner = _BridgeLoopRunner(server, f"bridge-submitter-{run_id}")

    @property
    def chain_id(self) -> Optional[int]:
        return self.server.chain_id

    def start(self) -> None:
        self._runner.start({"run_id": self.run_id})

    def wait_connected(self, timeout: float = 60) -> str:
        return self._runner.wait_connected(timeout, {"run_id": self.run_id})

    def submit(self, node_id: str, sign_request: SignRequest) -> dict[str, Any]:
        return self._runner.submit_for_run(self.run_id, node_id, sign_request, self.timeout)

    def stop(self) -> None:
        self._runner.stop()


class BridgeSession:
    """Multi-run synchronous bridge adapter for the interactive app loop."""

    def __init__(self, server: BridgeServer, timeout: float = DEFAULT_REQUEST_TIMEOUT_SECONDS) -> None:
        self.server = server
        self.timeout = timeout
        self._runner = _BridgeLoopRunner(server, "bridge-session")

    @property
    def account(self) -> Optional[str]:
        return self.server.account

    @property
    def chain_id(self) -> Optional[int]:
        return self.server.chain_id

    def page_url(self, page_origin: str | None = None) -> str:
        return self.server.page_url(page_origin)

    def set_cloud_reader_available(self, available: bool) -> None:
        self.server.set_cloud_reader_available(available)

    def set_ask_before_every_signing(self, value: bool) -> None:
        self.server.set_ask_before_every_signing(value)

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
        self.server.set_provider_options(
            rpc_options=rpc_options,
            rpc_default=rpc_default,
            model_options=model_options,
            model_default=model_default,
            cloud_model_default=cloud_model_default,
            exchange_options=exchange_options,
            exchange_default=exchange_default,
        )

    def start(self) -> None:
        self._runner.start()

    def wait_connected(self, timeout: float = 60) -> str:
        return self._runner.wait_connected(timeout)

    def next_prompt(self, timeout: float | None = None) -> BridgePrompt:
        loop = self._runner.get_loop()
        return asyncio.run_coroutine_threadsafe(self.server.next_prompt(timeout), loop).result()

    def begin_run(self, run_id: str, account: Optional[str] = None, chain_id: Optional[int] = None) -> None:
        self.server.begin_run(run_id, account=account, chain_id=chain_id)

    def end_run(self, run_id: str) -> None:
        self.server.end_run(run_id)

    def cancel_reason(self, run_id: str) -> Optional[tuple[str, str]]:
        return self.server.run_cancel_reason(run_id)

    def send_status(self, run_id: str, phase: str, detail: Optional[dict[str, Any]] = None) -> None:
        loop = self._runner.get_loop({"run_id": run_id})
        asyncio.run_coroutine_threadsafe(self.server.send_status(run_id, phase, detail), loop).result()

    def send_preview_card(self, run_id: str, node_id: str, sign_request: SignRequest, step: int) -> None:
        loop = self._runner.get_loop({"run_id": run_id})
        asyncio.run_coroutine_threadsafe(
            self.server.send_preview_card(sign_request, node_id, run_id, step),
            loop,
        ).result()

    def send_preview_totals(self, run_id: str, lines: Sequence[str]) -> None:
        loop = self._runner.get_loop({"run_id": run_id})
        asyncio.run_coroutine_threadsafe(
            self.server.send_preview_totals(run_id, lines),
            loop,
        ).result()

    def ask_question(self, run_id: str, text: str, options: Sequence[str]) -> Optional[str]:
        loop = self._runner.get_loop({"run_id": run_id})
        try:
            return asyncio.run_coroutine_threadsafe(
                self.server.question(text, options, run_id, timeout=self.timeout),
                loop,
            ).result()
        except ModuleError as exc:
            if exc.code == "timeout":
                return None
            raise

    def ask_text(self, run_id: str, text: str) -> Optional[str]:
        """Ask a free-text clarification question; returns typed text, ``""`` on cancel, or ``None`` on timeout."""
        loop = self._runner.get_loop({"run_id": run_id})
        try:
            return asyncio.run_coroutine_threadsafe(
                self.server.question(
                    text,
                    ["Cancel request"],
                    run_id,
                    timeout=self.timeout,
                    input="text",
                ),
                loop,
            ).result()
        except ModuleError as exc:
            if exc.code == "timeout":
                return None
            raise

    def submit(self, run_id: str, node_id: str, sign_request: SignRequest) -> dict[str, Any]:
        return self._runner.submit_for_run(run_id, node_id, sign_request, self.timeout)

    def forget_run(self, run_id: str) -> None:
        self.server.forget_run(run_id)

    def stop(self) -> None:
        self._runner.stop()
