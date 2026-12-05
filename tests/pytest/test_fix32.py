"""FIX32 tests: remote Sepolia RPCs, Helios verification, bridge contract, egress, and refusals."""
from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path
import threading
from typing import Any

import pytest
from websockets.asyncio.client import connect as ws_connect

from access_layer.app.egress import EgressRecorder
from access_layer.app.helios import (
    HeliosManager,
    HeliosSettings,
    build_helios_command,
)
from access_layer.app.session import AppSession, RpcOption, load_settings
from access_layer.bridge import BridgePrompt, BridgeServer, BridgeSession
from access_layer.core import ModuleError, PolicyConfig, SignRequest
from access_layer.front import Attachment, PlanResult, TaggedRequest, tag_request

REPO_ROOT = (Path(__file__).resolve().parents[2] / "source")
ACCOUNT = "0x1111111111111111111111111111111111111111"
ALICE = "0x2222222222222222222222222222222222222222"


class _FakeRpc:
    def __init__(self, chain_id: int = 11155111) -> None:
        self.chain_id = chain_id
        self.calls: list[tuple[str, list[Any]]] = []

    def call(self, method: str, params: list[Any]) -> Any:
        self.calls.append((method, list(params)))
        if method == "eth_chainId":
            return hex(self.chain_id)
        if method == "eth_syncing":
            return False
        if method == "eth_getBalance":
            return hex(5 * 10**18)
        if method == "eth_gasPrice":
            return hex(10**9)
        if method == "eth_getTransactionCount":
            return "0x1"
        if method == "eth_estimateGas":
            return hex(21000)
        if method == "eth_getTransactionByHash":
            return {
                "hash": params[0] if params else "0x0",
                "from": ACCOUNT,
                "to": ALICE,
                "value": hex(10**18),
                "input": "0x",
            }
        if method == "eth_getTransactionReceipt":
            return {
                "status": "0x1",
                "blockNumber": "0x1",
                "transactionHash": params[0] if params else "0x0",
                "from": ACCOUNT,
                "to": ALICE,
                "logs": [],
            }
        if method == "eth_getBlockByNumber":
            return {"baseFeePerGas": hex(10**9)}
        return "0x0"


class _FakeBridge:
    def __init__(
        self,
        prompts: list[BridgePrompt],
        *,
        wallet_chain_id: int = 11155111,
    ) -> None:
        self._prompts = list(prompts)
        self._wallet_chain_id = wallet_chain_id
        self.statuses: list[tuple[str, str, dict[str, Any]]] = []
        self.submitted: list[tuple[str, str, SignRequest]] = []
        self.provider_options: dict[str, Any] | None = None

    def set_cloud_reader_available(self, available: bool) -> None:
        pass

    def set_provider_options(self, **kwargs: Any) -> None:
        self.provider_options = kwargs

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def page_url(self) -> str:
        return "http://127.0.0.1:5173"

    def wait_connected(self, timeout: float = 60) -> str:
        return ACCOUNT

    @property
    def chain_id(self) -> int:
        return self._wallet_chain_id

    def next_prompt(self, timeout: float | None = None) -> BridgePrompt:
        if not self._prompts:
            raise ModuleError("bridge", "stopped", "no more prompts")
        return self._prompts.pop(0)

    def begin_run(self, run_id: str, *, account: str, chain_id: int) -> None:
        pass

    def end_run(self, run_id: str) -> None:
        pass

    def forget_run(self, run_id: str) -> None:
        pass

    def cancel_reason(self, run_id: str) -> None:
        return None

    def send_status(self, run_id: str, phase: str, detail: dict[str, Any]) -> None:
        self.statuses.append((run_id, phase, detail))

    def ask_question(self, run_id: str, question: str, options: list[str]) -> str | None:
        return options[0] if options else None

    def submit(self, run_id: str, step_id: str, sign_request: SignRequest) -> dict[str, Any]:
        self.submitted.append((run_id, step_id, sign_request))
        return {"status": "success", "hash": "0x" + "ab" * 32, "receipt": {"status": "0x1"}}


class _FakeProc:
    def __init__(self, *, returncode: int | None = None, stderr_text: str = "") -> None:
        self._rc = returncode
        self.stderr = io.StringIO(stderr_text)
        self.terminated = False

    def poll(self) -> int | None:
        return self._rc

    def terminate(self) -> None:
        self.terminated = True
        if self._rc is None:
            self._rc = 0

    def wait(self, timeout: float | None = None) -> int:
        return 0 if self._rc is None else self._rc

    def kill(self) -> None:
        self._rc = -9


