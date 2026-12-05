"""Local-model timeout offers the cloud planner; Helios is checked before a run, not after."""
from __future__ import annotations

import os
import socket
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from access_layer.app import helios as helios_mod
from access_layer.app.session import AppSession
from access_layer.core import ModuleError
from access_layer.front import llm as llm_mod

REPO = (Path(__file__).resolve().parents[2] / "source")


def _timeout_from(base_url: str, monkeypatch: pytest.MonkeyPatch) -> ModuleError:
    class _Opener:
        def open(self, *a, **k):
            raise socket.timeout()

    monkeypatch.setattr(llm_mod, "_NO_REDIRECT_OPENER", _Opener())
    client = llm_mod.make_llm(base_url, "m", None if base_url.startswith("http://") else "test-key", timeout=1)
    with pytest.raises(ModuleError) as e:
        client([{"role": "user", "content": "hi"}])
    return e.value


def test_llm_timeout_says_whether_the_model_is_local(monkeypatch: pytest.MonkeyPatch) -> None:
    local = _timeout_from("http://127.0.0.1:8080/v1", monkeypatch)
    assert (local.module, local.code) == ("front.llm", "timeout") and local.details == {"local": True}
    remote = _timeout_from("https://api.example.test/v1", monkeypatch)
    assert remote.code == "timeout" and remote.details == {"local": False}


def _fake_session(planner_mode: str, cloud: bool) -> SimpleNamespace:
    return SimpleNamespace(planner_mode=planner_mode, _cloud_model_default="cloud" if cloud else None)


def test_suggest_cloud_only_for_local_timeout_with_a_cloud_model() -> None:
    f = AppSession._suggest_cloud_after
    local_to = ModuleError("front.llm", "timeout", "LLM request timed out", {"local": True})
    remote_to = ModuleError("front.llm", "timeout", "LLM request timed out", {"local": False})
    other = ModuleError("front.llm", "http_error", "x", {"local": True})
    assert f(_fake_session("local", True), local_to) is True
    assert f(_fake_session("local", False), local_to) is False  # no cloud model to switch to
    assert f(_fake_session("cloud", True), local_to) is False  # already on cloud
    assert f(_fake_session("local", True), remote_to) is False
    assert f(_fake_session("local", True), other) is False


def test_helios_check_missing_binary() -> None:
    ok, detail = helios_mod.check_helios_binary("no-such-helios-binary-xyz")
    assert ok is False and "not installed" in detail


def _fake_helios(tmp_path: Path, posix_script: str, windows_cmd: str) -> Path:
    """A stand-in Helios binary: a shell script on POSIX, a .cmd file on Windows (no /bin/sh there,
    so a shebang script makes CreateProcess raise OSError before Helios's own stderr is read)."""
    if os.name == "nt":
        fake = tmp_path / "helios.cmd"
        fake.write_text("@echo off\r\n" + windows_cmd, newline="")
        return fake
    fake = tmp_path / "helios"
    fake.write_text("#!/bin/sh\n" + posix_script)
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    return fake


def test_helios_check_binary_that_cannot_run(tmp_path: Path) -> None:
    fake = _fake_helios(
        tmp_path,
        "echo \"helios: /lib/libc.so.6: version \\`GLIBC_2.38' not found\" >&2\nexit 1\n",
        "echo helios: /lib/libc.so.6: version `GLIBC_2.38' not found 1>&2\r\nexit /b 1\r\n",
    )
    ok, detail = helios_mod.check_helios_binary(str(fake))
    assert ok is False
    assert "GLIBC_2.38" in detail and "cannot run" in detail
    assert str(tmp_path) not in detail  # no local paths in the message


def test_helios_check_working_binary(tmp_path: Path) -> None:
    fake = _fake_helios(tmp_path, "echo usage\nexit 0\n", "echo usage\r\nexit /b 0\r\n")
    assert helios_mod.check_helios_binary(str(fake)) == (True, "installed")


def test_page_wiring_for_cloud_suggestion_helios_error_and_button_shadows() -> None:
    web = REPO / "web" / "src"
    bridge = (web / "bridge.ts").read_text(encoding="utf-8")
    app = (web / "App.tsx").read_text(encoding="utf-8")
    composer = (web / "components" / "ComposerPanel.tsx").read_text(encoding="utf-8")
    css = (web / "styles.css").read_text(encoding="utf-8")
    assert "detail.suggest_cloud === true" in bridge
    assert "Switch to cloud model" in app and 'setPlannerMode("cloud")' in app and "Dismiss" in app
    assert "setup.helios" in bridge and "heliosProblem" in app
    assert "heliosProblem" in composer and "heliosBlockedReason" in composer
    assert ":where(button, .btn" in css and "0 2px 0 #00803f" in css
