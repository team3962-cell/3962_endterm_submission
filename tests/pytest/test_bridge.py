import asyncio
import base64
import inspect
import json
from pathlib import Path
import re
import threading

import pytest
import pytest_asyncio
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from access_layer.bridge import (
    BridgeServer,
    BridgeSession,
    BridgeSubmitter,
    DEFAULT_REQUEST_TIMEOUT_SECONDS,
    MAX_ATTACHMENTS,
    MAX_DOC_BYTES,
    MAX_MESSAGE_BYTES,
)
from access_layer.core.contracts import SignRequest
from access_layer.core.errors import ModuleError

ORIGIN = "http://127.0.0.1:5173"
ADDR = "0x" + "ab" * 20
TX = SignRequest(
    kind="transaction",
    chain_id=31337,
    summary="send 1 ETH",
    tx={"to": "0x" + "11" * 20, "value": "0xde0b6b3a7640000", "data": "0x"},
)
TYPED_DATA = SignRequest(
    kind="typed_data",
    chain_id=31337,
    summary="permit 10 USDC",
    typed_data={
        "domain": {"name": "USDC", "chainId": 31337},
        "types": {"Permit": [{"name": "value", "type": "uint256"}]},
        "primaryType": "Permit",
        "message": {"value": "10000000"},
    },
)


@pytest_asyncio.fixture
async def server():
    s = BridgeServer(port=0)
    await s.start()
    yield s
    await s.stop()


def url(s: BridgeServer) -> str:
    return f"ws://127.0.0.1:{s.port}/"


async def page(s: BridgeServer, origin: str = ORIGIN, chain_id: int = 31337):
    ws = await connect(url(s), origin=origin)
    await ws.send(json.dumps({"v": 1, "type": "hello", "address": ADDR, "chainId": chain_id, "wallet": "Fake"}))
    await s.wait_connected(2)
    return ws


def _start_fake_page(port: int, chain_id: int, on_ws):
    errors: list[BaseException] = []

    def runner() -> None:
        async def main() -> None:
            async with connect(f"ws://127.0.0.1:{port}/", origin=ORIGIN) as ws:
                await ws.send(
                    json.dumps({"v": 1, "type": "hello", "address": ADDR, "chainId": chain_id, "wallet": "Fake"})
                )
                await on_ws(ws)

        try:
            asyncio.run(main())
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    return thread, errors


@pytest.mark.asyncio
async def test_roundtrip(server):
    ws = await page(server)
    task = asyncio.create_task(server.request(TX, "n6", "run-1", timeout=5))
    msg = json.loads(await ws.recv())
    assert msg["type"] == "request" and msg["id"] == "run-1:n6" and msg["tx"]["to"] == TX.tx["to"]
    await ws.send(
        json.dumps(
            {
                "v": 1,
                "type": "result",
                "id": "run-1:n6",
                "status": "success",
                "hash": "0x" + "cd" * 32,
                "receipt": {"status": "success", "blockNumber": 1},
            }
        )
    )
    res = await task
    assert res.status == "success" and res.hash == "0x" + "cd" * 32 and res.account == ADDR
    assert res.id == "run-1:n6"
    await ws.close()


@pytest.mark.asyncio
async def test_typed_data_roundtrip(server):
    ws = await page(server)
    task = asyncio.create_task(server.request(TYPED_DATA, "n7", "run-1", timeout=5))
    msg = json.loads(await ws.recv())
    assert msg["id"] == "run-1:n7" and msg["kind"] == "typed_data"
    assert msg["typed_data"]["primaryType"] == "Permit"
    await ws.send(
        json.dumps({"v": 1, "type": "result", "id": "run-1:n7", "status": "success", "signature": "0x" + "aa" * 65})
    )
    res = await task
    assert res.status == "success" and res.signature == "0x" + "aa" * 65
    await ws.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("origin", ["http://evil.example", ""])
async def test_rejected(server, origin):
    with pytest.raises(InvalidStatus) as e:
        await connect(url(server), origin=origin)
    assert e.value.response.status_code == 403


@pytest.mark.asyncio
async def test_second_page_rejected(server):
    ws = await page(server)
    with pytest.raises(InvalidStatus) as e:
        await connect(url(server), origin=ORIGIN)
    assert e.value.response.status_code == 403
    await ws.close()


def test_non_loopback_refused():
    with pytest.raises(ModuleError) as e:
        BridgeServer(host="0.0.0.0")
    assert e.value.module == "bridge" and e.value.code == "non_loopback_host"


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_run", ["", "   ", None, 123])
async def test_bad_run_id_rejected(server, bad_run):
    with pytest.raises(ModuleError) as e:
        await server.request(TX, "n1", bad_run)  # type: ignore[arg-type]
    assert e.value.module == "bridge" and e.value.code == "bad_run_id"


def test_bad_run_id_in_forget_and_adapter():
    s = BridgeServer(port=0)
    with pytest.raises(ModuleError) as e1:
        s.forget_run("")
    assert e1.value.module == "bridge" and e1.value.code == "bad_run_id"
    with pytest.raises(ModuleError) as e2:
        BridgeSubmitter(s, run_id="   ")
    assert e2.value.module == "bridge" and e2.value.code == "bad_run_id"


@pytest.mark.asyncio
async def test_bad_request_rejected(server):
    bad_tx = SignRequest(kind="transaction", chain_id=31337, summary="missing tx")
    with pytest.raises(ModuleError) as e:
        await server.request(bad_tx, "n1", "run-1")
    assert e.value.module == "bridge" and e.value.code == "bad_request"


@pytest.mark.asyncio
async def test_run_id_keying(server):
    ws = await page(server)

    t1 = asyncio.create_task(server.request(TX, "n6", "run-1", timeout=5))
    m1 = json.loads(await ws.recv())
    assert m1["id"] == "run-1:n6"
    await ws.send(json.dumps({"v": 1, "type": "result", "id": "run-1:n6", "status": "success", "hash": "0x" + "11" * 32}))
    r1 = await t1

    t2 = asyncio.create_task(server.request(TX, "n6", "run-2", timeout=5))
    m2 = json.loads(await ws.recv())
    assert m2["id"] == "run-2:n6"
    await ws.send(json.dumps({"v": 1, "type": "result", "id": "run-2:n6", "status": "reverted", "hash": "0x" + "22" * 32}))
    r2 = await t2

    assert r1.status == "success" and r1.hash == "0x" + "11" * 32
    assert r2.status == "reverted" and r2.hash == "0x" + "22" * 32
    await ws.close()


@pytest.mark.asyncio
async def test_idempotent_replay(server):
    ws = await page(server)
    task = asyncio.create_task(server.request(TX, "n1", "run-1", timeout=5))
    await ws.recv()
    await ws.send(json.dumps({"v": 1, "type": "result", "id": "run-1:n1", "status": "rejected"}))
    first = await task
    again = await server.request(TX.model_copy(deep=True), "n1", "run-1", timeout=1)
    assert again == first and again.status == "rejected"
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(ws.recv(), 0.2)
    await ws.close()


@pytest.mark.asyncio
async def test_changed_request_raises(server):
    ws = await page(server)
    mutable_tx = TX.model_copy(deep=True)
    task = asyncio.create_task(server.request(mutable_tx, "n1", "run-1", timeout=5))
    await ws.recv()
    await ws.send(json.dumps({"v": 1, "type": "result", "id": "run-1:n1", "status": "success"}))
    await task

    other_summary = TX.model_copy(update={"summary": "send 2 ETH"})
    with pytest.raises(ModuleError) as e1:
        await server.request(other_summary, "n1", "run-1", timeout=1)
    assert e1.value.module == "bridge" and e1.value.code == "request_changed"

    # Mutating the caller's original dict after completion must also be caught.
    mutable_tx.tx["value"] = "0x1"
    with pytest.raises(ModuleError) as e2:
        await server.request(mutable_tx, "n1", "run-1", timeout=1)
    assert e2.value.module == "bridge" and e2.value.code == "request_changed"

    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(ws.recv(), 0.2)
    await ws.close()


@pytest.mark.asyncio
async def test_forget_run(server):
    ws = await page(server)
    for rid in ("run-1", "run-2"):
        task = asyncio.create_task(server.request(TX, "n1", rid, timeout=5))
        await ws.recv()
        await ws.send(json.dumps({"v": 1, "type": "result", "id": f"{rid}:n1", "status": "success"}))
        await task

    server.forget_run("nonexistent")
    server.forget_run("run-1")

    # run-2 remains cached
    cached = await server.request(TX, "n1", "run-2", timeout=1)
    assert cached.status == "success"
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(ws.recv(), 0.15)

    # run-1 was forgotten, so it goes to the page again
    new_tx = TX.model_copy(update={"summary": "new send"})
    task2 = asyncio.create_task(server.request(new_tx, "n1", "run-1", timeout=5))
    msg = json.loads(await ws.recv())
    assert msg["id"] == "run-1:n1" and msg["summary"] == "new send"
    await ws.send(json.dumps({"v": 1, "type": "result", "id": "run-1:n1", "status": "rejected"}))
    res = await task2
    assert res.status == "rejected"
    await ws.close()


@pytest.mark.asyncio
async def test_stored_runs_bounded_to_20(server):
    ws = await page(server)
    for i in range(21):
        rid = f"run-{i}"
        task = asyncio.create_task(server.request(TX, "n1", rid, timeout=5))
        msg = json.loads(await ws.recv())
        assert msg["id"] == f"{rid}:n1"
        await ws.send(json.dumps({"v": 1, "type": "result", "id": f"{rid}:n1", "status": "success", "hash": f"0x{i:064x}"}))
        await task

    # Most recent 20 runs (run-1 .. run-20) are still cached.
    for i in range(1, 21):
        res = await server.request(TX, "n1", f"run-{i}", timeout=1)
        assert res.hash == f"0x{i:064x}"
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(ws.recv(), 0.15)

    # Oldest run (run-0) was evicted and must re-send to the page.
    task0 = asyncio.create_task(server.request(TX, "n1", "run-0", timeout=5))
    m0 = json.loads(await ws.recv())
    assert m0["id"] == "run-0:n1"
    await ws.send(json.dumps({"v": 1, "type": "result", "id": "run-0:n1", "status": "success"}))
    await task0
    await ws.close()


@pytest.mark.asyncio
async def test_concurrent_requests_serialised(server):
    ws = await page(server)
    t1 = asyncio.create_task(server.request(TX, "n1", "run-1", timeout=5))
    t2 = asyncio.create_task(server.request(TX, "n2", "run-1", timeout=5))

    m1 = json.loads(await ws.recv())
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(ws.recv(), 0.2)

    await ws.send(json.dumps({"v": 1, "type": "result", "id": m1["id"], "status": "success", "hash": "0x" + "11" * 32}))
    m2 = json.loads(await ws.recv())
    assert {m1["id"], m2["id"]} == {"run-1:n1", "run-1:n2"}

    await ws.send(json.dumps({"v": 1, "type": "result", "id": m2["id"], "status": "success", "hash": "0x" + "22" * 32}))
    r1, r2 = await asyncio.gather(t1, t2)
    assert r1.status == "success" and r2.status == "success"
    await ws.close()


