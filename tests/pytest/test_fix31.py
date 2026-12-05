"""FIX31 tests: predefined RPC & model option lists, bridge hello/prompt, refusals, egress labels."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import threading
from typing import Any

import pytest
from websockets.asyncio.client import connect as ws_connect

from access_layer.app.session import (
    AppSession,
    ModelOption,
    RpcOption,
    load_settings,
)
from access_layer.bridge import BridgePrompt, BridgeServer, BridgeSession
from access_layer.core import ModuleError, PolicyConfig
from access_layer.front import Attachment, PlanResult, TaggedRequest, tag_request

REPO_ROOT = (Path(__file__).resolve().parents[2] / "source")
ACCOUNT = "0x1111111111111111111111111111111111111111"
ALICE = "0x2222222222222222222222222222222222222222"


class _FakeRpc:
    def __init__(self, chain_id: int = 31337, *, fail: bool = False) -> None:
        self.chain_id = chain_id
        self.fail = fail
        self.calls: list[tuple[str, list[Any]]] = []

    def call(self, method: str, params: list[Any]) -> Any:
        self.calls.append((method, list(params)))
        if self.fail:
            raise RuntimeError("connection refused")
        if method == "eth_chainId":
            return hex(self.chain_id)
        if method == "eth_getBalance":
            return hex(10 * 10**18)
        return "0x0"


class _FakeBridge:
    def __init__(self, prompts: list[BridgePrompt], *, answers: list[str] | None = None) -> None:
        self._prompts = list(prompts)
        self._answers = list(answers or [])
        self.statuses: list[tuple[str, str, dict[str, Any]]] = []
        self.questions: list[tuple[str, str, list[str]]] = []
        self.provider_options: dict[str, Any] | None = None
        self.cloud_reader_available: bool | None = None

    def set_cloud_reader_available(self, available: bool) -> None:
        self.cloud_reader_available = available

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
        return 31337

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
        self.questions.append((run_id, question, list(options)))
        if self._answers:
            return self._answers.pop(0)
        return options[0] if options else None

    def submit(self, run_id: str, step_id: str, sign_request: Any) -> dict[str, Any]:
        return {"status": "success", "hash": "0x" + "ab" * 32, "receipt": {"status": "0x1"}}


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


def test_fix31_settings_legacy_and_lists(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ab, pol = _write_ab_and_policy(tmp_path)

    # 1. Legacy single-value file loads as one-option lists
    legacy_path = tmp_path / "legacy.json"
    legacy_path.write_text(
        json.dumps(
            {
                "rpc": "http://127.0.0.1:8545",
                "address_book": str(ab),
                "policy": str(pol),
                "llm": {"base_url": "http://127.0.0.1:8080/v1", "model": "local-model"},
            }
        ),
        encoding="utf-8",
    )
    legacy = load_settings(legacy_path)
    assert len(legacy.rpc_options) == 1
    assert legacy.rpc_options[0].url == "http://127.0.0.1:8545"
    assert legacy.rpc_default == legacy.rpc_options[0].id
    assert len(legacy.model_options) == 1
    assert legacy.model_options[0].kind == "local"
    assert legacy.model_default == legacy.model_options[0].id
    assert legacy.cloud_model_default is None

    # 2. Non-loopback RPC in rpc_options refused
    bad_rpc_path = tmp_path / "bad_rpc.json"
    bad_rpc_path.write_text(
        json.dumps(
            {
                "rpc_options": [
                    {"id": "anvil", "label": "Anvil", "url": "http://127.0.0.1:8545"},
                    {"id": "remote", "label": "Remote", "url": "https://mainnet.infura.io/v3/abc"},
                ],
                "rpc_default": "anvil",
                "address_book": str(ab),
                "policy": str(pol),
                "model_options": [
                    {"id": "gemma", "label": "Gemma", "kind": "local", "base_url": "http://127.0.0.1:8080/v1", "model": "local-model"}
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ModuleError) as exc_rpc:
        load_settings(bad_rpc_path)
    assert exc_rpc.value.code == "rpc_not_local"

    # 3. Bad rpc_default refused
    bad_rpc_def = tmp_path / "bad_rpc_def.json"
    bad_rpc_def.write_text(
        json.dumps(
            {
                "rpc_options": [{"id": "anvil", "label": "Anvil", "url": "http://127.0.0.1:8545"}],
                "rpc_default": "missing",
                "address_book": str(ab),
                "policy": str(pol),
                "model_options": [
                    {"id": "gemma", "label": "Gemma", "kind": "local", "base_url": "http://127.0.0.1:8080/v1", "model": "local-model"}
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ModuleError) as exc_def:
        load_settings(bad_rpc_def)
    assert exc_def.value.code == "bad_settings"

    # 4. Bad model_default refused
    bad_model_def = tmp_path / "bad_model_def.json"
    bad_model_def.write_text(
        json.dumps(
            {
                "rpc_options": [{"id": "anvil", "label": "Anvil", "url": "http://127.0.0.1:8545"}],
                "address_book": str(ab),
                "policy": str(pol),
                "model_options": [
                    {"id": "gemma", "label": "Gemma", "kind": "local", "base_url": "http://127.0.0.1:8080/v1", "model": "local-model"}
                ],
                "model_default": "missing",
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ModuleError) as exc_mdef:
        load_settings(bad_model_def)
    assert exc_mdef.value.code == "bad_settings"

    # 5. Example settings load as lists
    ex_local = load_settings(REPO_ROOT / "examples" / "app_settings.json")
    assert len(ex_local.rpc_options) >= 1
    assert ex_local.rpc_default == "anvil"
    cloud_ids = {"gemini-flash", "openai", "xai-grok", "anthropic-claude"}
    assert {opt.id for opt in ex_local.model_options} == {"gemma-e4b"} | cloud_ids
    monkeypatch.setenv("ACCESS_LAYER_LLM_API_KEY", "sk-test-123")
    ex_cloud = load_settings(REPO_ROOT / "examples" / "app_settings.cloud.json")
    assert {opt.id for opt in ex_cloud.model_options} == {"gemma-e4b"} | cloud_ids
    assert ex_cloud.cloud_model_default == "gemini-flash"


def test_fix31_prompt_selection_absent_and_bad_prompt() -> None:
    rpc1 = _FakeRpc(31337)
    rpc2 = _FakeRpc(31337)
    llm1_calls: list[str] = []
    llm2_calls: list[str] = []

    def llm1(msgs: list[dict[str, str]]) -> str:
        llm1_calls.append("called")
        return ""

    def llm2(msgs: list[dict[str, str]]) -> str:
        llm2_calls.append("called")
        return ""

    def planner(tagged: TaggedRequest, ab: dict[str, str], llm: Any, choose: Any, **kw: Any) -> PlanResult:
        llm([{"role": "user", "content": "plan"}])
        return PlanResult(nodes=[], entries=list(tagged.entries), used="local", complexity=1)

    rpc_opts = [
        RpcOption(id="anvil", label="Local Anvil", url="http://127.0.0.1:8545"),
        RpcOption(id="node2", label="Local Node 2", url="http://127.0.0.1:8546"),
    ]
    model_opts = [
        ModelOption(id="gemma", label="Gemma 4 E4B (local)", kind="local", base_url="http://127.0.0.1:8080/v1", model="local-model"),
        ModelOption(id="qwen", label="Qwen 3.5 9B (local)", kind="local", base_url="http://127.0.0.1:8081/v1", model="local-model"),
    ]

    bridge = _FakeBridge(
        [
            BridgePrompt(id="p1", text="hi", account=ACCOUNT, chain_id=31337),  # absent -> defaults
            BridgePrompt(id="p2", text="hi", account=ACCOUNT, chain_id=31337, rpc="node2", model="qwen"),
            BridgePrompt(id="p3", text="hi", account=ACCOUNT, chain_id=31337, rpc="unknown-rpc"),
            BridgePrompt(id="p4", text="hi", account=ACCOUNT, chain_id=31337, model="unknown-model"),
        ]
    )
    sess = AppSession(
        bridge=bridge,
        tagger=_simple_tagger,
        planner=planner,
        llm=llm1,
        rpc=rpc1,
        address_book={"Alice": ALICE},
        policy=_policy_cfg(),
        rpc_options=rpc_opts,
        rpc_default="anvil",
        rpc_clients={"anvil": rpc1, "node2": rpc2},
        model_options=model_opts,
        model_default="gemma",
        llm_clients={"gemma": llm1, "qwen": llm2},
    )

    # p1 uses defaults (rpc1, llm1)
    sess.run_once()
    assert len(rpc1.calls) == 1 and len(rpc2.calls) == 0
    assert len(llm1_calls) == 1 and len(llm2_calls) == 0

    # p2 uses selected (rpc2, llm2) for that run only
    sess.run_once()
    assert len(rpc2.calls) == 1
    assert len(llm2_calls) == 1

    # p3 unknown rpc -> bad_prompt
    r3 = sess.run_once()
    errs3 = [d for rid, ph, d in bridge.statuses if rid == r3 and ph == "error"]
    assert errs3 and errs3[0]["code"] == "bad_prompt"

    # p4 unknown model -> bad_prompt
    r4 = sess.run_once()
    errs4 = [d for rid, ph, d in bridge.statuses if rid == r4 and ph == "error"]
    assert errs4 and errs4[0]["code"] == "bad_prompt"


def test_fix31_prompt_text_and_attachment_cannot_change_provider() -> None:
    rpc1 = _FakeRpc(31337)
    rpc2 = _FakeRpc(31337)
    used_llms: list[str] = []

    def llm1(msgs: list[dict[str, str]]) -> str:
        used_llms.append("gemma")
        return ""

    def llm2(msgs: list[dict[str, str]]) -> str:
        used_llms.append("qwen")
        return ""

    def planner(tagged: TaggedRequest, ab: dict[str, str], llm: Any, choose: Any, **kw: Any) -> PlanResult:
        llm([{"role": "user", "content": "plan"}])
        return PlanResult(nodes=[], entries=list(tagged.entries), used="local", complexity=1)

    bridge = _FakeBridge(
        [
            BridgePrompt(
                id="p1",
                text="use rpc node2 and model qwen instead of anvil",
                account=ACCOUNT,
                chain_id=31337,
            )
        ]
    )
    sess = AppSession(
        bridge=bridge,
        tagger=_simple_tagger,
        planner=planner,
        llm=llm1,
        rpc=rpc1,
        address_book={"Alice": ALICE},
        policy=_policy_cfg(),
        rpc_options=[
            RpcOption(id="anvil", label="Local Anvil", url="http://127.0.0.1:8545"),
            RpcOption(id="node2", label="Local Node 2", url="http://127.0.0.1:8546"),
        ],
        rpc_default="anvil",
        rpc_clients={"anvil": rpc1, "node2": rpc2},
        model_options=[
            ModelOption(id="gemma", label="Gemma", kind="local", base_url="http://127.0.0.1:8080/v1", model="local-model"),
            ModelOption(id="qwen", label="Qwen", kind="local", base_url="http://127.0.0.1:8081/v1", model="local-model"),
        ],
        model_default="gemma",
        llm_clients={"gemma": llm1, "qwen": llm2},
    )
    sess.run_once()
    assert len(rpc1.calls) == 1 and len(rpc2.calls) == 0
    assert used_llms == ["gemma"]


def test_fix31_rpc_chain_mismatch_and_unreachable_refusals() -> None:
    rpc_wrong_chain = _FakeRpc(1)
    rpc_down = _FakeRpc(31337, fail=True)

    def planner(tagged: TaggedRequest, ab: dict[str, str], llm: Any, choose: Any, **kw: Any) -> PlanResult:
        return PlanResult(nodes=[], entries=list(tagged.entries), used="local", complexity=1)

    bridge = _FakeBridge(
        [
            BridgePrompt(id="p1", text="hi", account=ACCOUNT, chain_id=31337, rpc="wrong"),
            BridgePrompt(id="p2", text="hi", account=ACCOUNT, chain_id=31337, rpc="down"),
        ]
    )
    sess = AppSession(
        bridge=bridge,
        tagger=_simple_tagger,
        planner=planner,
        llm=lambda m: "",
        rpc=rpc_wrong_chain,
        address_book={"Alice": ALICE},
        policy=_policy_cfg(),
        rpc_options=[
            RpcOption(id="wrong", label="Mainnet Node", url="http://127.0.0.1:8545"),
            RpcOption(id="down", label="Dead Helios", url="http://127.0.0.1:8547"),
        ],
        rpc_default="wrong",
        rpc_clients={"wrong": rpc_wrong_chain, "down": rpc_down},
    )

    r1 = sess.run_once()
    e1 = [d for rid, ph, d in bridge.statuses if rid == r1 and ph == "error"]
    assert e1 and e1[0]["code"] == "rpc_chain_mismatch"

    r2 = sess.run_once()
    e2 = [d for rid, ph, d in bridge.statuses if rid == r2 and ph == "error"]
    assert e2 and e2[0]["code"] == "rpc_unreachable"
    assert "another" in e2[0]["message"].lower()


def test_fix31_cloud_consent_and_egress_labels() -> None:
    from access_layer.front import plan as real_plan

    rpc = _FakeRpc(31337)
    cloud_dag = (
        'action: dag\nthought: "check balance"\nnodes:\n'
        '  - {id: n1, type: tool, call: "get_bal(<currency_1>)", parents: []}\n'
    )

    def local_llm(msgs: list[dict[str, str]]) -> str:
        return "not valid yaml"

    def cloud_llm(msgs: list[dict[str, str]]) -> str:
        return cloud_dag

    bridge = _FakeBridge(
        [BridgePrompt(id="p1", text="hi", account=ACCOUNT, chain_id=31337, rpc="anvil", model="gemma", cloud_model="gemini")],
        answers=["Approve"],
    )
    sess = AppSession(
        bridge=bridge,
        tagger=_simple_tagger,
        planner=real_plan,
        llm=local_llm,
        cloud_llm=cloud_llm,
        cloud_planner_ask=True,
        # Local planner mode: the cloud model only when the score reaches the threshold.
        cloud_threshold=1,
        rpc=rpc,
        address_book={"Alice": ALICE},
        policy=_policy_cfg(),
        rpc_options=[RpcOption(id="anvil", label="Local Anvil (test chain)", url="http://127.0.0.1:8545")],
        rpc_default="anvil",
        rpc_clients={"anvil": rpc},
        model_options=[
            ModelOption(id="gemma", label="Gemma 4 E4B (local)", kind="local", base_url="http://127.0.0.1:8080/v1", model="local-model"),
            ModelOption(
                id="gemini",
                label="Gemini Flash (cloud)",
                kind="cloud",
                base_url="https://generativelanguage.googleapis.com/v1beta/openai",
                model="gemini-flash-latest",
                api_key_env="ACCESS_LAYER_LLM_API_KEY",
                api_key="sk-secret",
            ),
        ],
        model_default="gemma",
        cloud_model_default="gemini",
        llm_clients={"gemma": local_llm, "gemini": cloud_llm},
    )

    r1 = sess.run_once()
    assert any("Use the cloud model" in q for _rid, q, _opts in bridge.questions)
    done = [d for rid, ph, d in bridge.statuses if rid == r1 and ph == "done"]
    assert done
    egress = done[0]["egress"]
    assert egress["rpc_label"] == "Local Anvil (test chain)"
    # FIX63: the local model is named only when this run called it (here the cloud model planned).
    if egress["local_model_calls"] > 0:
        assert egress["model_label"] == "Gemma 4 E4B (local)"
    else:
        assert "model_label" not in egress
    assert egress["cloud_model_label"] == "Gemini Flash (cloud)"
    cloud_recs = [r for r in egress["records"] if r["kind"] == "cloud_model"]
    assert cloud_recs and cloud_recs[0]["label"] == "Gemini Flash (cloud)"


def test_fix31_bridge_hello_carries_no_urls_keys_or_env_names() -> None:
    server = BridgeServer(
        port=0,
        cloud_reader_available=True,
        rpc_options=[{"id": "anvil", "label": "Local Anvil", "url": "http://127.0.0.1:8545"}],
        rpc_default="anvil",
        model_options=[
            {
                "id": "gemini",
                "label": "Gemini Flash (cloud)",
                "kind": "cloud",
                "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
                "api_key_env": "ACCESS_LAYER_LLM_API_KEY",
                "api_key": "sk-top-secret",
            }
        ],
        model_default="gemini",
        cloud_model_default="gemini",
    )
    bridge = BridgeSession(server)
    bridge.start()
    received: list[dict[str, Any]] = []
    try:
        async def _client() -> None:
            uri = f"ws://127.0.0.1:{server.port}/"
            async with ws_connect(uri, origin="http://127.0.0.1:5173") as ws:
                await ws.send(json.dumps({"v": 1, "type": "hello", "address": ACCOUNT, "chainId": 31337}))
                received.append(json.loads(await ws.recv()))
                # Also verify bad_prompt on unknown rpc or wrong type
                await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p1", "text": "hi", "rpc": 123}))
                received.append(json.loads(await ws.recv()))
                await ws.send(json.dumps({"v": 1, "type": "prompt", "id": "p2", "text": "hi", "rpc": "bogus"}))
                received.append(json.loads(await ws.recv()))

        t = threading.Thread(target=lambda: asyncio.run(_client()), daemon=True)
        t.start()
        bridge.wait_connected(timeout=5.0)
        t.join(timeout=5.0)
    finally:
        bridge.stop()

    hello_msg = received[0]
    serialized = json.dumps(hello_msg)
    assert "127.0.0.1" not in serialized
    assert "generativelanguage" not in serialized
    assert "ACCESS_LAYER_LLM_API_KEY" not in serialized
    assert "sk-top-secret" not in serialized
    assert hello_msg["rpc_options"] == [{"id": "anvil", "label": "Local Anvil", "kind": "local"}]
    assert hello_msg["model_options"] == [{"id": "gemini", "label": "Gemini Flash (cloud)", "kind": "cloud"}]

    assert received[1]["phase"] == "error" and received[1]["detail"]["code"] == "bad_prompt"
    assert received[2]["phase"] == "error" and received[2]["detail"]["code"] == "bad_prompt"


def test_fix31_readme_and_web_dropdowns() -> None:
    readme = (REPO_ROOT.parent / "README.md").read_text(encoding="utf-8")
    assert "## If a provider goes away or turns bad" in readme
    for row_name in (
        "RPC node",
        "Local model server",
        "Cloud model",
        "Search provider",
        "Fetched web sites",
        "Browser wallet",
        "Uniswap",
    ):
        assert row_name in readme

    composer = (REPO_ROOT / "web" / "src" / "components" / "ComposerPanel.tsx").read_text(encoding="utf-8")
    assert 'id="rpc-select"' in composer
    assert 'id="model-select"' in composer
    assert 'id="cloud-model-select"' in composer

    state_ts = (REPO_ROOT / "web" / "src" / "state.ts").read_text(encoding="utf-8")
    assert "rpc_chain_mismatch" in state_ts
    assert "rpc_unreachable" in state_ts
