"""source/launch.py: platform choice, pinned downloads, safe unpacking and the commands it starts.

Nothing here downloads or starts a real service.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import io
import os
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

LAUNCH = Path(__file__).resolve().parents[2] / "source" / "launch.py"
_spec = importlib.util.spec_from_file_location("kibo_launch", LAUNCH)
launch = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = launch  # dataclasses look the module up
_spec.loader.exec_module(launch)


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(launch, "data_dir", lambda: tmp_path / "data")
    return tmp_path / "data"


# ---------- platform and pinned assets ----------

@pytest.mark.parametrize(
    "system,machine,expected",
    [("Windows", "AMD64", ("windows", "x86_64")), ("Linux", "x86_64", ("linux", "x86_64")),
     ("Linux", "aarch64", ("linux", "arm64")), ("Darwin", "arm64", ("macos", "arm64")),
     ("Darwin", "x86_64", ("macos", "x86_64"))],
)
def test_detect_platform(system, machine, expected):
    assert launch.detect_platform(system, machine) == expected


def test_unknown_platform_is_refused():
    with pytest.raises(launch.LaunchError):
        launch.detect_platform("FreeBSD", "amd64")


def test_every_supported_platform_has_tor_and_a_default_llama_build():
    for os_name, arch in [("windows", "x86_64"), ("linux", "x86_64"), ("linux", "arm64"), ("macos", "arm64"), ("macos", "x86_64")]:
        url, sha = launch.tor_asset(os_name, arch)
        assert url.startswith("https://archive.torproject.org/") and len(sha) == 64
        url, name, sha = launch.llama_asset(os_name, arch, launch.default_llama_build(os_name, arch))
        assert url.startswith("https://github.com/ggml-org/llama.cpp/releases/download/b9873/") and len(sha) == 64


def test_apple_silicon_defaults_to_metal_others_to_cpu():
    assert launch.default_llama_build("macos", "arm64") == "metal"
    assert launch.default_llama_build("windows", "x86_64") == "cpu"
    assert launch.default_llama_build("linux", "x86_64") == "cpu"


def test_missing_llama_build_names_the_choices():
    with pytest.raises(launch.LaunchError, match="cpu, vulkan"):
        launch.llama_asset("windows", "x86_64", "metal")


def test_pinned_hashes_are_hex_sha256():
    shas = list(launch.TOR_SHA256.values()) + [s for _, s in launch.LLAMA_ASSETS.values()] + [launch.MODEL_SHA256, launch.DRAFT_SHA256]
    assert all(len(s) == 64 and int(s, 16) >= 0 for s in shas)
    assert "/resolve/bfc15c382204943c3a8fff0c750b94ae2364d7a3/" in launch.MODEL_URL  # pinned revision, not main
    assert "/resolve/bfc15c382204943c3a8fff0c750b94ae2364d7a3/" in launch.DRAFT_URL  # same revision as the model
    assert launch.DRAFT_URL.endswith("/" + launch.DRAFT_FILE)


def test_setup_model_fetches_the_drafter_by_default(data, monkeypatch):
    got = []
    monkeypatch.setattr(launch, "download", lambda url, dest, sha, label: got.append((url, sha)) or dest)
    monkeypatch.setattr(launch.shutil, "disk_usage", lambda p: type("U", (), {"free": 10**12})())
    launch.setup_model()
    assert got == [(launch.MODEL_URL, launch.MODEL_SHA256), (launch.DRAFT_URL, launch.DRAFT_SHA256)]
    m = launch.read_manifest()
    assert m["model"].endswith(launch.MODEL_FILE) and m["draft"].endswith(launch.DRAFT_FILE)
    got.clear()
    launch.write_manifest({"draft": None})
    launch.setup_model(draft=False)
    assert got == [(launch.MODEL_URL, launch.MODEL_SHA256)] and launch.read_manifest()["draft"] is None


# ---------- downloads ----------

class _FakeResponse(io.BytesIO):
    headers: dict = {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_download_keeps_a_file_with_the_right_hash(tmp_path, monkeypatch):
    body = b"tor bundle bytes"
    monkeypatch.setattr(launch.urllib.request, "urlopen", lambda req, timeout: _FakeResponse(body))
    dest = launch.download("https://example.invalid/x", tmp_path / "x.tar.gz", hashlib.sha256(body).hexdigest(), "x")
    assert dest.read_bytes() == body
    assert not (tmp_path / "x.tar.gz.part").exists()


def test_download_deletes_a_file_with_the_wrong_hash(tmp_path, monkeypatch):
    monkeypatch.setattr(launch.urllib.request, "urlopen", lambda req, timeout: _FakeResponse(b"tampered"))
    with pytest.raises(launch.LaunchError, match="SHA-256"):
        launch.download("https://example.invalid/x", tmp_path / "x.zip", "0" * 64, "x")
    assert list(tmp_path.iterdir()) == []


def test_download_skips_a_file_already_there(tmp_path, monkeypatch):
    body = b"already here"
    (tmp_path / "m.gguf").write_bytes(body)

    def no_network(*a, **k):
        raise AssertionError("should not download")

    monkeypatch.setattr(launch.urllib.request, "urlopen", no_network)
    launch.download("https://example.invalid/m", tmp_path / "m.gguf", hashlib.sha256(body).hexdigest(), "m")


# ---------- unpacking ----------

def _tar(path: Path, members: list[tarfile.TarInfo], payload: bytes = b"x") -> Path:
    with tarfile.open(path, "w:gz") as tf:
        for m in members:
            if m.isfile():
                m.size = len(payload)
                tf.addfile(m, io.BytesIO(payload))
            else:
                tf.addfile(m)
    return path


def test_extract_zip_and_find_program(tmp_path):
    archive = tmp_path / "llama.zip"
    exe = "llama-server.exe" if os.name == "nt" else "llama-server"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr(exe, b"binary")
        zf.writestr("ggml.dll", b"lib")
    out = launch.extract(archive, tmp_path / "llama")
    assert launch.find_program(out, "llama-server") == out / exe


def test_extract_refuses_zip_slip(tmp_path):
    archive = tmp_path / "bad.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("../evil.txt", b"x")
    with pytest.raises(launch.LaunchError, match="unsafe"):
        launch.extract(archive, tmp_path / "out")
    assert not (tmp_path / "evil.txt").exists() and not (tmp_path / "out").exists()


def test_extract_refuses_tar_link_leaving_the_folder(tmp_path):
    link = tarfile.TarInfo("tor/libevent.so")
    link.type, link.linkname = tarfile.SYMTYPE, "../../../etc/passwd"
    with pytest.raises(launch.LaunchError, match="link"):
        launch.extract(_tar(tmp_path / "t.tar.gz", [link]), tmp_path / "out")


def test_extract_tar_keeps_links_inside_the_folder(tmp_path):
    f = tarfile.TarInfo("tor/libevent-2.1.so.7")
    f.type = tarfile.REGTYPE
    link = tarfile.TarInfo("tor/libevent.so")
    link.type, link.linkname = tarfile.SYMTYPE, "libevent-2.1.so.7"
    out = launch.extract(_tar(tmp_path / "t.tar.gz", [f, link]), tmp_path / "out")
    assert (out / "tor" / "libevent-2.1.so.7").read_bytes() == b"x"


# ---------- commands ----------

def test_tor_command_uses_loopback_socks_and_bundle_geoip(tmp_path):
    bundle = tmp_path / "bundle"
    (bundle / "tor").mkdir(parents=True)
    (bundle / "data").mkdir()
    (bundle / "data" / "geoip").write_text("")
    cmd = launch.tor_command(bundle / "tor" / "tor", tmp_path / "data")
    assert cmd[cmd.index("--SocksPort") + 1] == "127.0.0.1:9050"
    assert "--ignore-missing-torrc" in cmd and "--GeoIPFile" in cmd and "--GeoIPv6File" not in cmd


@pytest.mark.parametrize("build,gpu", [("cpu", False), ("vulkan", True), ("metal", True)])
def test_llama_command_matches_tested_flags(build, gpu):
    cmd = launch.llama_command(Path("llama-server"), Path("m.gguf"), build)
    assert cmd[cmd.index("--host") + 1] == "127.0.0.1" and cmd[cmd.index("--port") + 1] == "8080"
    assert ["-c", "32768", "-np", "1", "--jinja"] == cmd[cmd.index("-c"):cmd.index("--jinja") + 1]
    assert ("-ngl" in cmd) is gpu
    assert "-md" not in cmd and "--spec-type" not in cmd  # no drafter unless one is given


@pytest.mark.parametrize("build,gpu", [("cpu", False), ("vulkan", True)])
def test_llama_command_with_drafter_turns_on_mtp(build, gpu):
    cmd = launch.llama_command(Path("llama-server"), Path("m.gguf"), build, Path("d.gguf"))
    assert cmd[cmd.index("-md") + 1] == "d.gguf"
    assert cmd[cmd.index("--spec-type") + 1] == "draft-mtp" and cmd[cmd.index("--spec-draft-n-max") + 1] == "4"
    assert ("-ngld" in cmd) is gpu


def test_backend_runs_from_source_src():
    cmd, env = launch.backend_command()
    assert cmd[1:] == ["-m", "access_layer.app"]
    assert env["PYTHONPATH"].split(os.pathsep)[0] == str(launch.SOURCE / "src")


def test_launcher_ports_match_example_settings():
    import json
    s = json.loads((launch.SOURCE / "examples" / "app_settings.json").read_text(encoding="utf-8"))
    assert s["network"]["socks"] == "socks5h://127.0.0.1:9050"
    assert any(m.get("base_url") == "http://127.0.0.1:8080/v1" for m in s["model_options"])
    assert any(o.get("url") == "http://127.0.0.1:8888" for o in s["search_options"])


def test_node_major():
    assert launch.node_major("v20.11.1") == 20 and launch.node_major("") == 0 and launch.node_major("garbage") == 0


# ---------- start plan ----------

def _args(**kw):
    base = dict(llama=False, model_path=None, no_draft=False, draft_path=None, searxng=False, anvil=False,
                no_tor=False, no_browser=True)
    base.update(kw)
    return argparse.Namespace(**base)


@pytest.fixture
def installed(data, monkeypatch, tmp_path):
    venv = tmp_path / "venv"
    py = launch.venv_python(venv)
    py.parent.mkdir(parents=True)
    py.write_text("")
    web = tmp_path / "web"
    (web / "node_modules").mkdir(parents=True)
    monkeypatch.setattr(launch, "VENV", venv)
    monkeypatch.setattr(launch, "WEB", web)
    monkeypatch.setattr(launch, "npm_command", lambda: "npm")
    return data


def test_start_refuses_before_setup(data, monkeypatch, tmp_path):
    monkeypatch.setattr(launch, "VENV", tmp_path / "nothing")
    with pytest.raises(launch.LaunchError, match="setup"):
        launch.plan_services(_args(), {})


def test_start_reuses_a_running_tor_and_always_starts_backend_and_page(installed, monkeypatch):
    monkeypatch.setattr(launch, "port_open", lambda port, host="127.0.0.1": port == 9050)
    services, notes = launch.plan_services(_args(), {})
    assert [s.name for s in services] == ["backend", "page"]
    assert any("Tor: already running" in n for n in notes)
    assert all(s.critical for s in services)


def test_start_refuses_when_backend_port_is_taken(installed, monkeypatch):
    monkeypatch.setattr(launch, "port_open", lambda port, host="127.0.0.1": port == 8765)
    with pytest.raises(launch.LaunchError, match="8765"):
        launch.plan_services(_args(), {})


def test_start_without_tor_install_says_run_setup(installed, monkeypatch):
    monkeypatch.setattr(launch, "port_open", lambda port, host="127.0.0.1": False)
    with pytest.raises(launch.LaunchError, match="Tor is not installed"):
        launch.plan_services(_args(), {})
    services, notes = launch.plan_services(_args(no_tor=True), {})
    assert [s.name for s in services] == ["backend", "page"] and "direct" in notes[0]


def test_llama_needs_a_model(installed, monkeypatch, tmp_path):
    monkeypatch.setattr(launch, "port_open", lambda port, host="127.0.0.1": port == 9050)
    server = tmp_path / "llama" / ("llama-server.exe" if os.name == "nt" else "llama-server")
    server.parent.mkdir()
    server.write_text("")
    manifest = {"llama": {"dir": str(server.parent), "build": "cpu"}}
    with pytest.raises(launch.LaunchError, match="setup --model"):
        launch.plan_services(_args(llama=True), manifest)
    model = tmp_path / "m.gguf"
    model.write_text("")
    services, _ = launch.plan_services(_args(llama=True, model_path=str(model)), manifest)
    llama = services[0]
    assert llama.name == "llama" and str(model) in llama.cmd and not llama.critical


@pytest.fixture
def llama_installed(installed, monkeypatch, tmp_path):
    monkeypatch.setattr(launch, "port_open", lambda port, host="127.0.0.1": port == 9050)
    server = tmp_path / "llama" / ("llama-server.exe" if os.name == "nt" else "llama-server")
    server.parent.mkdir()
    server.write_text("")
    model, draft = tmp_path / "m.gguf", tmp_path / "d.gguf"
    model.write_text("")
    draft.write_text("")
    return {"llama": {"dir": str(server.parent), "build": "cpu"}, "model": str(model), "draft": str(draft)}


def test_llama_uses_the_drafter_by_default(llama_installed):
    services, notes = launch.plan_services(_args(llama=True), llama_installed)
    cmd = services[0].cmd
    assert cmd[cmd.index("-md") + 1] == llama_installed["draft"] and "draft-mtp" in cmd
    assert not any("drafter" in n for n in notes)


def test_no_draft_starts_without_mtp(llama_installed):
    services, notes = launch.plan_services(_args(llama=True, no_draft=True), llama_installed)
    assert "-md" not in services[0].cmd and any("--no-draft" in n for n in notes)


def test_missing_drafter_says_run_setup_or_no_draft(llama_installed):
    del llama_installed["draft"]
    with pytest.raises(launch.LaunchError, match="setup --model.*--no-draft"):
        launch.plan_services(_args(llama=True), llama_installed)


def test_custom_model_skips_the_drafter_unless_draft_path(llama_installed, tmp_path):
    other = tmp_path / "other.gguf"
    other.write_text("")
    services, notes = launch.plan_services(_args(llama=True, model_path=str(other)), llama_installed)
    assert "-md" not in services[0].cmd and any("--draft-path" in n for n in notes)
    services, _ = launch.plan_services(_args(llama=True, model_path=str(other), draft_path=llama_installed["draft"]),
                                       llama_installed)
    assert services[0].cmd[services[0].cmd.index("-md") + 1] == llama_installed["draft"]
    with pytest.raises(launch.LaunchError, match="No drafter file"):
        launch.plan_services(_args(llama=True, draft_path=str(tmp_path / "missing.gguf")), llama_installed)


def test_searxng_runs_through_tor_unless_no_tor(installed, monkeypatch):
    monkeypatch.setattr(launch, "port_open", lambda port, host="127.0.0.1": port == 9050)
    monkeypatch.setattr(launch, "searxng_installed", lambda: True)
    services, _ = launch.plan_services(_args(searxng=True), {})
    assert services[0].name == "searxng" and "--no-tor" not in services[0].cmd
    services, _ = launch.plan_services(_args(searxng=True, no_tor=True), {})
    assert "--no-tor" in services[0].cmd


def test_cli_help_parses():
    with pytest.raises(SystemExit) as e:
        launch.main(["--help"])
    assert e.value.code == 0


@pytest.mark.skipif(os.name != "nt", reason="job objects are Windows-only")
def test_programs_stop_when_the_launcher_dies(tmp_path):
    """Closing the window (here: the launcher exiting hard) must not leave Tor, backend or page running."""
    import subprocess
    import time

    script = tmp_path / "fake_launcher.py"
    script.write_text(
        "import importlib.util, os, sys\n"
        f"spec = importlib.util.spec_from_file_location('kl', r'{LAUNCH}')\n"
        "m = importlib.util.module_from_spec(spec); sys.modules['kl'] = m; spec.loader.exec_module(m)\n"
        "assert m.tie_children_to_launcher()\n"
        "svc = m.Service('probe', [sys.executable, '-c', 'import time; time.sleep(60)'], 1, to_console=True)\n"
        "m.spawn(svc)\n"
        "print(svc.proc.pid, flush=True)\n"
        "os._exit(0)\n",
        encoding="utf-8",
    )
    out = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=30)
    child = int(out.stdout.strip())
    for _ in range(20):
        alive = str(child) in subprocess.run(["tasklist", "/FI", f"PID eq {child}"], capture_output=True, text=True).stdout
        if not alive:
            break
        time.sleep(0.25)
    assert not alive


@pytest.mark.skipif(os.name == "nt", reason="the executable bit is POSIX-only")
def test_find_program_skips_the_tor_bundles_debug_symbols(tmp_path):
    # The Tor Expert Bundle holds the real program in tor/tor and its debug symbols in debug/tor at the
    # same depth; starting debug/tor fails with "Exec format error". Both orders of creation are tried.
    for first in ("debug", "tor"):
        root = tmp_path / first
        for sub in ((first, "tor" if first == "debug" else "debug")):
            folder = root / sub
            folder.mkdir(parents=True)
            prog = folder / "tor"
            prog.write_bytes(b"\x7fELF")
            prog.chmod(0o755 if sub == "tor" else 0o644)
        assert launch.find_program(root, "tor") == root / "tor" / "tor"


@pytest.mark.skipif(os.name == "nt", reason="the executable bit is POSIX-only")
def test_find_program_prefers_a_runnable_file(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "tor").write_bytes(b"not a program")
    (tmp_path / "a" / "tor").chmod(0o644)
    (tmp_path / "b" / "tor").write_bytes(b"\x7fELF")
    (tmp_path / "b" / "tor").chmod(0o755)
    assert launch.find_program(tmp_path, "tor") == tmp_path / "b" / "tor"