@pytest.mark.asyncio
async def test_malformed_ignored(server):
    ws = await page(server)
    task = asyncio.create_task(server.request(TX, "n2", "run-1", timeout=5))
    await ws.recv()
    for bad in [
        "not json",
        "[]",
        json.dumps({"v": 2, "type": "result"}),
        json.dumps({"v": 1, "type": "result", "id": "zzz", "status": "success"}),
        json.dumps({"v": 1, "type": "result", "id": "run-1:n2", "status": "weird"}),
    ]:
        await ws.send(bad)
    await ws.send(
        json.dumps({"v": 1, "type": "result", "id": "run-1:n2", "status": "error", "error": "chain mismatch"})
    )
    res = await task
    assert res.status == "error" and res.error == "chain mismatch"
    await ws.close()


@pytest.mark.asyncio
async def test_timeout_clears_pending(server):
    ws = await page(server)
    with pytest.raises(ModuleError) as e:
        await server.request(TX, "n1", "run-1", timeout=0.1)
    assert e.value.module == "bridge" and e.value.code == "timeout"
    assert server._pending == {}
    req_msg = json.loads(await ws.recv())
    cancel_msg = json.loads(await ws.recv())
    assert req_msg["type"] == "request" and req_msg["id"] == "run-1:n1"
    assert cancel_msg == {"v": 1, "type": "cancel", "id": "run-1:n1"}
    await ws.close()


@pytest.mark.asyncio
async def test_timeout_late_result_kept_and_returned_on_retry(server):
    ws = await page(server)
    with pytest.raises(ModuleError) as e:
        await server.request(TX, "n1", "run-1", timeout=0.1)
    assert e.value.code == "timeout"
    assert json.loads(await ws.recv())["type"] == "request"
    assert json.loads(await ws.recv()) == {"v": 1, "type": "cancel", "id": "run-1:n1"}

    # Wallet was already executing and returns the late result after timeout.
    tx_hash = "0x" + "ef" * 32
    await ws.send(json.dumps({"v": 1, "type": "result", "id": "run-1:n1", "status": "success", "hash": tx_hash}))
    await asyncio.sleep(0.05)

    # Retrying the exact same request returns the kept late result without re-sending.
    res = await server.request(TX.model_copy(deep=True), "n1", "run-1", timeout=1)
    assert res.status == "success" and res.hash == tx_hash
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(ws.recv(), 0.15)

    # Different SignRequest for the same (run_id, node_id) raises request_changed.
    with pytest.raises(ModuleError) as e2:
        await server.request(TX.model_copy(update={"summary": "different"}), "n1", "run-1", timeout=1)
    assert e2.value.code == "request_changed"
    await ws.close()


@pytest.mark.asyncio
async def test_timeout_late_error_result_not_cached(server):
    ws = await page(server)
    with pytest.raises(ModuleError) as e:
        await server.request(TX, "n1", "run-1", timeout=0.1)
    assert e.value.code == "timeout"
    assert json.loads(await ws.recv())["type"] == "request"
    assert json.loads(await ws.recv())["type"] == "cancel"

    await ws.send(json.dumps({"v": 1, "type": "result", "id": "run-1:n1", "status": "error", "error": "rpc failed"}))
    await asyncio.sleep(0.05)

    task = asyncio.create_task(server.request(TX, "n1", "run-1", timeout=2))
    msg = json.loads(await ws.recv())
    assert msg["type"] == "request" and msg["id"] == "run-1:n1"
    await ws.send(json.dumps({"v": 1, "type": "result", "id": "run-1:n1", "status": "success", "hash": "0x" + "aa" * 32}))
    res = await task
    assert res.status == "success"
    await ws.close()


@pytest.mark.asyncio
async def test_error_result_not_cached_while_final_statuses_cached(server):
    ws = await page(server)
    t1 = asyncio.create_task(server.request(TX, "n1", "run-1", timeout=5))
    await ws.recv()
    await ws.send(json.dumps({"v": 1, "type": "result", "id": "run-1:n1", "status": "error", "error": "page busy"}))
    r1 = await t1
    assert r1.status == "error"

    # Transient error must not be cached: retry reaches page again.
    t2 = asyncio.create_task(server.request(TX, "n1", "run-1", timeout=5))
    m2 = json.loads(await ws.recv())
    assert m2["id"] == "run-1:n1"
    await ws.send(json.dumps({"v": 1, "type": "result", "id": "run-1:n1", "status": "reverted", "hash": "0x" + "12" * 32}))
    r2 = await t2
    assert r2.status == "reverted"

    # Final status ("reverted") IS cached.
    r3 = await server.request(TX, "n1", "run-1", timeout=1)
    assert r3.status == "reverted" and r3.hash == "0x" + "12" * 32
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(ws.recv(), 0.15)
    await ws.close()


@pytest.mark.asyncio
async def test_forget_run_cancels_active_request(server):
    ws = await page(server)
    task = asyncio.create_task(server.request(TX, "n1", "run-1", timeout=5))
    req_msg = json.loads(await ws.recv())
    assert req_msg["id"] == "run-1:n1"

    server.forget_run("run-1")
    cancel_msg = json.loads(await ws.recv())
    assert cancel_msg == {"v": 1, "type": "cancel", "id": "run-1:n1"}

    with pytest.raises(ModuleError) as e:
        await task
    assert e.value.module == "bridge" and e.value.code == "run_forgotten"

    # Late result for forgotten run is dropped and does not repopulate cache.
    await ws.send(json.dumps({"v": 1, "type": "result", "id": "run-1:n1", "status": "success"}))
    await asyncio.sleep(0.05)

    task2 = asyncio.create_task(server.request(TX, "n1", "run-1", timeout=5))
    assert json.loads(await ws.recv())["id"] == "run-1:n1"
    await ws.send(json.dumps({"v": 1, "type": "result", "id": "run-1:n1", "status": "success"}))
    assert (await task2).status == "success"
    await ws.close()


@pytest.mark.asyncio
async def test_hello_validation_and_reconnect_update(server):
    ws = await connect(url(server), origin=ORIGIN)
    bad_hellos = [
        {"v": 1, "type": "hello", "address": "0x" + "zz" * 20, "chainId": 31337},
        {"v": 1, "type": "hello", "address": ADDR},
        {"v": 1, "type": "hello", "address": ADDR, "chainId": "31337"},
        {"v": 1, "type": "hello", "address": ADDR, "chainId": 0},
        {"v": 1, "type": "hello", "address": ADDR, "chainId": -1},
        {"v": 1, "type": "hello", "address": ADDR, "chainId": True},
    ]
    for msg in bad_hellos:
        await ws.send(json.dumps(msg))
    with pytest.raises(ModuleError) as e:
        await server.wait_connected(0.15)
    assert e.value.code == "not_connected"
    assert server.account is None and server.chain_id is None

    await ws.send(json.dumps({"v": 1, "type": "hello", "address": ADDR, "chainId": 31337, "wallet": "MetaMask"}))
    await server.wait_connected(2)
    assert server.account == ADDR and server.chain_id == 31337 and server.wallet == "MetaMask"

    # Account / chain change on the same socket updates server state.
    addr2 = "0x" + "cd" * 20
    await ws.send(json.dumps({"v": 1, "type": "hello", "address": addr2, "chainId": 1, "wallet": "MetaMask"}))
    await asyncio.sleep(0.05)
    assert server.account == addr2 and server.chain_id == 1
    await ws.close()


def test_adapter_roundtrip():
    srv = BridgeServer(port=0)
    sub = BridgeSubmitter(srv, run_id="run-a", timeout=5)
    sub.start()
    sub.start()  # idempotent

    async def on_ws(ws) -> None:
        msg = json.loads(await ws.recv())
        assert msg["id"] == "run-a:n6"
        await ws.send(
            json.dumps(
                {
                    "v": 1,
                    "type": "result",
                    "id": "run-a:n6",
                    "status": "success",
                    "hash": "0x" + "cd" * 32,
                    "receipt": {"status": "success", "blockNumber": "1"},
                }
            )
        )

    thread, errors = _start_fake_page(srv.port, 31337, on_ws)
    try:
        acct = sub.wait_connected(2)
        assert acct == ADDR
        assert sub.chain_id == 31337
        res = sub.submit("n6", TX)
        assert res["status"] == "success"
        assert res["hash"] == "0x" + "cd" * 32
        for key in ("status", "hash", "receipt", "signature", "error"):
            assert key in res
        thread.join(timeout=5)
        assert not errors
    finally:
        sub.stop()
        sub.stop()  # idempotent


def test_adapter_timeout():
    srv = BridgeServer(port=0)
    sub = BridgeSubmitter(srv, run_id="run-t", timeout=0.15)
    sub.start()

    async def on_ws(ws) -> None:
        await ws.recv()
        await asyncio.sleep(0.4)

    thread, errors = _start_fake_page(srv.port, 31337, on_ws)
    try:
        assert sub.wait_connected(2) == ADDR
        res = sub.submit("n1", TX)
        assert res["status"] == "error" and res["error"] == "timeout"
        assert srv._pending == {}
        thread.join(timeout=5)
        assert not errors
    finally:
        sub.stop()


def test_adapter_chain_mismatch():
    srv = BridgeServer(port=0)
    sub = BridgeSubmitter(srv, run_id="run-c", timeout=1)
    sub.start()
    done_submit = threading.Event()

    async def on_ws(ws) -> None:
        while not done_submit.is_set():
            await asyncio.sleep(0.05)
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(ws.recv(), 0.15)

    thread, errors = _start_fake_page(srv.port, 1, on_ws)
    try:
        assert sub.wait_connected(2) == ADDR
        assert sub.chain_id == 1
        res = sub.submit("n1", TX)
        done_submit.set()
        assert res["status"] == "error" and "chain" in res["error"].lower()
        thread.join(timeout=5)
        assert not errors
    finally:
        done_submit.set()
        sub.stop()


def test_adapter_unknown_chain_id_fails_closed():
    srv = BridgeServer(port=0)
    sub = BridgeSubmitter(srv, run_id="run-nc", timeout=1)
    sub.start()
    done_submit = threading.Event()

    async def on_ws(ws) -> None:
        while not done_submit.is_set():
            await asyncio.sleep(0.05)
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(ws.recv(), 0.15)

    thread, errors = _start_fake_page(srv.port, 31337, on_ws)
    try:
        assert sub.wait_connected(2) == ADDR
        # Force chain_id to None to verify adapter fails closed rather than bypassing check.
        srv.chain_id = None
        res = sub.submit("n1", TX)
        done_submit.set()
        assert res["status"] == "error" and "chain" in res["error"].lower()
        thread.join(timeout=5)
        assert not errors
    finally:
        done_submit.set()
        sub.stop()


def test_adapter_not_started():
    sub = BridgeSubmitter(BridgeServer(port=0), run_id="run-x")
    with pytest.raises(ModuleError) as e1:
        sub.wait_connected(1)
    assert e1.value.module == "bridge" and e1.value.code == "not_started"
    with pytest.raises(ModuleError) as e2:
        sub.submit("n1", TX)
    assert e2.value.module == "bridge" and e2.value.code == "not_started"
    sub.stop()