def _write_ab_and_policy(tmp_path: Path) -> tuple[Path, Path]:
    ab = tmp_path / "address_book.json"
    ab.write_text(json.dumps({"Alice": ALICE}), encoding="utf-8")
    pol = tmp_path / "policy.json"
    pol.write_text(
        json.dumps({"caps": {"ETH": {"per_request": "10", "per_recipient": "10"}}}),
        encoding="utf-8",
    )
    return ab, pol


def _policy_cfg() -> PolicyConfig:
    return PolicyConfig.model_validate({"caps": {"ETH": {"per_request": "10", "per_recipient": "10"}}})


def _simple_tagger(text: str, address_book: dict[str, str], attachments: list[Attachment]) -> TaggedRequest:
    return tag_request("Send 1 ETH to Alice", address_book, attachments)


def _simple_send_planner(tagged: TaggedRequest, ab: dict[str, str], llm: Any, choose: Any, **kw: Any) -> PlanResult:
    from access_layer.dag import Node

    dag_text = "n1: check_registry(<name_1>)\nn2: send(<output_1>, <amount_1>, <currency_1>)"
    nodes = [
        Node(id="n1", type="tool", call="check_registry(<name_1>)", parents=[]),
        Node(id="n2", type="tool", call="send(<output_1>, <amount_1>, <currency_1>)", parents=["n1"]),
    ]
    return PlanResult(nodes=nodes, entries=list(tagged.entries), dag_text=dag_text, used="local", complexity=1)


