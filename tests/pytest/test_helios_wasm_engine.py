"""Helios through the official WebAssembly build (@a16z/helios) run by Node: works on Windows too."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from access_layer.app import helios as h
from access_layer.app.session import _parse_helios_settings
from access_layer.core import ModuleError

REPO = (Path(__file__).resolve().parents[2] / "source")


def test_settings_default_to_wasm_with_a_longer_first_sync() -> None:
    cfg = _parse_helios_settings({})
    assert cfg.engine == "wasm" and cfg.node == "node" and cfg.sync_timeout_seconds == 300
    native = _parse_helios_settings({"engine": "native"})
    assert native.engine == "native" and native.sync_timeout_seconds == 120
    with pytest.raises(ModuleError) as e:
        _parse_helios_settings({"engine": "docker"})
    assert e.value.code == "bad_settings"
    for name in ("app_settings.json", "app_settings.cloud.json"):
        raw = json.loads((REPO / "examples" / name).read_text(encoding="utf-8"))["helios"]
        assert raw["engine"] == "wasm" and raw["sync_timeout_seconds"] >= 300


def test_launch_command_uses_node_and_the_script_with_the_native_arguments(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(h.shutil, "which", lambda name: f"/usr/bin/{name}")
    cfg = h.HeliosSettings(engine="wasm", consensus_rpc={11155111: "https://beacon.example"}, port=18999)
    seen: list[list[str]] = []

    class _Proc:
        stderr = None

        def poll(self):
            return 1  # exits at once; we only check the command

    def popen(cmd, **kw):
        seen.append(cmd)
        return _Proc()

    m = h.HeliosManager(popen=popen)
    with pytest.raises(ModuleError):
        m.ensure_running("https://rpc.example", 11155111, cfg)
    cmd = seen[0]
    assert cmd[:2] == ["/usr/bin/node", str(h.WASM_SCRIPT)]
    assert cmd[2:5] == ["ethereum", "--network", "sepolia"]
    assert cmd[cmd.index("--rpc-bind-ip") + 1] == "127.0.0.1" and cmd[cmd.index("--rpc-port") + 1] == "18999"
    assert h.helios_launch_prefix(h.HeliosSettings(engine="native", binary="helios")) == ["helios"]


def test_missing_node_is_a_clear_helios_not_installed_error(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = h.HeliosSettings(engine="wasm", consensus_rpc={11155111: "https://beacon.example"})

    def popen(cmd, **kw):
        raise FileNotFoundError(cmd[0])

    with pytest.raises(ModuleError) as e:
        h.HeliosManager(popen=popen).ensure_running("https://rpc.example", 11155111, cfg)
    assert e.value.code == "helios_not_installed" and "Node.js" in e.value.message


def test_check_reports_missing_node_and_missing_package(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cfg = h.HeliosSettings(engine="wasm")
    monkeypatch.setattr(h.shutil, "which", lambda name: None)
    ok, detail = h.check_helios(cfg)
    assert ok is False and "Node.js is not installed" in detail
    monkeypatch.setattr(h.shutil, "which", lambda name: "/usr/bin/node")
    monkeypatch.setattr(h, "WASM_PACKAGE_DIR", tmp_path / "missing")
    ok, detail = h.check_helios(cfg)
    assert ok is False and "npm --prefix source/web install" in detail


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js not installed")
def test_script_turns_decimal_quantities_into_hex() -> None:
    """The WebAssembly provider returned eth_getBalance as a decimal string; the script must send 0x-hex."""
    script = (REPO / "web" / "scripts" / "helios-rpc.mjs").read_text(encoding="utf-8")
    start = script.index("const QUANTITY_METHODS")
    end = script.index("function reply(")
    probe = script[start:end] + """
const out = [
  normaliseResult("eth_getBalance", "192183927523169311866013"),
  normaliseResult("eth_getBalance", 255n),
  normaliseResult("eth_blockNumber", "0xbad8d6"),
  normaliseResult("eth_call", "0x06"),
  normaliseResult("eth_getTransactionCount", 7),
  JSON.stringify({ a: 16n }, jsonReplacer),
];
console.log(JSON.stringify(out));
"""
    res = subprocess.run(["node", "--input-type=module", "-e", probe], capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout) == [
        "0x28b24fcdb0387f274ee3"[:0] + hex(192183927523169311866013),
        "0xff",
        "0xbad8d6",
        "0x06",
        "0x7",
        '{"a":"0x10"}',
    ]


def test_script_only_listens_on_loopback() -> None:
    script = (REPO / "web" / "scripts" / "helios-rpc.mjs").read_text(encoding="utf-8")
    assert '["127.0.0.1", "::1", "localhost"].includes(opts.bindIp)' in script
    assert "MAX_BODY_BYTES" in script
    pkg = json.loads((REPO / "web" / "package.json").read_text(encoding="utf-8"))
    assert pkg["dependencies"]["@a16z/helios"] == "0.12.1"  # pinned exact version