def test_adapter_forget_run_threadsafe():
    srv = BridgeServer(port=0)
    sub = BridgeSubmitter(srv, run_id="run-ts", timeout=5)
    sub.start()
    seen_ids: list[str] = []

    async def on_ws(ws) -> None:
        for _ in range(2):
            msg = json.loads(await ws.recv())
            seen_ids.append(msg["id"])
            await ws.send(json.dumps({"v": 1, "type": "result", "id": msg["id"], "status": "success"}))

    thread, errors = _start_fake_page(srv.port, 31337, on_ws)
    try:
        assert sub.wait_connected(2) == ADDR
        r1 = sub.submit("n1", TX)
        assert r1["status"] == "success"
        # Called from caller thread while BridgeSubmitter's event loop runs in its daemon thread.
        srv.forget_run("run-ts")
        r2 = sub.submit("n1", TX)
        assert r2["status"] == "success"
        assert seen_ids == ["run-ts:n1", "run-ts:n1"]
        thread.join(timeout=5)
        assert not errors
    finally:
        sub.stop()


def test_adapter_forget_run_cancels_inflight_from_caller_thread():
    srv = BridgeServer(port=0)
    sub = BridgeSubmitter(srv, run_id="run-fc", timeout=5)
    sub.start()
    got_request = threading.Event()
    got_cancel: list[dict] = []

    async def on_ws(ws) -> None:
        req = json.loads(await ws.recv())
        assert req["id"] == "run-fc:n1"
        got_request.set()
        cancel = json.loads(await ws.recv())
        got_cancel.append(cancel)

    thread, errors = _start_fake_page(srv.port, 31337, on_ws)
    try:
        assert sub.wait_connected(2) == ADDR
        submit_exc: list[BaseException] = []

        def call_submit() -> None:
            try:
                sub.submit("n1", TX)
            except BaseException as exc:  # noqa: BLE001
                submit_exc.append(exc)

        t_sub = threading.Thread(target=call_submit, daemon=True)
        t_sub.start()
        assert got_request.wait(2)
        srv.forget_run("run-fc")
        t_sub.join(timeout=5)
        thread.join(timeout=5)
        assert not errors
        assert len(submit_exc) == 1
        assert isinstance(submit_exc[0], ModuleError) and submit_exc[0].code == "run_forgotten"
        assert got_cancel == [{"v": 1, "type": "cancel", "id": "run-fc:n1"}]
    finally:
        sub.stop()


_TS_COMMENT_OR_STRING_RE = re.compile(
    r'"(?:\\.|[^"\\])*"'
    r"|'(?:\\.|[^'\\])*'"
    r"|`(?:\\.|[^`\\])*`"
    r"|/\*[\s\S]*?\*/"
    r"|//[^\n]*",
)

_DOM_HTML_SINK_PATTERNS = (
    re.compile(r"\b(?:innerHTML|outerHTML)\s*\+?=(?!=)"),
    re.compile(r"\[\s*(['\"])(?:innerHTML|outerHTML)\1\s*\]\s*\+?=(?!=)"),
    re.compile(r"\binsertAdjacentHTML\s*\("),
    re.compile(r"\[\s*(['\"])insertAdjacentHTML\1\s*\]\s*\("),
    re.compile(r"\bdocument\s*\??\.\s*write(?:ln)?\s*\("),
    re.compile(r"\bdocument\s*\[\s*(['\"])write(?:ln)?\1\s*\]\s*\("),
    re.compile(r"\bdangerouslySetInnerHTML\b"),
)


def _strip_ts_comments(source: str) -> str:
    return _TS_COMMENT_OR_STRING_RE.sub(
        lambda m: " " if m.group(0).startswith(("//", "/*")) else m.group(0),
        source,
    )


def _find_dom_html_sinks(source: str) -> list[str]:
    code = _strip_ts_comments(source)
    return [m.group(0) for pat in _DOM_HTML_SINK_PATTERNS for m in pat.finditer(code)]


def test_dom_html_sink_checker():
    ignored = (
        '// never innerHTML = "x"\n'
        '/* el.outerHTML = "y"; el.insertAdjacentHTML("beforeend", z); document.write(w); */\n'
        'const wsUrl = "ws://127.0.0.1:8765";\n'
        'const check = prop === "innerHTML";\n'
    )
    assert _find_dom_html_sinks(ignored) == []
    assert _find_dom_html_sinks("el.innerHTML = v;")
    assert _find_dom_html_sinks("el.outerHTML += v;")
    assert _find_dom_html_sinks('el.insertAdjacentHTML("beforeend", v);')
    assert _find_dom_html_sinks("document.write(v);")
    assert _find_dom_html_sinks('el["innerHTML"] = v;')
    assert _find_dom_html_sinks('document["write"](v);')
    assert _find_dom_html_sinks("<div dangerouslySetInnerHTML={{ __html: v }} />")


def test_web_page_csp_and_contract():
    root = (Path(__file__).resolve().parents[2] / "source")
    html = (root / "web" / "index.html").read_text(encoding="utf-8")

    assert "ws://127.0.0.1:*" in html
    assert "http://127.0.0.1:*" in html
    assert "http://localhost:*" in html
    assert "https://" not in html

    web_src = root / "web" / "src"
    sources = sorted(p for p in web_src.rglob("*") if p.suffix in {".ts", ".tsx"})
    assert sources, "expected React TypeScript source files under web/src"
    assert (web_src / "main.tsx").exists()

    combined_code = []
    for src_path in sources:
        src_text = src_path.read_text(encoding="utf-8")
        assert _find_dom_html_sinks(src_text) == [], f"DOM HTML sink in {src_path}"
        stripped = _strip_ts_comments(src_text)
        assert "localStorage" not in stripped, f"localStorage used in {src_path}"
        assert "sessionStorage" not in stripped, f"sessionStorage used in {src_path}"
        assert "dangerouslySetInnerHTML" not in stripped, f"dangerouslySetInnerHTML used in {src_path}"
        combined_code.append(stripped)

    all_src = "\n".join(combined_code)
    for msg_type in (
        "hello",
        "prompt",
        "question",
        "answer",
        "request",
        "result",
        "cancel",
        "stop",
        "status",
        "ping",
        "pong",
    ):
        assert re.search(rf"""['"]{msg_type}['"]""", all_src), f"protocol message type {msg_type!r} missing in web/src"
    for att_kind in ("doc",):
        assert re.search(rf"""['"]{att_kind}['"]""", all_src), f"attachment kind {att_kind!r} missing in web/src"


@pytest.mark.asyncio
async def test_prompt_rejected_when_not_connected(server):
    ws = await connect(url(server), origin=ORIGIN)
    await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p-1", "text": "send 1 ETH to Alice"}))
    msg = json.loads(await ws.recv())
    assert msg["v"] == 1 and msg["type"] == "status" and msg["phase"] == "error"
    assert msg["detail"]["code"] == "not_connected"
    await ws.close()


@pytest.mark.asyncio
async def test_prompt_accepted_and_second_prompt_rejected_busy(server):
    ws = await page(server)
    await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p-1", "text": "send 1 ETH to Alice"}))
    p1 = await asyncio.wait_for(server.next_prompt(), 2)
    assert p1.id == "p-1" and p1.text == "send 1 ETH to Alice"
    assert p1.account == ADDR and p1.chain_id == 31337
    server.begin_run("run-1", account=p1.account, chain_id=p1.chain_id)

    await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p-2", "text": "send 2 ETH to Bob"}))
    err_msg = json.loads(await ws.recv())
    assert err_msg["type"] == "status" and err_msg["phase"] == "error"
    assert err_msg["detail"]["code"] == "busy"

    server.end_run("run-1")
    await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p-3", "text": "send 3 ETH to Bob"}))
    p3 = await asyncio.wait_for(server.next_prompt(), 2)
    assert p3.id == "p-3"
    server.end_run("run-2")
    await ws.close()


@pytest.mark.asyncio
async def test_question_answer_roundtrip_and_id_sequence(server):
    ws = await page(server)
    t1 = asyncio.create_task(server.question("Proceed?", ["yes", "no"], "run-1", timeout=5))
    q1 = json.loads(await ws.recv())
    assert q1 == {"v": 1, "type": "question", "id": "run-1:q1", "text": "Proceed?", "options": ["yes", "no"]}
    await ws.send(json.dumps({"v": 1, "type": "answer", "id": "run-1:q1", "value": "yes"}))
    assert await t1 == "yes"

    t2 = asyncio.create_task(server.question("Which Alice?", ["Alice", "Alice B"], "run-1", timeout=5))
    q2 = json.loads(await ws.recv())
    assert q2["id"] == "run-1:q2" and q2["options"] == ["Alice", "Alice B"]
    await ws.send(json.dumps({"v": 1, "type": "answer", "id": "run-1:q2", "value": "Alice B"}))
    assert await t2 == "Alice B"
    await ws.close()


@pytest.mark.asyncio
async def test_answer_drop_rules(server):
    ws = await page(server)
    task = asyncio.create_task(server.question("Proceed?", ["yes", "no"], "run-1", timeout=5))
    q = json.loads(await ws.recv())
    assert q["id"] == "run-1:q1"

    # Unknown id and invalid option must be dropped without resolving the question.
    await ws.send(json.dumps({"v": 1, "type": "answer", "id": "run-1:q99", "value": "yes"}))
    await ws.send(json.dumps({"v": 1, "type": "answer", "id": "run-1:q1", "value": "maybe"}))
    await ws.send(json.dumps({"v": 1, "type": "answer", "id": "run-1:q1", "value": 123}))
    await asyncio.sleep(0.05)
    assert not task.done()

    # Valid answer resolves once; duplicate second answer is dropped.
    await ws.send(json.dumps({"v": 1, "type": "answer", "id": "run-1:q1", "value": "no"}))
    await ws.send(json.dumps({"v": 1, "type": "answer", "id": "run-1:q1", "value": "yes"}))
    assert await task == "no"
    await ws.close()


@pytest.mark.asyncio
async def test_question_timeout_sends_cancel(server):
    ws = await page(server)
    with pytest.raises(ModuleError) as exc:
        await server.question("Proceed?", ["yes", "no"], "run-1", timeout=0.1)
    assert exc.value.module == "bridge" and exc.value.code == "timeout"
    q = json.loads(await ws.recv())
    c = json.loads(await ws.recv())
    assert q["type"] == "question" and q["id"] == "run-1:q1"
    assert c == {"v": 1, "type": "cancel", "id": "run-1:q1"}
    await ws.close()


def test_session_ask_question_timeout_returns_none():
    srv = BridgeServer(port=0)
    sess = BridgeSession(srv, timeout=0.15)
    sess.start()
    cancels: list[dict] = []

    async def on_ws(ws) -> None:
        q = json.loads(await ws.recv())
        assert q["type"] == "question"
        cancels.append(json.loads(await ws.recv()))

    thread, errors = _start_fake_page(srv.port, 31337, on_ws)
    try:
        assert sess.wait_connected(2) == ADDR
        sess.begin_run("run-qt", account=ADDR, chain_id=31337)
        assert sess.ask_question("run-qt", "Continue?", ["yes", "no"]) is None
        sess.end_run("run-qt")
        thread.join(timeout=5)
        assert not errors
        assert cancels == [{"v": 1, "type": "cancel", "id": "run-qt:q1"}]
    finally:
        sess.stop()


