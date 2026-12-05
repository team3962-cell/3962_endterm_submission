"""FIX84: fresh-machine reproducibility (red-team H-6) tests."""
from __future__ import annotations

import errno
import json
import re
import urllib.error
from pathlib import Path

import pytest

from access_layer.app.display_names import friendly_error_message
from access_layer.core import ModuleError
from access_layer.front import llm as llm_mod

REPO_ROOT = (Path(__file__).resolve().parents[2] / "source")


def _parse_pinned_requirements(path: Path) -> dict[str, str]:
    """Return {normalized_pkg_name: version} for every non-blank, non-comment line."""
    result: dict[str, str] = {}
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        assert "==" in line, f"{path.name}:{lineno} is not pinned with ==: {raw!r}"
        name, version = line.split("==", 1)
        name = re.sub(r"[-_.]+", "-", name.strip()).lower()
        version = version.strip()
        assert name and version, f"{path.name}:{lineno} has empty name or version: {raw!r}"
        result[name] = version
    return result


def test_requirements_txt_all_pinned() -> None:
    req_path = REPO_ROOT / "requirements.txt"
    pinned = _parse_pinned_requirements(req_path)
    assert len(pinned) >= 14
    for expected in ("pydantic", "pymupdf", "pytest", "pysocks", "keyring", "rapidocr", "onnxruntime"):
        assert expected in pinned


def test_requirements_lock_matches_requirements_txt() -> None:
    req_pkgs = _parse_pinned_requirements(REPO_ROOT / "requirements.txt")
    lock_path = REPO_ROOT / "requirements.lock.txt"
    assert lock_path.is_file(), "requirements.lock.txt must exist"
    lock_pkgs = _parse_pinned_requirements(lock_path)
    for name, version in req_pkgs.items():
        assert name in lock_pkgs, f"{name} missing from requirements.lock.txt"
        assert lock_pkgs[name] == version, (
            f"version mismatch for {name}: requirements.txt has {version}, "
            f"requirements.lock.txt has {lock_pkgs[name]}"
        )


def test_web_package_json_has_engines_node() -> None:
    pkg = json.loads((REPO_ROOT / "web" / "package.json").read_text(encoding="utf-8"))
    engines = pkg.get("engines")
    assert isinstance(engines, dict), "web/package.json must declare engines"
    node_spec = engines.get("node")
    assert isinstance(node_spec, str) and node_spec.startswith(">="), (
        f"web/package.json engines.node must be a >= constraint, got {node_spec!r}"
    )


class _RaisingOpener:
    def __init__(self, exc: BaseException) -> None:
        self._exc = exc

    def open(self, req, timeout=None):  # noqa: ANN001, ARG002
        raise self._exc


@pytest.mark.parametrize(
    "exc",
    [
        ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused"),
        urllib.error.URLError(ConnectionRefusedError(10061, "[WinError 10061] No connection could be made")),
        urllib.error.URLError(OSError(errno.ECONNREFUSED, "ECONNREFUSED")),
    ],
)
def test_loopback_connection_refused_gives_local_server_hint(
    monkeypatch: pytest.MonkeyPatch,
    exc: BaseException,
) -> None:
    url = "http://127.0.0.1:8080/v1"
    monkeypatch.setattr(llm_mod, "_NO_REDIRECT_OPENER", _RaisingOpener(exc))
    call = llm_mod.make_llm(url, "local-model", None)

    with pytest.raises(ModuleError) as exc_info:
        call([{"role": "user", "content": "hi"}])

    err = exc_info.value
    assert err.module == "front.llm"
    assert err.code == "request_failed"
    expected = (
        f"The local model server isn't running at {url}. "
        "Start llama-server (see README, step 1), or switch the planner to a cloud model in Settings."
    )
    assert err.message == expected
    assert friendly_error_message(err.code, err.message, module=err.module) == expected


def test_remote_connection_refused_keeps_generic_error(monkeypatch: pytest.MonkeyPatch) -> None:
    exc = urllib.error.URLError(ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused"))
    monkeypatch.setattr(llm_mod, "_NO_REDIRECT_OPENER", _RaisingOpener(exc))
    call = llm_mod.make_llm("https://api.example.test/v1", "remote-model", "sk-test-123456")

    with pytest.raises(ModuleError) as exc_info:
        call([{"role": "user", "content": "hi"}])

    err = exc_info.value
    assert err.module == "front.llm"
    assert err.code == "request_failed"
    assert "Start llama-server" not in err.message
    assert err.message.startswith("LLM request failed:")


def test_fix83_api_key_message_preserved() -> None:
    msg = friendly_error_message(
        "http_error",
        "The AI provider rejected the API key (HTTP 401). Check or replace your key in Settings -> AI Model Engine.",
        module="front.llm",
    )
    assert "rejected the API key" in msg


def _refused(url: str) -> ModuleError:
    return ModuleError(
        "front.llm",
        "request_failed",
        llm_mod._local_server_hint(url),
        {"local": True, "url": url, "connection_refused": True},
    )


@pytest.mark.parametrize("cloud_ready", [True, False])
def test_reader_on_local_model_names_the_reader_not_the_planner(cloud_ready: bool) -> None:
    from access_layer.app.session import _ReaderLocalLlm

    url = "http://127.0.0.1:8080/v1"

    def down(messages: list[dict[str, str]]) -> str:
        raise _refused(url)

    reader = _ReaderLocalLlm(down, cloud_ready=cloud_ready)
    with pytest.raises(ModuleError) as exc:
        reader([{"role": "user", "content": "read this"}])
    err = exc.value
    assert err.code == "request_failed"
    assert err.message.startswith("The document reader is set to the local model")
    assert url in err.message
    assert "planner" not in err.message
    assert "Read documents and web pages with" in err.message
    assert ("add a cloud model in Settings" in err.message) is (not cloud_ready)
    assert err.details["reader"] == "local"
    # The page shows this text as it is (same passthrough as the generic local-server hint).
    assert friendly_error_message(err.code, err.message, module=err.module).rstrip(".") == err.message.rstrip(".")


def test_reader_wrapper_leaves_other_errors_and_answers_alone() -> None:
    from access_layer.app.session import _ReaderLocalLlm

    def answer(messages: list[dict[str, str]]) -> str:
        return "ok"

    assert _ReaderLocalLlm(answer, cloud_ready=True)([]) == "ok"
    assert _ReaderLocalLlm(answer, cloud_ready=True) == answer

    def timeout(messages: list[dict[str, str]]) -> str:
        raise ModuleError("front.llm", "timeout", "LLM request timed out", {"local": True})

    with pytest.raises(ModuleError) as exc:
        _ReaderLocalLlm(timeout, cloud_ready=True)([])
    assert exc.value.message == "LLM request timed out"
