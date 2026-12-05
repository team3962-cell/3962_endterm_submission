"""Planner mode (Cloud: always the cloud model; Local: cloud only at the threshold) and receipt tracking."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from access_layer.app.session import AppSession, load_settings
from access_layer.bridge import BridgePrompt
from access_layer.core import FakeRpc, ModuleError
from access_layer.front import plan as real_plan
from access_layer.front.llm import make_llm
from access_layer.front.tagger import tag_request

from test_app import ACCOUNT, ALICE, _FakeAppBridge, _make_rpc, _record_success_submit, _send_policy

REPO = (Path(__file__).resolve().parents[2] / "source")
CLOUD_DAG = (
    'action: dag\nthought: "send"\nnodes:\n'
    '  - {id: n1, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}\n'
)


def _run(*, planner_mode: str, threshold: int, local: Any, cloud: Any, ask: bool = True) -> tuple[_FakeAppBridge, list[str]]:
    calls: list[str] = []

    def local_llm(m: Any) -> str:
        calls.append("local")
        return local(m)

    def cloud_llm(m: Any) -> str:
        calls.append("cloud")
        return cloud(m)

    txs: dict[str, dict[str, Any]] = {}
    bridge = _FakeAppBridge(
        [BridgePrompt(id="p", text=f"Send 1 ETH to {ALICE}", account=ACCOUNT, chain_id=31337)],
        on_question=lambda rid, txt, opts: "Approve",
        on_submit=_record_success_submit(txs),
    )
    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=real_plan,
        llm=local_llm,
        cloud_llm=cloud_llm if cloud is not None else None,
        rpc=_make_rpc(txs),
        address_book={},
        policy=_send_policy(),
        cloud_threshold=threshold,
        cloud_planner_ask=ask,
        planner_mode=planner_mode,
        run_id_factory=lambda: "run-mode",
    )
    session.run_once(timeout=5.0)
    return bridge, calls


def test_cloud_mode_goes_straight_to_the_cloud_without_asking() -> None:
    bridge, calls = _run(planner_mode="cloud", threshold=10000, local=lambda m: "unused", cloud=lambda m: CLOUD_DAG)
    assert calls == ["cloud"]
    assert bridge.questions == []  # the user chose Cloud: no "send to the cloud?" question
    assert bridge.statuses[-1][1] == "done"


def test_cloud_mode_without_a_cloud_model_explains() -> None:
    bridge, calls = _run(planner_mode="cloud", threshold=10, local=lambda m: CLOUD_DAG, cloud=None)
    assert calls == []
    assert bridge.statuses[-1][2]["code"] == "cloud_unconfigured"
    assert "planner is set to Cloud" in bridge.statuses[-1][2]["message"]


def test_local_mode_asks_and_switches_to_the_cloud_when_local_fails() -> None:
    bridge, calls = _run(planner_mode="local", threshold=10000, local=lambda m: "not yaml", cloud=lambda m: CLOUD_DAG)
    assert calls.count("local") == 2 and calls[-1] == "cloud"
    assert len(bridge.questions) == 1
    assert bridge.questions[0][1].startswith("Use the cloud model for this request?\n\n")
    assert bridge.questions[0][2] == ["Approve", "Deny"]
    assert bridge.statuses[-1][1] == "done"


def test_local_mode_uses_the_cloud_at_the_threshold() -> None:
    bridge, calls = _run(planner_mode="local", threshold=1, local=lambda m: "unused", cloud=lambda m: CLOUD_DAG)
    assert calls == ["cloud"]
    assert len(bridge.questions) == 1  # ask-before-cloud still applies in Local mode
    assert bridge.statuses[-1][1] == "done"


def _settings(tmp_path: Path, extra: dict[str, Any]) -> Path:
    (tmp_path / "ab.json").write_text(json.dumps({"Alice": ALICE}))
    (tmp_path / "policy.json").write_text(json.dumps({"caps": {"ETH": {"per_request": "1", "per_recipient": "1"}}}))
    sp = tmp_path / "app_settings.json"
    sp.write_text(json.dumps({
        "rpc": "http://127.0.0.1:8545", "address_book": "ab.json", "policy": "policy.json",
        "llm": {"base_url": "http://127.0.0.1:8080/v1", "model": "m"}, **extra,
    }))
    return sp


def test_settings_defaults_load_save_and_refuse_bad_values(tmp_path: Path) -> None:
    s = load_settings(_settings(tmp_path, {}))
    assert s.planner_mode == "local" and s.receipt_source == "wallet"
    s = load_settings(_settings(tmp_path, {"planner_mode": "cloud", "receipt_source": "public"}))
    assert s.planner_mode == "cloud" and s.receipt_source == "public"
    for bad in ({"planner_mode": "auto"}, {"receipt_source": "infura"}):
        with pytest.raises(ModuleError) as e:
            load_settings(_settings(tmp_path, bad))
        assert e.value.code == "bad_settings"

    sp = _settings(tmp_path, {})
    settings = load_settings(sp)

    class _B:
        def __init__(self) -> None:
            self.runtime: dict[str, Any] = {}

        def set_cloud_reader_available(self, a: bool) -> None: ...
        def set_ask_before_every_signing(self, v: bool) -> None: ...
        def set_provider_options(self, **k: Any) -> None: ...

        def set_runtime_setup(self, **k: Any) -> None:
            self.runtime = k

    bridge = _B()
    session = AppSession(
        bridge=bridge, tagger=tag_request, planner=real_plan,
        llm=make_llm("http://127.0.0.1:8080/v1", "m", None), rpc=FakeRpc(lambda m, p: "0x1"),
        address_book=settings.address_book, policy=settings.policy, settings_path=str(sp),
        env_path=str(tmp_path / ".env"),
    )
    session.apply_page_setup({"cloud_threshold": 10, "planner_mode": "cloud", "receipt_source": "public"})
    saved = json.loads(sp.read_text(encoding="utf-8"))
    assert saved["planner_mode"] == "cloud" and saved["receipt_source"] == "public"
    assert bridge.runtime["planner_mode"] == "cloud" and bridge.runtime["receipt_source"] == "public"
    for bad in ({"planner_mode": "auto"}, {"receipt_source": "x"}):
        with pytest.raises(ModuleError):
            session.apply_page_setup({"cloud_threshold": 10, **bad})


def test_page_watches_receipts_through_the_wallet_every_second() -> None:
    bridge = (REPO / "web" / "src" / "bridge.ts").read_text(encoding="utf-8")
    assert "export const RECEIPT_POLL_MS = 1_000;" in bridge
    assert "getConnectorClient(config, { chainId })" in bridge  # the wallet's own provider
    assert "pollingInterval: RECEIPT_POLL_MS" in bridge
    assert 'let receiptSource: ReceiptSource = "wallet";' in bridge
    assert "localStorage" not in bridge
    # The Planner switch lives in Settings -> AI Model Engine; Providers & Toolchain keeps Execution.
    switch = (REPO / "web" / "src" / "components" / "PlannerModeSwitch.tsx").read_text(encoding="utf-8")
    assert 'role="radiogroup"' in switch and '"Local"' in switch and '"Cloud"' in switch
    app = (REPO / "web" / "src" / "App.tsx").read_text(encoding="utf-8")
    assert app.count('sections={["planner"]}') == 1 and app.count('sections={["execution"]}') == 1
    ai_slot = app[app.index("llamaSlot={") : app.index("webSearchSlot={")]
    assert 'sections={["planner"]}' in ai_slot
    providers_slot = app[app.index("providersSlot={") :]
    assert 'sections={["execution"]}' in providers_slot
    setup_panel = (REPO / "web" / "src" / "components" / "SetupPanel.tsx").read_text(encoding="utf-8")
    assert "setup-planner-mode-select" not in setup_panel
    state = (REPO / "web" / "src" / "state.ts").read_text(encoding="utf-8")
    assert "switch the Planner to Cloud in Settings → AI Model Engine" in state


def test_each_setting_lives_in_one_settings_tab() -> None:
    app = (REPO / "web" / "src" / "App.tsx").read_text(encoding="utf-8")
    # Providers & Toolchain: execution (Live/Simulation) switch, Tor network panel, RPC node, exchange.
    assert 'renderSettingsPickers(["rpc", "exchange"])' in app
    assert "onPreviewChange={pickPreview}" in app
    # AI Model Engine: the local model picker sits in the local model card (6ec2c44); the cloud
    # model is chosen in Cloud model setup's provider/model list (81169f9); who reads documents.
    assert 'renderSettingsPickers(["reader"])' in app
    assert 'renderSettingsPickers(["localModel"])' in app
    assert 'renderSettingsPickers(["models"])' not in app
    # Web Search: the search provider.
    assert 'renderSettingsPickers(["search"])' in app
    assert app.count("renderSettingsPickers([") == 4
    composer = (REPO / "web" / "src" / "components" / "ComposerPanel.tsx").read_text(encoding="utf-8")
    # Settings pickers do not need a wallet; only a running request locks them.
    assert 'const composerDisabled = mode === "settings" ? runActive : disabledReason !== null;' in composer
    setup_panel = (REPO / "web" / "src" / "components" / "SetupPanel.tsx").read_text(encoding="utf-8")
    assert "setup-allow-remote-checkbox" not in setup_panel  # the misleading second reader option