@pytest.mark.asyncio
async def test_question_and_request_serialised(server):
    ws = await page(server)
    tq = asyncio.create_task(server.question("Proceed?", ["yes", "no"], "run-1", timeout=5))
    tr = asyncio.create_task(server.request(TX, "n1", "run-1", timeout=5))

    m1 = json.loads(await ws.recv())
    assert m1["type"] == "question"
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(ws.recv(), 0.15)

    await ws.send(json.dumps({"v": 1, "type": "answer", "id": m1["id"], "value": "yes"}))
    m2 = json.loads(await ws.recv())
    assert m2["type"] == "request" and m2["id"] == "run-1:n1"

    await ws.send(json.dumps({"v": 1, "type": "result", "id": "run-1:n1", "status": "success"}))
    assert await tq == "yes"
    assert (await tr).status == "success"
    await ws.close()


@pytest.mark.asyncio
async def test_stop_cancels_active_question_and_ignores_unknown(server):
    ws = await page(server)
    await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p-1", "text": "check"}))
    await server.next_prompt()
    server.begin_run("run-stop", account=ADDR, chain_id=31337)

    tq = asyncio.create_task(server.question("Proceed?", ["yes", "no"], "run-stop", timeout=5))
    q = json.loads(await ws.recv())
    assert q["id"] == "run-stop:q1"

    # Unknown run id must be dropped.
    await ws.send(json.dumps({"v": 1, "type": "stop", "id": "run-other"}))
    await asyncio.sleep(0.05)
    assert not tq.done()

    # Active run id cancels question and sends cancel on the wire.
    await ws.send(json.dumps({"v": 1, "type": "stop", "id": "run-stop"}))
    cancel_msg = json.loads(await ws.recv())
    assert cancel_msg == {"v": 1, "type": "cancel", "id": "run-stop:q1"}
    with pytest.raises(ModuleError) as exc:
        await tq
    assert exc.value.module == "bridge" and exc.value.code == "run_stopped"
    assert server.run_cancel_reason("run-stop") == ("stopped", "run stopped by user")
    server.end_run("run-stop")
    await ws.close()


@pytest.mark.asyncio
async def test_wallet_change_mid_run_cancels_active_request(server):
    ws = await page(server)
    await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p-1", "text": "send"}))
    await server.next_prompt()
    server.begin_run("run-wc", account=ADDR, chain_id=31337)

    tr = asyncio.create_task(server.request(TX, "n1", "run-wc", timeout=5))
    req = json.loads(await ws.recv())
    assert req["id"] == "run-wc:n1"

    # Identical hello does not cancel.
    await ws.send(json.dumps({"v": 1, "type": "hello", "address": ADDR, "chainId": 31337, "wallet": "Fake"}))
    await asyncio.sleep(0.05)
    assert not tr.done()

    # Chain change cancels active request with wallet_changed.
    await ws.send(json.dumps({"v": 1, "type": "hello", "address": ADDR, "chainId": 1, "wallet": "Fake"}))
    cancel_msg = json.loads(await ws.recv())
    assert cancel_msg == {"v": 1, "type": "cancel", "id": "run-wc:n1"}
    with pytest.raises(ModuleError) as exc:
        await tr
    assert exc.value.module == "bridge" and exc.value.code == "wallet_changed"
    assert server.run_cancel_reason("run-wc") is not None
    server.end_run("run-wc")
    await ws.close()


@pytest.mark.asyncio
async def test_forget_run_cancels_active_question(server):
    ws = await page(server)
    tq = asyncio.create_task(server.question("Proceed?", ["yes", "no"], "run-fq", timeout=5))
    q = json.loads(await ws.recv())
    assert q["id"] == "run-fq:q1"

    server.forget_run("run-fq")
    cancel_msg = json.loads(await ws.recv())
    assert cancel_msg == {"v": 1, "type": "cancel", "id": "run-fq:q1"}
    with pytest.raises(ModuleError) as exc:
        await tq
    assert exc.value.module == "bridge" and exc.value.code == "run_forgotten"
    await ws.close()


@pytest.mark.asyncio
async def test_prompt_accepts_paste_and_doc_attachments(server):
    ws = await page(server)

    # Absent attachments -> empty list.
    await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p-empty", "text": "send 1 ETH"}))
    p1 = await asyncio.wait_for(server.next_prompt(), 2)
    assert p1.attachments == []
    server.begin_run("run-a1", account=p1.account, chain_id=p1.chain_id)
    server.end_run("run-a1")

    doc_bytes = b"Invoice #104\nPay 2 ETH to 0x1111111111111111111111111111111111111111"
    await ws.send(
        json.dumps(
            {
                "v": 1,
                "type": "prompt",
                "id": "p-att",
                "text": "pay from this doc",
                "attachments": [
                    {
                        "kind": "doc",
                        "mime": "text/plain",
                        "data_b64": base64.b64encode(doc_bytes).decode("ascii"),
                    },
                ],
            }
        )
    )
    p2 = await asyncio.wait_for(server.next_prompt(), 2)
    assert len(p2.attachments) == 1
    assert p2.attachments[0].kind == "doc"
    assert p2.attachments[0].mime == "text/plain"
    assert p2.attachments[0].data == doc_bytes
    assert "Invoice #104" not in repr(p2)
    assert p2.attachments[0].name is None

    server.begin_run("run-a2", account=p2.account, chain_id=p2.chain_id)
    server.end_run("run-a2")
    await ws.close()


@pytest.mark.asyncio
async def test_prompt_accepts_doc_attachment_name(server):
    """A doc attachment may carry name so the bridge can see .md. The bytes still parse."""
    ws = await page(server)
    doc_bytes = b"hello bill"
    await ws.send(
        json.dumps(
            {
                "v": 1,
                "type": "prompt",
                "id": "p-named",
                "text": "pay this",
                "attachments": [
                    {
                        "kind": "doc",
                        "mime": "text/plain",
                        "name": "bill.txt",
                        "data_b64": base64.b64encode(doc_bytes).decode("ascii"),
                    }
                ],
            }
        )
    )
    prompt = await asyncio.wait_for(server.next_prompt(), 2)
    assert len(prompt.attachments) == 1
    assert prompt.attachments[0].name == "bill.txt"
    assert prompt.attachments[0].data == doc_bytes
    assert prompt.attachments[0].mime == "text/plain"
    server.begin_run("run-named", account=prompt.account, chain_id=prompt.chain_id)
    server.end_run("run-named")
    await ws.close()


@pytest.mark.asyncio
async def test_prompt_rejects_bad_attachments_and_limits(server):
    ws = await page(server)

    async def send_and_expect_error(payload: dict[str, object], code: str, forbidden: str = "") -> None:
        await ws.send(json.dumps(payload))
        msg = json.loads(await asyncio.wait_for(ws.recv(), 2))
        assert msg["v"] == 1 and msg["type"] == "status" and msg["phase"] == "error"
        assert msg["detail"]["module"] == "bridge"
        assert msg["detail"]["code"] == code
        if forbidden:
            assert forbidden not in json.dumps(msg)

    # Extra top-level field
    await send_and_expect_error(
        {"v": 1, "type": "prompt", "id": "p1", "text": "hi", "extra": 1},
        "bad_prompt",
    )
    # Unsupported attachment kind
    await send_and_expect_error(
        {
            "v": 1,
            "type": "prompt",
            "id": "p2",
            "text": "hi",
            "attachments": [{"kind": "image", "text": "x"}],
        },
        "bad_prompt",
    )
    # Unknown attachment fields are still refused, and the value is not echoed.
    # `name` is allowed (used only to refuse .md); see test_prompt_accepts_doc_attachment_name.
    await send_and_expect_error(
        {
            "v": 1,
            "type": "prompt",
            "id": "p3",
            "text": "hi",
            "attachments": [
                {
                    "kind": "doc",
                    "mime": "text/plain",
                    "data_b64": base64.b64encode(b"ok").decode("ascii"),
                    "path": "/tmp/evil_invoice_name.txt",
                }
            ],
        },
        "bad_prompt",
        forbidden="evil_invoice_name.txt",
    )
    # Legacy paste attachment kind is rejected with bad_prompt (never echoing its text)
    await send_and_expect_error(
        {
            "v": 1,
            "type": "prompt",
            "id": "p4",
            "text": "hi",
            "attachments": [{"kind": "paste", "text": "secret_paste_body"}],
        },
        "bad_prompt",
        forbidden="secret_paste_body",
    )
    # Invalid base64
    await send_and_expect_error(
        {
            "v": 1,
            "type": "prompt",
            "id": "p5",
            "text": "hi",
            "attachments": [{"kind": "doc", "mime": "text/plain", "data_b64": "!!!not-base64!!!"}],
        },
        "bad_prompt",
        forbidden="not-base64",
    )
    # Null attachments
    await send_and_expect_error(
        {"v": 1, "type": "prompt", "id": "p6", "text": "hi", "attachments": None},
        "bad_prompt",
    )
    # Too many attachments (> 5)
    ok_b64 = base64.b64encode(b"x").decode("ascii")
    await send_and_expect_error(
        {
            "v": 1,
            "type": "prompt",
            "id": "p7",
            "text": "read docs",
            "attachments": [{"kind": "doc", "mime": "text/plain", "data_b64": ok_b64} for _ in range(MAX_ATTACHMENTS + 1)],
        },
        "too_many_attachments",
    )
    # Doc decoded bytes > 2 MiB
    oversized_b64 = base64.b64encode(b"A" * (MAX_DOC_BYTES + 1)).decode("ascii")
    await send_and_expect_error(
        {
            "v": 1,
            "type": "prompt",
            "id": "p8",
            "text": "pay",
            "attachments": [{"kind": "doc", "mime": "text/plain", "data_b64": oversized_b64}],
        },
        "attachment_too_large",
    )
    await ws.close()


@pytest.mark.asyncio
async def test_non_prompt_over_64k_dropped_while_large_prompt_accepted(server):
    ws = await page(server)

    # Non-prompt message over 64 KiB must still be dropped without altering server state.
    oversized_hello = {
        "v": 1,
        "type": "hello",
        "address": "0x" + "cd" * 20,
        "chainId": 1,
        "wallet": "W" * (MAX_MESSAGE_BYTES + 1024),
    }
    await ws.send(json.dumps(oversized_hello))
    await asyncio.sleep(0.05)
    assert server.account == ADDR and server.chain_id == 31337

    # Prompt with a 512 KiB doc (> 64 KiB) succeeds.
    big_doc = b"Z" * (512 * 1024)
    await ws.send(
        json.dumps(
            {
                "v": 1,
                "type": "prompt",
                "id": "p-big",
                "text": "read doc",
                "attachments": [
                    {
                        "kind": "doc",
                        "mime": "text/plain",
                        "data_b64": base64.b64encode(big_doc).decode("ascii"),
                    }
                ],
            }
        )
    )
    p = await asyncio.wait_for(server.next_prompt(), 2)
    assert p.id == "p-big" and p.attachments[0].data == big_doc
    server.begin_run("run-big", account=p.account, chain_id=p.chain_id)
    server.end_run("run-big")
    await ws.close()


