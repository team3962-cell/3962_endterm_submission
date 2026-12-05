"""Helios start-up: one start at a time, Stop during the sync, and resuming the same sync later."""
from __future__ import annotations

import threading
from typing import Any

import pytest

from access_layer.app import helios as h

CONSENSUS = {11155111: "https://consensus.example"}


class _Proc:
    def __init__(self) -> None:
        self.stderr = None
        self.killed = False

    def poll(self) -> Any:
        return 0 if self.killed else None

    def terminate(self) -> None:
        self.killed = True

    def kill(self) -> None:
        self.killed = True

    def wait(self, timeout: float | None = None) -> int:
        return 0


class _Rpc:
    """Answers eth_chainId; eth_syncing stays true until `synced` is set."""

    def __init__(self, synced: threading.Event) -> None:
        self.synced = synced

    def call(self, method: str, params: list[Any]) -> Any:
        if method == "eth_chainId":
            return hex(11155111)
        if method == "eth_syncing":
            return False if self.synced.is_set() else {"syncing": True}
        raise AssertionError(method)


def _manager(synced: threading.Event, starts: list[Any]) -> h.HeliosManager:
    def popen(cmd: Any, **kwargs: Any) -> _Proc:
        proc = _Proc()
        starts.append(proc)
        return proc

    return h.HeliosManager(popen=popen, rpc_factory=lambda url: _Rpc(synced), sleep=lambda s: None, poll_interval=0)


def _cfg() -> h.HeliosSettings:
    return h.HeliosSettings(consensus_rpc=dict(CONSENSUS), sync_timeout_seconds=300)


def test_stop_during_sync_leaves_helios_syncing_and_the_next_request_resumes_it() -> None:
    synced = threading.Event()
    starts: list[Any] = []
    m = _manager(synced, starts)

    # Stop pressed while Helios syncs: the wait ends at once, Helios is not killed.
    with pytest.raises(h.HeliosWaitCancelled):
        m.ensure_running("https://rpc.example", 11155111, _cfg(), cancelled=lambda: True)
    assert len(starts) == 1 and starts[0].killed is False
    assert m.is_ready_for("https://rpc.example", 11155111) is False

    # The next request for the same node keeps waiting on that Helios (no second start).
    synced.set()
    url = m.ensure_running("https://rpc.example", 11155111, _cfg())
    assert url.startswith("http://127.0.0.1:")
    assert len(starts) == 1
    assert m.is_ready_for("https://rpc.example", 11155111) is True

    # Already synced: returned at once.
    assert m.ensure_running("https://rpc.example", 11155111, _cfg()) == url
    assert len(starts) == 1


def test_a_request_during_the_warm_up_waits_for_the_same_helios() -> None:
    synced = threading.Event()
    starts: list[Any] = []
    m = _manager(synced, starts)
    results: list[str] = []

    warm = threading.Thread(target=lambda: results.append(m.ensure_running("https://rpc.example", 11155111, _cfg())))
    warm.start()
    while not starts:  # the warm-up has started Helios and is waiting for its sync
        pass
    req = threading.Thread(target=lambda: results.append(m.ensure_running("https://rpc.example", 11155111, _cfg())))
    req.start()
    synced.set()
    warm.join(5)
    req.join(5)
    assert len(results) == 2 and results[0] == results[1]
    assert len(starts) == 1  # one Helios, not two


def test_another_node_restarts_helios() -> None:
    synced = threading.Event()
    synced.set()
    starts: list[Any] = []
    m = _manager(synced, starts)
    m.ensure_running("https://rpc-a.example", 11155111, _cfg())
    m.ensure_running("https://rpc-b.example", 11155111, _cfg())
    assert len(starts) == 2 and starts[0].killed is True


def test_a_running_helios_that_fell_behind_is_waited_for_not_used() -> None:
    """eth_syncing turns true again when Helios lags ("out of sync"): the next request waits for it."""
    synced = threading.Event()
    synced.set()
    starts: list[Any] = []
    m = _manager(synced, starts)
    url = m.ensure_running("https://rpc.example", 11155111, _cfg())
    assert m.is_ready_for("https://rpc.example", 11155111) is True

    synced.clear()  # Helios now reports syncing (it fell behind the chain)
    assert m.is_ready_for("https://rpc.example", 11155111) is False
    with pytest.raises(h.HeliosWaitCancelled):  # a stopped run does not wait forever
        m.ensure_running("https://rpc.example", 11155111, _cfg(), cancelled=lambda: True)

    synced.set()  # caught up: reused, never restarted
    assert m.ensure_running("https://rpc.example", 11155111, _cfg()) == url
    assert len(starts) == 1 and starts[0].killed is False


def test_out_of_sync_error_is_explained() -> None:
    from access_layer.app.session import _HeliosProofErrors
    from access_layer.core import ModuleError

    class _Inner:
        url = "http://127.0.0.1:8547"

        def call(self, method: str, params: list[Any]) -> Any:
            raise ModuleError("core.rpc", "rpc_error", "out of sync: 61 seconds behind")

    with pytest.raises(ModuleError) as exc:
        _HeliosProofErrors(_Inner(), "PublicNode (Sepolia)").call("eth_getBalance", [])
    assert exc.value.code == "helios_out_of_sync"
    assert "fell behind" in exc.value.message and "61 seconds" in exc.value.message