def test_fix32_settings_remote_local_and_api_key_redaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ab, pol = _write_ab_and_policy(tmp_path)

    # 1. Remote entry must use https://
    bad_http = tmp_path / "bad_http.json"
    bad_http.write_text(
        json.dumps(
            {
                "rpc_options": [
                    {
                        "id": "bad",
                        "label": "Bad Remote",
                        "kind": "remote",
                        "chain_id": 11155111,
                        "url": "http://sepolia.example.org",
                    }
                ],
                "address_book": str(ab),
                "policy": str(pol),
                "model_options": [
                    {"id": "gemma", "label": "Gemma", "kind": "local", "base_url": "http://127.0.0.1:8080/v1", "model": "local"}
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ModuleError) as exc_http:
        load_settings(bad_http)
    assert exc_http.value.code == "bad_settings"

    # 2. Local entry still requires loopback
    bad_local = tmp_path / "bad_local.json"
    bad_local.write_text(
        json.dumps(
            {
                "rpc_options": [
                    {"id": "loc", "label": "Local", "kind": "local", "chain_id": 31337, "url": "https://sepolia.drpc.org"}
                ],
                "address_book": str(ab),
                "policy": str(pol),
                "model_options": [
                    {"id": "gemma", "label": "Gemma", "kind": "local", "base_url": "http://127.0.0.1:8080/v1", "model": "local"}
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ModuleError) as exc_local:
        load_settings(bad_local)
    assert exc_local.value.code == "rpc_not_local"

    # 3. api_key_env read from env, appended by effective_url(), never in repr or egress
    secret = "rpc-secret-key-999"
    monkeypatch.setenv("TEST_SEPOLIA_RPC_KEY", secret)
    good_remote = tmp_path / "good_remote.json"
    good_remote.write_text(
        json.dumps(
            {
                "rpc_options": [
                    {
                        "id": "ankr",
                        "label": "Ankr (Sepolia)",
                        "kind": "remote",
                        "chain_id": 11155111,
                        "url": "https://rpc.ankr.com/eth_sepolia",
                        "api_key_env": "TEST_SEPOLIA_RPC_KEY",
                    }
                ],
                "address_book": str(ab),
                "policy": str(pol),
                "model_options": [
                    {"id": "gemma", "label": "Gemma", "kind": "local", "base_url": "http://127.0.0.1:8080/v1", "model": "local"}
                ],
            }
        ),
        encoding="utf-8",
    )
    settings = load_settings(good_remote)
    opt = settings.rpc_options[0]
    assert secret in settings.all_secrets
    assert secret not in repr(opt)
    assert secret not in repr(settings)
    assert opt.effective_url() == f"https://rpc.ankr.com/eth_sepolia/{secret}"

    rec = EgressRecorder(secrets=settings.all_secrets, rpc_label=opt.label)
    rec.record_rpc(url=opt.effective_url(), method="eth_chainId")
    serialized_egress = json.dumps(rec.to_dict())
    assert secret not in serialized_egress
    assert "rpc.ankr.com" in serialized_egress

    # 4. Example settings include Anvil default + Pocket, Ankr, dRPC Sepolia + helios
    ex = load_settings(REPO_ROOT / "examples" / "app_settings.json")
    assert ex.rpc_default == "anvil"
    ids = [o.id for o in ex.rpc_options if o.chain_id != 1]  # mainnet nodes may follow
    assert ids == ["anvil", "publicnode-sepolia", "pocket-sepolia", "ankr-sepolia", "drpc-sepolia"]
    assert ex.helios is not None
    assert 11155111 in ex.helios.consensus_rpc


def test_fix32_bridge_hello_and_rpc_verify_validation() -> None:
    server = BridgeServer(
        port=0,
        cloud_reader_available=False,
        rpc_options=[
            {"id": "anvil", "label": "Local Anvil", "kind": "local", "chain_id": 31337, "url": "http://127.0.0.1:8545"},
            {
                "id": "drpc",
                "label": "dRPC (Sepolia)",
                "kind": "remote",
                "chain_id": 11155111,
                "url": "https://sepolia.drpc.org",
                "api_key_env": "SECRET_ENV",
            },
        ],
        rpc_default="anvil",
        model_options=[{"id": "gemma", "label": "Gemma", "kind": "local"}],
        model_default="gemma",
    )
    bridge = BridgeSession(server, timeout=5.0)
    bridge.start()
    received: list[dict[str, Any]] = []
    try:
        async def _client() -> None:
            uri = f"ws://127.0.0.1:{server.port}/"
            async with ws_connect(uri, origin="http://127.0.0.1:5173") as ws:
                await ws.send(json.dumps({"v": 1, "type": "hello", "address": ACCOUNT, "chainId": 11155111}))
                received.append(json.loads(await ws.recv()))
                # Non-bool rpc_verify -> bad_prompt
                await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p1", "text": "hi", "rpc": "drpc", "rpc_verify": "yes"}))
                received.append(json.loads(await ws.recv()))
                # Bool rpc_verify=False -> accepted
                await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p2", "text": "hi", "rpc": "drpc", "rpc_verify": False}))

        t = threading.Thread(target=lambda: asyncio.run(_client()), daemon=True)
        t.start()
        p = bridge.next_prompt(timeout=5.0)
        assert p.rpc == "drpc"
        assert p.rpc_verify is False
        t.join(timeout=5.0)
    finally:
        bridge.stop()

    hello_msg = received[0]
    serialized = json.dumps(hello_msg)
    assert "127.0.0.1" not in serialized
    assert "sepolia.drpc.org" not in serialized
    assert "SECRET_ENV" not in serialized
    assert hello_msg["rpc_options"] == [
        {"id": "anvil", "label": "Local Anvil", "kind": "local", "chain_id": 31337},
        {"id": "drpc", "label": "dRPC (Sepolia)", "kind": "remote", "chain_id": 11155111},
    ]
    assert received[1]["phase"] == "error"
    assert received[1]["detail"]["code"] == "bad_prompt"


def test_fix32_wallet_anvil_refuses_sepolia_rpc_before_helios() -> None:
    anvil_opt = RpcOption(id="anvil", label="Local Anvil", url="http://127.0.0.1:8545", chain_id=31337, kind="local")
    sepolia_opt = RpcOption(
        id="drpc-sepolia",
        label="dRPC (Sepolia)",
        url="https://sepolia.drpc.org",
        chain_id=11155111,
        kind="remote",
    )
    helios_started = False

    def _fail_if_called(*args: Any, **kwargs: Any) -> Any:
        nonlocal helios_started
        helios_started = True
        raise AssertionError("Helios should not be started when chain_id mismatches wallet")

    mgr = HeliosManager(popen=_fail_if_called)
    prompt = BridgePrompt(id="p1", text="Check balance", account=ACCOUNT, chain_id=31337, rpc="drpc-sepolia")
    bridge = _FakeBridge([prompt], wallet_chain_id=31337)
    session = AppSession(
        bridge=bridge,
        tagger=_simple_tagger,
        planner=_simple_send_planner,
        llm=lambda msgs: "",
        rpc=_FakeRpc(31337),
        address_book={"Alice": ALICE},
        policy=_policy_cfg(),
        rpc_options=[anvil_opt, sepolia_opt],
        rpc_default="anvil",
        rpc_clients={"anvil": _FakeRpc(31337), "drpc-sepolia": _FakeRpc(11155111)},
        helios=HeliosSettings(consensus_rpc={11155111: "https://beacon.example.org"}),
        helios_manager=mgr,
    )
    session.start()
    session.run_once()
    assert not helios_started
    # A node for another chain is swapped for the wallet chain's node (Anvil) instead of failing.
    err_statuses = [d for _, ph, d in bridge.statuses if ph == "error"]
    assert not [e for e in err_statuses if e.get("code") == "rpc_chain_mismatch"], err_statuses


def test_fix32_helios_command_reuse_restart_and_failures() -> None:
    cmd = build_helios_command(
        binary="helios",
        network="sepolia",
        execution_rpc="https://sepolia.drpc.org",
        consensus_rpc="https://beacon.example.org",
        rpc_bind_ip="127.0.0.1",
        rpc_port=8547,
        checkpoint="0xabcd",
    )
    assert cmd == [
        "helios",
        "ethereum",
        "--network",
        "sepolia",
        "--execution-rpc",
        "https://sepolia.drpc.org",
        "--consensus-rpc",
        "https://beacon.example.org",
        "--rpc-bind-ip",
        "127.0.0.1",
        "--rpc-port",
        "8547",
        "--checkpoint",
        "0xabcd",
    ]

    # Reuse & restart
    procs: list[_FakeProc] = []
    cmds: list[list[str]] = []

    def _popen(c: list[str], **kw: Any) -> _FakeProc:
        cmds.append(list(c))
        p = _FakeProc()
        procs.append(p)
        return p

    cfg = HeliosSettings(
        binary="helios",
        consensus_rpc={11155111: "https://beacon.example.org"},
        port=8547,
        sync_timeout_seconds=5.0,
    )
    mgr = HeliosManager(popen=_popen, rpc_factory=lambda url: _FakeRpc(11155111))
    u1 = mgr.ensure_running("https://sepolia.drpc.org", 11155111, cfg)
    u2 = mgr.ensure_running("https://sepolia.drpc.org", 11155111, cfg)
    assert u1 == "http://127.0.0.1:8547"
    assert u2 == u1
    assert len(cmds) == 1

    # Switch execution RPC -> restarts
    mgr.ensure_running("https://rpc.ankr.com/eth_sepolia", 11155111, cfg)
    assert len(cmds) == 2
    assert procs[0].terminated is True
    mgr.stop()
    assert procs[1].terminated is True

    # Not installed
    def _not_found(c: list[str], **kw: Any) -> Any:
        raise FileNotFoundError("helios")

    mgr_missing = HeliosManager(popen=_not_found)
    with pytest.raises(ModuleError) as exc_missing:
        mgr_missing.ensure_running("https://sepolia.drpc.org", 11155111, cfg)
    assert exc_missing.value.code == "helios_not_installed"
    assert "Verify with Helios" in exc_missing.value.message

    # Not synced (timeout)
    t_now = [0.0]

    def _clock() -> float:
        return t_now[0]

    def _sleep(dt: float) -> None:
        t_now[0] += 3.0

    class _SyncingRpc(_FakeRpc):
        def call(self, method: str, params: list[Any]) -> Any:
            if method == "eth_syncing":
                return {"startingBlock": "0x1"}
            return super().call(method, params)

    mgr_timeout = HeliosManager(
        popen=lambda c, **kw: _FakeProc(),
        rpc_factory=lambda url: _SyncingRpc(11155111),
        clock=_clock,
        sleep=_sleep,
    )
    with pytest.raises(ModuleError) as exc_sync:
        mgr_timeout.ensure_running("https://sepolia.drpc.org", 11155111, cfg)
    assert exc_sync.value.code == "helios_not_synced"

    # Process exited -> helios_failed with redacted stderr
    secret = "super-secret-rpc-key"
    mgr_failed = HeliosManager(
        popen=lambda c, **kw: _FakeProc(returncode=1, stderr_text=f"fatal: bad url https://x/{secret}\nexit"),
    )
    with pytest.raises(ModuleError) as exc_fail:
        mgr_failed.ensure_running(f"https://x/{secret}", 11155111, cfg, secrets=(secret,))
    assert exc_fail.value.code == "helios_failed"
    assert secret not in exc_fail.value.message
    assert "[REDACTED]" in exc_fail.value.message


def test_fix32_direct_vs_helios_card_line_status_and_egress() -> None:
    secret = "rpc-key-abc"
    sepolia_opt = RpcOption(
        id="ankr-sepolia",
        label="Ankr (Sepolia)",
        url="https://rpc.ankr.com/eth_sepolia",
        chain_id=11155111,
        kind="remote",
        api_key_env="ANKR_KEY",
        api_key=secret,
    )
    helios_cfg = HeliosSettings(
        consensus_rpc={11155111: "https://ethereum-sepolia-beacon-api.publicnode.com"},
        port=8547,
    )
    procs: list[_FakeProc] = []
    helios_rpc = _FakeRpc(11155111)
    direct_rpc = _FakeRpc(11155111)

    mgr = HeliosManager(
        popen=lambda c, **kw: procs.append(_FakeProc()) or procs[-1],
        rpc_factory=lambda url: helios_rpc,
    )

    # 1. Direct mode (rpc_verify=False)
    p_direct = BridgePrompt(
        id="p-direct",
        text="Send 1 ETH to Alice",
        account=ACCOUNT,
        chain_id=11155111,
        rpc="ankr-sepolia",
        rpc_verify=False,
    )
    b_direct = _FakeBridge([p_direct], wallet_chain_id=11155111)
    s_direct = AppSession(
        bridge=b_direct,
        tagger=_simple_tagger,
        planner=_simple_send_planner,
        llm=lambda msgs: "",
        rpc=direct_rpc,
        address_book={"Alice": ALICE},
        policy=_policy_cfg(),
        rpc_options=[sepolia_opt],
        rpc_default="ankr-sepolia",
        rpc_clients={"ankr-sepolia": direct_rpc},
        helios=helios_cfg,
        helios_manager=mgr,
        helios_rpc_client=helios_rpc,
        secret_values=(secret,),
    )
    s_direct.start()
    s_direct.run_once()
    assert len(procs) == 0
    assert len(b_direct.submitted) == 1, f"statuses={b_direct.statuses}"
    card_lines_direct = b_direct.submitted[0][2].display["summary"]["lines"]
    assert "Chain data from Ankr (Sepolia), not verified" in card_lines_direct
    done_list_direct = [d for _, ph, d in b_direct.statuses if ph == "done"]
    assert done_list_direct, f"statuses={b_direct.statuses}"
    done_direct = done_list_direct[-1]
    assert done_direct["rpc_verified"] is False
    egress_direct_hosts = [r["host"] for r in done_direct["egress"]["records"]]
    assert "rpc.ankr.com" in egress_direct_hosts
    assert secret not in json.dumps(done_direct)

    # 2. Helios mode (rpc_verify=True / default)
    p_helios = BridgePrompt(
        id="p-helios",
        text="Send 1 ETH to Alice",
        account=ACCOUNT,
        chain_id=11155111,
        rpc="ankr-sepolia",
    )
    b_helios = _FakeBridge([p_helios], wallet_chain_id=11155111)
    s_helios = AppSession(
        bridge=b_helios,
        tagger=_simple_tagger,
        planner=_simple_send_planner,
        llm=lambda msgs: "",
        rpc=direct_rpc,
        address_book={"Alice": ALICE},
        policy=_policy_cfg(),
        rpc_options=[sepolia_opt],
        rpc_default="ankr-sepolia",
        rpc_clients={"ankr-sepolia": direct_rpc},
        helios=helios_cfg,
        helios_manager=mgr,
        helios_rpc_client=helios_rpc,
        secret_values=(secret,),
    )
    s_helios.start()
    s_helios.run_once()
    assert len(procs) == 1
    assert len(b_helios.submitted) == 1
    card_lines_helios = b_helios.submitted[0][2].display["summary"]["lines"]
    assert "Chain data verified by Helios (source: Ankr (Sepolia))" in card_lines_helios
    done_helios = [d for _, ph, d in b_helios.statuses if ph == "done"][-1]
    assert done_helios["rpc_verified"] is True
    egress_helios_hosts = [r["host"] for r in done_helios["egress"]["records"]]
    assert "rpc.ankr.com" in egress_helios_hosts
    assert "ethereum-sepolia-beacon-api.publicnode.com" in egress_helios_hosts
    assert secret not in json.dumps(done_helios)
    s_helios.stop()
    assert procs[0].terminated is True


def test_fix32_web_and_readme_contracts() -> None:
    readme = (REPO_ROOT.parent / "README.md").read_text(encoding="utf-8")
    assert "Verify with Helios" in readme
    assert "Sepolia" in readme

    composer = (REPO_ROOT / "web" / "src" / "components" / "ComposerPanel.tsx").read_text(encoding="utf-8")
    assert "Verify with Helios" in composer
    assert "disabled={!available}" in composer

    state_ts = (REPO_ROOT / "web" / "src" / "state.ts").read_text(encoding="utf-8")
    assert "helios_not_installed" in state_ts
    assert "helios_not_synced" in state_ts
    assert "helios_failed" in state_ts
    assert "consensus_rpc" in state_ts