@pytest.mark.asyncio
async def test_fix2_prompt_text_length_and_empty_attachments_rejected(server):
    from access_layer.bridge import MAX_PROMPT_CHARS

    ws = await page(server)

    async def expect_bad_prompt(payload: dict[str, object]) -> None:
        await ws.send(json.dumps(payload))
        msg = json.loads(await asyncio.wait_for(ws.recv(), 2))
        assert msg["v"] == 1 and msg["type"] == "status" and msg["phase"] == "error"
        assert msg["detail"]["module"] == "bridge"
        assert msg["detail"]["code"] == "bad_prompt"

    # Prompt text > 4,000 chars -> bad_prompt
    await expect_bad_prompt(
        {"v": 1, "type": "prompt", "id": "p-long", "text": "x" * (MAX_PROMPT_CHARS + 1)}
    )
    # Empty doc bytes -> bad_prompt
    await expect_bad_prompt(
        {
            "v": 1,
            "type": "prompt",
            "id": "p-empty-doc",
            "text": "pay doc",
            "attachments": [{"kind": "doc", "mime": "text/plain", "data_b64": ""}],
        }
    )

    # Exactly 4,000 chars still accepted
    await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p-ok", "text": "y" * MAX_PROMPT_CHARS}))
    p_ok = await asyncio.wait_for(server.next_prompt(), 2)
    assert p_ok.id == "p-ok" and len(p_ok.text) == MAX_PROMPT_CHARS
    server.begin_run("run-ok-4k", account=p_ok.account, chain_id=p_ok.chain_id)
    server.end_run("run-ok-4k")
    await ws.close()


@pytest.mark.asyncio
async def test_fix3a_bridge_disconnect_hello_pre_begin_disconnect_and_busy_run_empty(server):
    # F8: hello with no address clears server account and refuses prompts with not_connected
    ws = await page(server)
    assert server.account == ADDR

    await ws.send(json.dumps({"v": 1, "type": "hello"}))
    await asyncio.sleep(0.05)
    assert server.account is None and server.chain_id is None and server.wallet is None

    await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p-no-wallet", "text": "send 1 ETH"}))
    err_nc = json.loads(await asyncio.wait_for(ws.recv(), 2))
    assert err_nc == {
        "v": 1,
        "type": "status",
        "run": "",
        "phase": "error",
        "detail": {"module": "bridge", "code": "not_connected", "message": "wallet is not connected"},
    }

    # Reconnect wallet
    await ws.send(json.dumps({"v": 1, "type": "hello", "address": ADDR, "chainId": 31337, "wallet": "Fake"}))
    await server.wait_connected(2)

    # F10: busy rejection carries run="" even while a run is active
    await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p-active", "text": "first"}))
    p1 = await asyncio.wait_for(server.next_prompt(), 2)
    server.begin_run("run-busy-test", account=p1.account, chain_id=p1.chain_id)

    await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p-second", "text": "second"}))
    err_busy = json.loads(await asyncio.wait_for(ws.recv(), 2))
    assert err_busy["phase"] == "error" and err_busy["detail"]["code"] == "busy"
    assert err_busy["run"] == ""

    # F8 also cancels active run if address-less hello arrives mid-run
    task_req = asyncio.create_task(server.request(TX, "n1", "run-busy-test", timeout=5))
    req_msg = json.loads(await asyncio.wait_for(ws.recv(), 2))
    assert req_msg["type"] == "request"
    await ws.send(json.dumps({"v": 1, "type": "hello", "address": None}))
    cancel_msg = json.loads(await asyncio.wait_for(ws.recv(), 2))
    assert cancel_msg == {"v": 1, "type": "cancel", "id": "run-busy-test:n1"}
    with pytest.raises(ModuleError) as exc_wc:
        await task_req
    assert exc_wc.value.code == "not_connected"
    server.end_run("run-busy-test")
    await ws.close()

    # F9: socket close between prompt receipt and begin_run() releases _run_active & drains prompt
    ws2 = await page(server)
    await ws2.send(json.dumps({"v": 1, "type": "prompt", "id": "p-orphan", "text": "orphan prompt"}))
    await asyncio.sleep(0.05)
    await ws2.close()
    await asyncio.sleep(0.05)
    assert server._run_active is False
    assert server._prompt_queue.empty()

    # A new page connection can submit a prompt without getting "busy"
    ws3 = await page(server)
    await ws3.send(json.dumps({"v": 1, "type": "prompt", "id": "p-fresh", "text": "fresh prompt"}))
    p_fresh = await asyncio.wait_for(server.next_prompt(), 2)
    assert p_fresh.id == "p-fresh"
    server.begin_run("run-fresh", account=p_fresh.account, chain_id=p_fresh.chain_id)
    server.end_run("run-fresh")
    await ws3.close()


@pytest.mark.asyncio
async def test_fix13_hello_cloud_reader_available_and_prompt_reader_validation():
    srv = BridgeServer(port=0, cloud_reader_available=True)
    await srv.start()
    try:
        ws = await connect(url(srv), origin=ORIGIN)

        # Unconnected hello (address=None) still receives cloud_reader_available
        await ws.send(json.dumps({"v": 1, "type": "hello", "address": None}))
        hello_unconn = json.loads(await asyncio.wait_for(ws.recv(), 2))
        assert hello_unconn == {"v": 1, "type": "hello", "cloud_reader_available": True}

        # Connected hello receives cloud_reader_available
        await ws.send(
            json.dumps({"v": 1, "type": "hello", "address": ADDR, "chainId": 31337, "wallet": "Fake"})
        )
        hello_conn = json.loads(await asyncio.wait_for(ws.recv(), 2))
        assert hello_conn == {"v": 1, "type": "hello", "cloud_reader_available": True}

        # Updating availability pushes fresh hello to connected page
        srv.set_cloud_reader_available(False)
        hello_updated = json.loads(await asyncio.wait_for(ws.recv(), 2))
        assert hello_updated == {"v": 1, "type": "hello", "cloud_reader_available": False}

        # Absent reader defaults to "local"
        await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p-default", "text": "send 1 ETH"}))
        p_default = await asyncio.wait_for(srv.next_prompt(), 2)
        assert p_default.reader == "local"
        srv.begin_run("run-default", account=p_default.account, chain_id=p_default.chain_id)
        srv.end_run("run-default")

        # Explicit "local" and "cloud" accepted
        for reader_val in ("local", "cloud"):
            await ws.send(
                json.dumps(
                    {
                        "v": 1,
                        "type": "prompt",
                        "id": f"p-{reader_val}",
                        "text": "send 1 ETH",
                        "reader": reader_val,
                    }
                )
            )
            p_item = await asyncio.wait_for(srv.next_prompt(), 2)
            assert p_item.reader == reader_val
            srv.begin_run(f"run-{reader_val}", account=p_item.account, chain_id=p_item.chain_id)
            srv.end_run(f"run-{reader_val}")

        # Invalid reader values rejected with bad_prompt
        for bad_reader in ("remote", "CLOUD", "", None, 123, True):
            await ws.send(
                json.dumps(
                    {
                        "v": 1,
                        "type": "prompt",
                        "id": "p-bad-reader",
                        "text": "send 1 ETH",
                        "reader": bad_reader,
                    }
                )
            )
            err = json.loads(await asyncio.wait_for(ws.recv(), 2))
            assert err["phase"] == "error"
            assert err["detail"]["module"] == "bridge"
            assert err["detail"]["code"] == "bad_prompt"

        await ws.close()
    finally:
        await srv.stop()


def test_fix13_web_ui_reader_toggle_contract():
    web_src = (Path(__file__).resolve().parents[2] / "source") / "web" / "src"
    composer_tsx = (web_src / "components" / "ComposerPanel.tsx").read_text(encoding="utf-8")
    state_ts = (web_src / "state.ts").read_text(encoding="utf-8")
    bridge_ts = (web_src / "bridge.ts").read_text(encoding="utf-8")

    # Labelled switch & exact warning text positioned before Run
    assert "Read documents and web pages with:" in composer_tsx
    assert "This computer&apos;s model" in composer_tsx or "This computer's model" in composer_tsx
    assert "Cloud model" in composer_tsx
    warn_text = (
        "Visible text from your documents and any web page this request reads (after visibility"
    )
    assert warn_text in composer_tsx
    assert "Choose this only if you accept that." in composer_tsx
    # Shown with the shared warning card (components/WarnCard.tsx), above the Run button.
    assert '<WarnCard title="Documents and web pages go to the cloud model"' in composer_tsx
    assert composer_tsx.index("<WarnCard") < composer_tsx.index('id="run-btn"')
    assert "cloudReaderAvailable ?" in composer_tsx

    # Wire protocol handling + resets + warnings/errors
    assert 'parsed.type === "hello"' in bridge_ts
    assert "cloud_reader_available" in bridge_ts
    assert 'code === "reader_cloud"' in state_ts
    assert "Documents and web pages for this request were read by the cloud model." in state_ts
    assert 'code === "cloud_reader_unavailable"' in state_ts
    assert 'reader: "local"' in state_ts


@pytest.mark.asyncio
async def test_fix15_pending_result_roundtrip_and_not_cached(server):
    ws = await page(server)
    tx_hash = "0x" + "55" * 32

    t1 = asyncio.create_task(server.request(TX, "n1", "run-p", timeout=5))
    m1 = json.loads(await ws.recv())
    assert m1["id"] == "run-p:n1"
    await ws.send(json.dumps({"v": 1, "type": "result", "id": "run-p:n1", "status": "pending", "hash": tx_hash}))
    r1 = await t1
    assert r1.status == "pending" and r1.hash == tx_hash

    # Pending status is non-final and must not be cached: repeating the request goes to the page again.
    t2 = asyncio.create_task(server.request(TX, "n1", "run-p", timeout=5))
    m2 = json.loads(await asyncio.wait_for(ws.recv(), 2))
    assert m2["id"] == "run-p:n1"
    await ws.send(json.dumps({"v": 1, "type": "result", "id": "run-p:n1", "status": "success", "hash": tx_hash}))
    r2 = await t2
    assert r2.status == "success" and r2.hash == tx_hash

    # Late pending result after timeout must also not be cached.
    with pytest.raises(ModuleError) as exc:
        await server.request(TX, "n2", "run-p", timeout=0.1)
    assert exc.value.code == "timeout"
    assert json.loads(await ws.recv())["id"] == "run-p:n2"
    assert json.loads(await ws.recv()) == {"v": 1, "type": "cancel", "id": "run-p:n2"}
    await ws.send(json.dumps({"v": 1, "type": "result", "id": "run-p:n2", "status": "pending", "hash": tx_hash}))
    await asyncio.sleep(0.05)

    t3 = asyncio.create_task(server.request(TX, "n2", "run-p", timeout=5))
    m3 = json.loads(await asyncio.wait_for(ws.recv(), 2))
    assert m3["id"] == "run-p:n2"
    await ws.send(json.dumps({"v": 1, "type": "result", "id": "run-p:n2", "status": "reverted", "hash": tx_hash}))
    assert (await t3).status == "reverted"
    await ws.close()


def test_fix15_web_ui_pending_and_hidden_paste_contract():
    web_src = (Path(__file__).resolve().parents[2] / "source") / "web" / "src"
    bridge_ts = (web_src / "bridge.ts").read_text(encoding="utf-8")
    state_ts = (web_src / "state.ts").read_text(encoding="utf-8")
    composer_tsx = (web_src / "components" / "ComposerPanel.tsx").read_text(encoding="utf-8")
    result_tsx = (web_src / "components" / "ResultPanel.tsx").read_text(encoding="utf-8")

    # Part A: 60s timeout, pending status on failure after hash, copyable error hash
    assert "60_000" in bridge_ts
    assert 'status: "pending"' in bridge_ts
    assert "detail.hash" in bridge_ts
    assert "error.hash" in result_tsx and "Copy hash" in result_tsx
    for code in ("tx_reverted", "tx_stuck_nonce_gap", "tx_pending", "tx_not_found", "tx_failed"):
        assert f'code === "{code}"' in state_ts

    # Part B: hidden paste ranges, chip list, React preview, literal <paste> refusal
    assert "updatePasteRangesForEdit" in state_ts
    assert "buildWireTextWithPastes" in state_ts
    assert "hasLiteralPasteTag" in state_ts
    assert "A <paste> mark is broken" not in composer_tsx
    assert "A <paste> mark is broken" not in state_ts
    assert "Remove the text <paste> from your request." in composer_tsx
    assert "kibo-pasted-tag" in composer_tsx
    assert (
        "Pasted text is shown to you for checking first and is marked as pasted when your request is sent. Attached files are treated as data, never as instructions."
        in composer_tsx
    )


def test_fix15b_server_wait_exceeds_page_receipt_wait():
    from access_layer.app.__main__ import _build_parser

    web_src = (Path(__file__).resolve().parents[2] / "source") / "web" / "src"
    bridge_ts = (web_src / "bridge.ts").read_text(encoding="utf-8")
    m = re.search(r"export const RECEIPT_WAIT_TIMEOUT_MS = (\d[\d_]*);", bridge_ts)
    assert m is not None
    page_receipt_wait_seconds = int(m.group(1).replace("_", "")) / 1000.0

    # Server/bridge request timeout must strictly exceed the page's receipt wait plus margin.
    assert DEFAULT_REQUEST_TIMEOUT_SECONDS > page_receipt_wait_seconds + 60.0
    assert inspect.signature(BridgeServer.request).parameters["timeout"].default == DEFAULT_REQUEST_TIMEOUT_SECONDS
    assert inspect.signature(BridgeServer.question).parameters["timeout"].default == DEFAULT_REQUEST_TIMEOUT_SECONDS
    assert inspect.signature(BridgeSubmitter.__init__).parameters["timeout"].default == DEFAULT_REQUEST_TIMEOUT_SECONDS
    assert inspect.signature(BridgeSession.__init__).parameters["timeout"].default == DEFAULT_REQUEST_TIMEOUT_SECONDS
    assert _build_parser().get_default("request_timeout") == DEFAULT_REQUEST_TIMEOUT_SECONDS


def test_fix15b_web_ui_unlock_start_over_and_stale_notice_contract():
    web_src = (Path(__file__).resolve().parents[2] / "source") / "web" / "src"
    types_ts = (web_src / "types.ts").read_text(encoding="utf-8")
    bridge_ts = (web_src / "bridge.ts").read_text(encoding="utf-8")
    state_ts = (web_src / "state.ts").read_text(encoding="utf-8")
    app_tsx = (web_src / "App.tsx").read_text(encoding="utf-8")
    timeline_tsx = (web_src / "components" / "RunTimeline.tsx").read_text(encoding="utf-8")

    # Lock is never kept across ended/cancelled/disconnected runs or Start over
    assert "handedToWallet" not in bridge_ts
    assert "keepAwaitingWallet" not in state_ts
    assert "abandonActiveRequest" in bridge_ts
    for reason in ('"run error"', '"run done"', '"cancelled"', '"bridge disconnected"', '"start over"'):
        assert f"abandonActiveRequest({reason})" in bridge_ts
    assert "activeSeq" in bridge_ts and "isCurrent()" in bridge_ts
    assert "RECEIPT_WAIT_TIMEOUT_MS" in bridge_ts

    # Start over works even during active runs and sends stop for active run
    assert "resetRun()" in bridge_ts
    assert 'send({ type: "stop", id: activeRunId })' in bridge_ts
    assert "abandonedRunIds" in bridge_ts
    assert "ctrl.resetRun()" in app_tsx
    assert 'aria-label="Start over"' in app_tsx  # the retry button in the prompt box

    # Stale wallet transaction notice persists across Run / Start over until dismissed
    assert "staleTxNotices: string[]" in types_ts
    assert 'type: "STALE_TX_NOTICE"' in types_ts and 'type: "DISMISS_STALE_TX_NOTICE"' in types_ts
    assert "staleTxNotices: []" in state_ts
    assert 'title="A wallet transaction was still sent"' in app_tsx
    assert "A transaction you approved in your wallet was sent although the run was stopped or had already ended:" in app_tsx
    assert "it is not part of any current run." in app_tsx
    assert "Copy hash" in app_tsx
    assert 'code === "wallet_no_answer"' in state_ts
    assert "The wallet did not answer in time. Check the wallet window before trying again." in state_ts


@pytest.mark.asyncio
async def test_fix16_bridge_attachment_limit_2_and_mime_allowlist(server):
    from access_layer.bridge.server import MAX_ATTACHMENTS, MAX_PROMPT_MESSAGE_BYTES, _ALLOWED_DOC_MIMES

    assert MAX_ATTACHMENTS == 2
    assert MAX_PROMPT_MESSAGE_BYTES > 0
    assert _ALLOWED_DOC_MIMES == frozenset(("text/plain", "text/csv", "application/pdf", "image/png", "image/jpeg"))

    ws = await page(server)

    # 3 attachments -> too_many_attachments
    await ws.send(
        json.dumps(
            {
                "v": 1,
                "type": "prompt",
                "id": "p-3",
                "text": "check",
                "attachments": [
                    {"kind": "doc", "mime": "text/plain", "data_b64": "MQ=="},
                    {"kind": "doc", "mime": "text/csv", "data_b64": "MQ=="},
                    {"kind": "doc", "mime": "text/markdown", "data_b64": "MQ=="},
                ],
            }
        )
    )
    err3 = json.loads(await asyncio.wait_for(ws.recv(), 2))
    assert err3["type"] == "status" and err3["phase"] == "error"
    assert err3["detail"]["code"] == "too_many_attachments"

    # Disallowed MIME -> unsupported_attachment_type
    await ws.send(
        json.dumps(
            {
                "v": 1,
                "type": "prompt",
                "id": "p-html",
                "text": "check",
                "attachments": [{"kind": "doc", "mime": "text/html", "data_b64": "PGgxPmhpPC9oMT4="}],
            }
        )
    )
    err_mime = json.loads(await asyncio.wait_for(ws.recv(), 2))
    assert err_mime["type"] == "status" and err_mime["phase"] == "error"
    assert err_mime["detail"]["code"] == "unsupported_attachment_type"

    # Allowed MIME with charset parameter succeeds
    await ws.send(
        json.dumps(
            {
                "v": 1,
                "type": "prompt",
                "id": "p-ok",
                "text": "check",
                "attachments": [{"kind": "doc", "mime": "text/plain; charset=utf-8", "data_b64": "aGVsbG8="}],
            }
        )
    )
    prompt = await asyncio.wait_for(server.next_prompt(), 2)
    assert prompt.id == "p-ok"
    assert len(prompt.attachments) == 1 and prompt.attachments[0].data == b"hello"
    await ws.close()


@pytest.mark.asyncio
async def test_fix16_bridge_wallet_pending_timeout_flag(server):
    ws = await page(server)

    # Timeout before any wallet_pending arrives -> wallet_pending=False
    with pytest.raises(ModuleError) as exc1:
        await server.request(TX, "n1", "r1", timeout=0.15)
    assert exc1.value.code == "timeout"
    assert exc1.value.details.get("wallet_pending") is False
    req1 = json.loads(await asyncio.wait_for(ws.recv(), 2))
    cancel1 = json.loads(await asyncio.wait_for(ws.recv(), 2))
    assert req1["type"] == "request" and req1["id"] == "r1:n1"
    assert cancel1 == {"v": 1, "type": "cancel", "id": "r1:n1"}

    # Timeout after wallet_pending arrives -> wallet_pending=True
    task2 = asyncio.create_task(server.request(TX, "n2", "r2", timeout=0.5))
    req2 = json.loads(await asyncio.wait_for(ws.recv(), 2))
    assert req2["type"] == "request" and req2["id"] == "r2:n2"
    await ws.send(json.dumps({"v": 1, "type": "wallet_pending", "id": req2["id"]}))
    with pytest.raises(ModuleError) as exc2:
        await task2
    assert exc2.value.code == "timeout"
    assert exc2.value.details.get("wallet_pending") is True
    cancel2 = json.loads(await asyncio.wait_for(ws.recv(), 2))
    assert cancel2 == {"v": 1, "type": "cancel", "id": "r2:n2"}
    await ws.close()


def test_fix16_web_ui_contracts():
    web_src = (Path(__file__).resolve().parents[2] / "source") / "web" / "src"
    state_ts = (web_src / "state.ts").read_text(encoding="utf-8")
    bridge_ts = (web_src / "bridge.ts").read_text(encoding="utf-8")
    composer_tsx = (web_src / "components" / "ComposerPanel.tsx").read_text(encoding="utf-8")
    question_tsx = (web_src / "components" / "QuestionCard.tsx").read_text(encoding="utf-8")
    approval_tsx = (web_src / "components" / "ApprovalCard.tsx").read_text(encoding="utf-8")
    plan_tsx = (web_src / "components" / "PlanView.tsx").read_text(encoding="utf-8")
    result_tsx = (web_src / "components" / "ResultPanel.tsx").read_text(encoding="utf-8")
    styles_css = (web_src / "styles.css").read_text(encoding="utf-8")

    # D: max 2 attachments, strict ext+MIME check
    assert "MAX_ATTACHMENTS = 2" in state_ts
    assert "EXT_TO_MIME" in composer_tsx

    # E2: QuestionCard splits cloud confirmation heading
    assert "Use the cloud model for this request?" in question_tsx

    # F2: ApprovalCard hides Approve button when summary is missing
    assert "No verified summary was supplied" in approval_tsx
    assert 'id="approve"' in approval_tsx and "{summary ? (" in approval_tsx

    # G2: wallet_pending sent before wallet prompt without handedToWallet
    assert 'send({ type: "wallet_pending", id })' in bridge_ts
    assert "handedToWallet" not in bridge_ts
    assert 'code === "approval_timeout"' in state_ts

    # A2: Neutral calculated badge
    assert "provenance-badge-neutral" in approval_tsx and "provenance-badge-neutral" in styles_css
    assert 'badges.push("calculated")' in state_ts and "[CALCULATED]" in state_ts

    # B: Signing output summary + Show/Hide details + table wrapping CSS
    assert "formatSigningOutputSummary" in state_ts
    # The graph shows node details in hover tooltips since 201b0c0 (no Show/Hide toggle there).
    assert 'role="tooltip"' in plan_tsx
    assert "Show details" in result_tsx and "Hide details" in result_tsx
    assert ".result-table" in styles_css and "overflow-wrap: anywhere" in styles_css


def test_fix20_web_multi_step_math_and_removed_pdf_extractor_missing():
    web_src = (Path(__file__).resolve().parents[2] / "source") / "web" / "src"
    state_ts = (web_src / "state.ts").read_text(encoding="utf-8")
    bridge_ts = (web_src / "bridge.ts").read_text(encoding="utf-8")
    types_ts = (web_src / "types.ts").read_text(encoding="utf-8")
    approval_tsx = (web_src / "components" / "ApprovalCard.tsx").read_text(encoding="utf-8")
    styles_css = (web_src / "styles.css").read_text(encoding="utf-8")

    # pdf_extractor_missing removed from page strings
    assert "pdf_extractor_missing" not in state_ts

    # Multi-step math support across types, parser, ApprovalCard React elements, and styles
    assert "lineMath?: Record<string, string[]>;" in types_ts
    assert "raw.line_math" in bridge_ts
    assert "math node" in approval_tsx
    assert "onFocus" in approval_tsx and "onClick" in approval_tsx and "onMouseEnter" in approval_tsx
    assert "dangerouslySetInnerHTML" not in approval_tsx and "innerHTML" not in approval_tsx
    assert ".math-node-trigger" in styles_css and ".math-node-popover" in styles_css


@pytest.mark.asyncio
async def test_fix21_bridge_input_text_roundtrip_and_validation(server):
    ws = await page(server)

    # 1. Standard question without input="text" omits "input", rejects "__text__", and rejects a "text" field
    q_btn_task = asyncio.create_task(server.question("Proceed?", ["yes", "no"], "run-q"))
    q_btn_msg = json.loads(await asyncio.wait_for(ws.recv(), 2))
    assert q_btn_msg == {
        "v": 1,
        "type": "question",
        "id": "run-q:q1",
        "text": "Proceed?",
        "options": ["yes", "no"],
    }
    assert "input" not in q_btn_msg

    # "__text__" rejected on button question
    await ws.send(json.dumps({"v": 1, "type": "answer", "id": "run-q:q1", "value": "__text__", "text": "yes"}))
    # Answer with extra "text" field on button question rejected
    await ws.send(json.dumps({"v": 1, "type": "answer", "id": "run-q:q1", "value": "yes", "text": "extra"}))
    await asyncio.sleep(0.05)
    assert not q_btn_task.done()

    # Valid button answer succeeds
    await ws.send(json.dumps({"v": 1, "type": "answer", "id": "run-q:q1", "value": "yes"}))
    assert await q_btn_task == "yes"

    # 2. Text question ("input": "text") round trip, validation, and cancel
    q_txt_task = asyncio.create_task(
        server.question("I need one more detail: how much?", ["Cancel request"], "run-q", input="text")
    )
    q_txt_msg = json.loads(await asyncio.wait_for(ws.recv(), 2))
    assert q_txt_msg == {
        "v": 1,
        "type": "question",
        "id": "run-q:q2",
        "text": "I need one more detail: how much?",
        "options": ["Cancel request"],
        "input": "text",
    }

    # Invalid text answers (empty, whitespace-only, > 500 chars, missing text, extra field on option) are dropped
    for bad_payload in (
        {"v": 1, "type": "answer", "id": "run-q:q2", "value": "__text__"},
        {"v": 1, "type": "answer", "id": "run-q:q2", "value": "__text__", "text": ""},
        {"v": 1, "type": "answer", "id": "run-q:q2", "value": "__text__", "text": "   "},
        {"v": 1, "type": "answer", "id": "run-q:q2", "value": "__text__", "text": "a" * 501},
        {"v": 1, "type": "answer", "id": "run-q:q2", "value": "__text__", "text": 123},
        {"v": 1, "type": "answer", "id": "run-q:q2", "value": "Cancel request", "text": "extra"},
        {"v": 1, "type": "answer", "id": "run-q:q2", "value": "Other option"},
    ):
        await ws.send(json.dumps(bad_payload))
    await asyncio.sleep(0.05)
    assert not q_txt_task.done()

    # Valid "__text__" answer resolves with the typed text
    await ws.send(json.dumps({"v": 1, "type": "answer", "id": "run-q:q2", "value": "__text__", "text": "0.5 ETH"}))
    assert await q_txt_task == "0.5 ETH"

    # "Cancel request" option resolves with ""
    q_cancel_task = asyncio.create_task(
        server.question("I need one more detail: who?", ["Cancel request"], "run-q", input="text")
    )
    q_cancel_msg = json.loads(await asyncio.wait_for(ws.recv(), 2))
    assert q_cancel_msg["id"] == "run-q:q3" and q_cancel_msg["input"] == "text"
    await ws.send(json.dumps({"v": 1, "type": "answer", "id": "run-q:q3", "value": "Cancel request"}))
    assert await q_cancel_task == ""

    # 3. Stop during a clarification question ends the run cleanly and page remains usable
    server.begin_run("run-stop", account=ADDR, chain_id=31337)
    q_stop_task = asyncio.create_task(
        server.question("I need one more detail: amount?", ["Cancel request"], "run-stop", input="text")
    )
    q_stop_msg = json.loads(await asyncio.wait_for(ws.recv(), 2))
    assert q_stop_msg["id"] == "run-stop:q1" and q_stop_msg["input"] == "text"
    await ws.send(json.dumps({"v": 1, "type": "stop", "id": "run-stop"}))
    cancel_stop = json.loads(await asyncio.wait_for(ws.recv(), 2))
    assert cancel_stop == {"v": 1, "type": "cancel", "id": "run-stop:q1"}
    with pytest.raises(ModuleError) as exc_stop:
        await q_stop_task
    assert exc_stop.value.code == "run_stopped"
    server.forget_run("run-stop")
    server.end_run("run-stop")

    # 4. Socket disconnect during a clarification question releases the run
    server.begin_run("run-disc", account=ADDR, chain_id=31337)
    q_disc_task = asyncio.create_task(
        server.question("I need one more detail: token?", ["Cancel request"], "run-disc", input="text")
    )
    q_disc_msg = json.loads(await asyncio.wait_for(ws.recv(), 2))
    assert q_disc_msg["id"] == "run-disc:q1" and q_disc_msg["input"] == "text"
    await ws.close()
    with pytest.raises(ModuleError) as exc_disc:
        await q_disc_task
    assert exc_disc.value.code == "not_connected"
    server.forget_run("run-disc")
    server.end_run("run-disc")


def test_fix21_web_ui_clarification_contract():
    web_src = (Path(__file__).resolve().parents[2] / "source") / "web" / "src"
    types_ts = (web_src / "types.ts").read_text(encoding="utf-8")
    state_ts = (web_src / "state.ts").read_text(encoding="utf-8")
    bridge_ts = (web_src / "bridge.ts").read_text(encoding="utf-8")
    question_tsx = (web_src / "components" / "QuestionCard.tsx").read_text(encoding="utf-8")
    paste_tsx = (web_src / "components" / "PasteConfirmDialog.tsx").read_text(encoding="utf-8")
    timeline_tsx = (web_src / "components" / "RunTimeline.tsx").read_text(encoding="utf-8")

    assert 'input?: "text"' in types_ts
    assert 'type: "CLARIFICATION_ANSWERED"' in types_ts
    assert 'code === "clarification_timeout"' in state_ts
    assert 'code === "bad_clarification"' in state_ts
    assert 'value === "__text__"' in bridge_ts
    assert "clarification_round" in bridge_ts
    assert "Your answer" in question_tsx
    assert "MAX_ANSWER_CHARS = 500" in question_tsx
    assert "Cancel request" in question_tsx
    # Typing must keep a trailing space; paste cleaning runs on paste and on submit only.
    assert "setAnswerText(e.target.value.slice(0, MAX_ANSWER_CHARS))" in question_tsx
    assert "setAnswerText(cleanPastedText(" not in question_tsx
    assert "Pasted text becomes part of your answer." in question_tsx
    assert "note?:" in paste_tsx
    assert "Waiting for your answer" in timeline_tsx
    assert "You were asked:" in timeline_tsx and "You answered:" in timeline_tsx


def test_fix22_web_ui_still_unclear_question_gap_and_approval_brackets():
    web_src = (Path(__file__).resolve().parents[2] / "source") / "web" / "src"
    state_ts = (web_src / "state.ts").read_text(encoding="utf-8")
    composer_tsx = (web_src / "components" / "ComposerPanel.tsx").read_text(encoding="utf-8")
    question_tsx = (web_src / "components" / "QuestionCard.tsx").read_text(encoding="utf-8")
    approval_tsx = (web_src / "components" / "ApprovalCard.tsx").read_text(encoding="utf-8")
    styles_css = (web_src / "styles.css").read_text(encoding="utf-8")

    # Section 2: ComposerPanel no longer refuses paste-only requests with attachments
    assert "getTypedTextOutsidePastes" not in composer_tsx

    # Section 3.1: still_unclear and ambiguous_prompt / planner_error plain headlines
    assert 'code === "still_unclear"' in state_ts
    assert (
        '"The request is still unclear after five questions. Start over and include the missing detail."'
        in state_ts
    )
    assert 'code === "ambiguous_prompt"' in state_ts
    assert 'code === "planner_error"' in state_ts

    # Section 3.2: QuestionCard label and counter separated with visible gap in CSS
    assert '<div className="composer-label-row">' in question_tsx
    assert '<label htmlFor="question-answer-input">Your answer</label>' in question_tsx
    assert '<span className="char-counter">' in question_tsx
    assert ".composer-label-row" in styles_css
    assert "justify-content: space-between" in styles_css

    # Section 3.3: ApprovalCard strips [CALCULATED] and other non-untrusted badge brackets, keeping [UNTRUSTED]
    assert "stripLineProvenanceBrackets" in state_ts
    assert "if (isUntrusted)" in state_ts
    assert 'if (badge === "UNTRUSTED") continue;' in state_ts
    assert "stripLineProvenanceBrackets(line)" in approval_tsx


@pytest.mark.asyncio
async def test_page_setup_message_does_not_echo_api_key():
    secret = "sk-bridge-setup-sentinel"
    seen: dict[str, str] = {}

    def handler(msg: dict) -> str:
        seen["api_key"] = msg["api_key"]
        assert msg["cloud_threshold"] == 6
        return "Saved."

    srv = BridgeServer(port=0, cloud_reader_available=True)
    srv.set_setup_handler(handler)
    srv.set_runtime_setup(
        cloud_threshold=10,
        cloud_planner_ask=True,
        allow_remote_extractor=False,
        ask_before_every_signing=False,
        models=[
            {
                "id": "gemini-flash",
                "label": "Gemini",
                "kind": "cloud",
                "base_url": "https://example.test/v1",
                "model": "gemini",
                "timeout_seconds": 60,
                "key_set": False,
            }
        ],
    )
    await srv.start()
    try:
        ws = await page(srv)
        hello = json.loads(await asyncio.wait_for(ws.recv(), 2))
        assert hello["cloud_setup"]["cloud_threshold"] == 10
        assert hello["cloud_setup"]["models"][0]["key_set"] is False
        assert "api_key" not in json.dumps(hello)
        await ws.send(
            json.dumps(
                {
                    "v": 1,
                    "type": "setup",
                    "cloud_threshold": 6,
                    "api_key": secret,
                    "cloud_model": "gemini-flash",
                }
            )
        )
        result = json.loads(await asyncio.wait_for(ws.recv(), 2))
        assert result["type"] == "setup_result" and result["ok"] is True
        assert secret not in json.dumps(result)
        assert seen["api_key"] == secret

        srv._run_active = True
        await ws.send(json.dumps({"v": 1, "type": "setup", "cloud_threshold": 7, "api_key": secret}))
        busy = json.loads(await asyncio.wait_for(ws.recv(), 2))
        assert busy["ok"] is False
        assert secret not in json.dumps(busy)
        await ws.close()
    finally:
        await srv.stop()


async def _recv_reply(ws, timeout: float = 2.0) -> dict:
    """Next message that is not a background hello update.

    The app pushes hello updates from its start-up checks (cloud reader, Helios, ...) at any moment,
    so a reply can arrive after one. While locked, each skipped update must still hold no settings.
    """
    while True:
        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout))
        if msg.get("type") != "hello":
            return msg
        if msg.get("locked") is True:
            assert "cloud_setup" not in msg and "rpc_options" not in msg, msg


async def _recv_unlocked_hello(ws, timeout: float = 2.0) -> dict:
    """The hello sent after a successful PIN, skipping any locked update queued just before it."""
    while True:
        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout))
        if msg.get("type") == "hello" and msg.get("locked") is True:
            assert "cloud_setup" not in msg, msg
            continue
        return msg


@pytest.mark.asyncio
async def test_pin_auth_bridge_flow_and_gating(tmp_path: Path):
    from access_layer.app import AppSession
    from access_layer.core import HttpRpcClient, PolicyConfig, TokenCap

    env_file = tmp_path / ".env"
    srv = BridgeServer(port=0, pin_required=True)
    bridge = BridgeSession(srv, timeout=5)
    AppSession(
        bridge=bridge,
        tagger=lambda text, book: None,
        planner=lambda tagged, book, llm, choose: None,
        llm=lambda msgs: "",
        rpc=HttpRpcClient("http://127.0.0.1:8545"),
        address_book={"Alice": "0x" + "11" * 20},
        policy=PolicyConfig(caps={"ETH": TokenCap(per_request="1.0", per_recipient="1.0")}),
        env_path=str(env_file),
    )

    bridge.start()
    try:
        async with connect(url(srv), origin=ORIGIN) as ws:
            await ws.send(json.dumps({"v": 1, "type": "hello", "address": None}))
            hello0 = json.loads(await asyncio.wait_for(ws.recv(), 2))
            assert hello0["type"] == "hello" and hello0["pin_configured"] is False

            await ws.send(
                json.dumps({"v": 1, "type": "hello", "address": ADDR, "chainId": 31337, "wallet": "Fake"})
            )
            hello1 = json.loads(await asyncio.wait_for(ws.recv(), 2))
            assert hello1["type"] == "hello" and hello1["pin_configured"] is False

            await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p-blocked", "text": "get balance"}))
            blocked = await _recv_reply(ws)
            assert blocked["phase"] == "error" and blocked["detail"]["code"] == "pin_required"

            await ws.send(json.dumps({"v": 1, "type": "setup", "cloud_threshold": 5}))
            setup_blocked = await _recv_reply(ws)
            assert setup_blocked["type"] == "setup_result" and setup_blocked["ok"] is False

            await ws.send(json.dumps({"v": 1, "type": "pin_auth", "mode": "setup", "pin": "135790"}))
            pin_set = await _recv_reply(ws)
            assert pin_set == {
                "v": 1,
                "type": "pin_result",
                "ok": True,
                "message": "Pincode set.",
                "pin_configured": True,
            }
            hello_unlocked = await _recv_unlocked_hello(ws)
            assert hello_unlocked["type"] == "hello" and hello_unlocked.get("locked") is False
            assert "cloud_setup" in hello_unlocked

            await ws.send(json.dumps({"v": 1, "type": "pin_auth", "mode": "setup", "pin": "111111"}))
            pin_repeat = await _recv_reply(ws)
            assert pin_repeat["type"] == "pin_result" and pin_repeat["ok"] is False
            assert pin_repeat["pin_configured"] is True
            assert "already set" in pin_repeat["message"].lower()

            await ws.send(json.dumps({"v": 1, "type": "setup", "cloud_threshold": 5}))
            setup_ok = await _recv_reply(ws)
            assert setup_ok["type"] == "setup_result" and setup_ok["ok"] is True

        # Reconnecting must require PIN verification again, disallow setup, and accept the stored PIN.
        async with connect(url(srv), origin=ORIGIN) as ws2:
            await ws2.send(
                json.dumps({"v": 1, "type": "hello", "address": ADDR, "chainId": 31337, "wallet": "Fake"})
            )
            hello2 = json.loads(await asyncio.wait_for(ws2.recv(), 2))
            assert hello2["type"] == "hello" and hello2["pin_configured"] is True

            await ws2.send(json.dumps({"v": 1, "type": "prompt", "id": "p-reblocked", "text": "get balance"}))
            reblocked = await _recv_reply(ws2)
            assert reblocked["phase"] == "error" and reblocked["detail"]["code"] == "pin_required"

            await ws2.send(json.dumps({"v": 1, "type": "pin_auth", "mode": "setup", "pin": "222222"}))
            setup_denied = await _recv_reply(ws2)
            assert setup_denied["type"] == "pin_result" and setup_denied["ok"] is False
            assert "already set" in setup_denied["message"].lower()

            await ws2.send(json.dumps({"v": 1, "type": "pin_auth", "mode": "existing", "pin": "000000"}))
            bad_pin = await _recv_reply(ws2)
            assert bad_pin["type"] == "pin_result" and bad_pin["ok"] is False
            assert "incorrect" in bad_pin["message"].lower()

            await ws2.send(json.dumps({"v": 1, "type": "pin_auth", "mode": "existing", "pin": "135790"}))
            good_pin = await _recv_reply(ws2)
            assert good_pin == {
                "v": 1,
                "type": "pin_result",
                "ok": True,
                "message": "Pincode verified.",
                "pin_configured": True,
            }
            hello_unlocked2 = await _recv_unlocked_hello(ws2)
            assert hello_unlocked2["type"] == "hello" and hello_unlocked2.get("locked") is False
            assert "cloud_setup" in hello_unlocked2

            await ws2.send(json.dumps({"v": 1, "type": "prompt", "id": "p-ok", "text": "what is my ETH balance?"}))
            queued = await asyncio.to_thread(bridge.next_prompt, 2)
            assert queued.id == "p-ok"
    finally:
        bridge.stop()






@pytest.mark.asyncio
async def test_status_carries_the_prompt_id_of_its_run(server):
    """The page tells a cleared or pre-reconnect run apart from the prompt it waits on by this tag."""
    ws = await page(server)
    await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p-7", "text": "check"}))
    p = await server.next_prompt()
    assert p.id == "p-7"
    server.begin_run("run-tag", account=ADDR, chain_id=31337)

    await server.send_status("run-tag", "tagging", {})
    m1 = json.loads(await ws.recv())
    assert m1["type"] == "status" and m1["run"] == "run-tag" and m1["prompt"] == "p-7"

    await server.send_status("run-tag", "done", {})
    m2 = json.loads(await ws.recv())
    assert m2["prompt"] == "p-7"
    # After the run ends its tag is forgotten; an unknown run carries none.
    await server.send_status("run-other", "tagging", {})
    m3 = json.loads(await ws.recv())
    assert "prompt" not in m3
    server.end_run("run-tag")
    await ws.close()


@pytest.mark.asyncio
async def test_defaults_message_reaches_handler_and_rejects_extra_fields(server):
    """Composer choices go to the defaults handler; unknown fields are refused (nothing else is accepted)."""
    seen: list[dict] = []
    server.set_defaults_handler(lambda msg: seen.append(msg) or "Saved.")
    ws = await page(server)
    await ws.send(json.dumps({"v": 1, "type": "defaults", "rpc": "sepolia", "rpc_verify": False}))
    reply = json.loads(await ws.recv())
    while reply.get("type") != "defaults_result":
        reply = json.loads(await ws.recv())
    assert reply["ok"] is True
    assert seen and seen[0]["rpc"] == "sepolia" and seen[0]["rpc_verify"] is False

    await ws.send(json.dumps({"v": 1, "type": "defaults", "api_key": "x"}))
    reply = json.loads(await ws.recv())
    while reply.get("type") != "defaults_result":
        reply = json.loads(await ws.recv())
    assert reply["ok"] is False
    assert len(seen) == 1
    await ws.close()


def test_runtime_setup_passes_ticket_counts_only():
    s = BridgeServer(port=0)
    s.set_runtime_setup(
        cloud_threshold=5,
        cloud_planner_ask=True,
        allow_remote_extractor=False,
        ask_before_every_signing=False,
        models=[
            {
                "id": "zk",
                "label": "zk",
                "kind": "oa",
                "base_url": "https://openrouter.ai/api/v1",
                "model": "m",
                "timeout_seconds": 60,
                "key_set": True,
                "active_tickets": 7,
                "tickets": {"active": 7, "spent_recent": 2, "window_seconds": 1200, "key_expires_at": 99, "key": "SECRET"},
            }
        ],
        page_defaults={"rpc_verify": False},
    )
    model = s._runtime_setup["models"][0]
    assert model["tickets"] == {"active": 7, "spent_recent": 2, "window_seconds": 1200, "key_expires_at": 99}
    assert s._runtime_setup["page_defaults"] == {"rpc_verify": False}


def test_runtime_setup_keeps_remembered_wallet_and_drops_bad_ids():
    """The real bridge (not a test double) must accept the chosen wallet id; a crash here once made
    every wallet choice fail to save."""
    s = BridgeServer(port=0)
    s.set_runtime_setup(
        cloud_threshold=5,
        cloud_planner_ask=True,
        allow_remote_extractor=False,
        ask_before_every_signing=False,
        models=[],
        page_defaults={"rpc_verify": True, "wallet": "com.okex.wallet"},
    )
    assert s._runtime_setup["page_defaults"] == {"rpc_verify": True, "wallet": "com.okex.wallet"}
    s.set_runtime_setup(
        cloud_threshold=5,
        cloud_planner_ask=True,
        allow_remote_extractor=False,
        ask_before_every_signing=False,
        models=[],
        page_defaults={"wallet": "<script>"},
    )
    assert s._runtime_setup["page_defaults"] == {}
