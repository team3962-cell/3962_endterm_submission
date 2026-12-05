#!/usr/bin/env python3
"""Kibo launcher: set up once, then start everything with one command. Standard library only.

    python source/launch.py setup              # Python and web packages, Tor, llama.cpp, SearXNG
    python source/launch.py setup --model      # ...and the Gemma 4 E4B model (about 5 GB) and its MTP drafter
    python source/launch.py start              # Tor, the backend and the page; opens the browser
    python source/launch.py start --llama --searxng --anvil
    python source/launch.py status             # what is installed and what is running
    python source/launch.py fresh-start        # forget stored keys and the PIN (next start = first start)

Setup downloads directly (not through Tor): nothing private is sent while installing, and the app's
protections only matter once it runs. Every download is pinned to a version and checked against its
published SHA-256 before it is unpacked.

The launcher reads no app settings (they are in the PIN-locked vault). It starts the services on
the ports the example settings use: Tor 9050, llama-server 8080, SearXNG 8888, Anvil 8545,
backend 8765, page 5173. A service already listening on its port is used as it is.
Downloaded programs live in %LOCALAPPDATA%\\access-layer (Windows) or ~/.local/share/access-layer.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import time
import urllib.request
import webbrowser
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "source"
WEB = SOURCE / "web"
VENV = ROOT / ".venv"
SEARXNG_SCRIPT = SOURCE / "examples" / "searxng" / "searxng_local.py"

HOST = "127.0.0.1"
PORTS = {"tor": 9050, "llama": 8080, "searxng": 8888, "anvil": 8545, "backend": 8765, "page": 5173}
PAGE_URL = f"http://{HOST}:{PORTS['page']}"

# Tor Expert Bundle (Tor Project). Hashes from sha256sums-signed-build.txt of the same release.
TOR_VERSION = "16.0.3"
TOR_URL = "https://archive.torproject.org/tor-package-archive/torbrowser/{v}/tor-expert-bundle-{p}-{v}.tar.gz"
TOR_SHA256 = {
    "windows-x86_64": "b70cabe2b93b5b1fd144466e42afaabe7a1a470228912657b3b5776e9cb7a9f1",
    "linux-x86_64": "a3fae0d3c263b81ba09e3446bd2af92bc9f8f6edf5bd8f16ab666c6140dc29f7",
    "linux-aarch64": "4252a9635fa7c9ab65bb26568364f76adaf0b7f23a1e60448c2d855afdd3f57b",
    "macos-aarch64": "0afc78ae11288edd5e5cbb6f3ca45ede0505f275aabd95ccccd620630ee59e28",
    "macos-x86_64": "57b86966733bc1abf7f2aedaad95a94f4dd79517bdadf9028260f2ac97204a8a",
}

# llama.cpp release b9873. Hashes from the GitHub release. (The local-model benchmarks ran on b12360 on Colab.)
LLAMA_TAG = "b9873"
LLAMA_URL = "https://github.com/ggml-org/llama.cpp/releases/download/{tag}/{name}"
LLAMA_ASSETS = {
    ("windows", "x86_64", "cpu"): ("llama-b9873-bin-win-cpu-x64.zip", "18994b4b365dc67db9933c8d285f9f5dca614ff771a5aa0097377c2a170b7bff"),
    ("windows", "x86_64", "vulkan"): ("llama-b9873-bin-win-vulkan-x64.zip", "5390642e5b68eeb333db560b877a6e349ae30d381f86d807776e961bd9dfe275"),
    ("windows", "arm64", "cpu"): ("llama-b9873-bin-win-cpu-arm64.zip", "4e84e92b700808260ecbd778742075483714c341f6110802181237c7869d6568"),
    ("linux", "x86_64", "cpu"): ("llama-b9873-bin-ubuntu-x64.tar.gz", "5ee4a6c49fec13545b0e2eeeee3d13d1cd594c195e4e38464a205935c41e0f73"),
    ("linux", "x86_64", "vulkan"): ("llama-b9873-bin-ubuntu-vulkan-x64.tar.gz", "0fa2e5300e73982b6e350f2647c7355296959d6956a20f548878995930c93620"),
    ("linux", "arm64", "cpu"): ("llama-b9873-bin-ubuntu-arm64.tar.gz", "75932910b85c12164c5c29b23b6855b17b68e36b6864837b1fa293a64204e814"),
    ("linux", "arm64", "vulkan"): ("llama-b9873-bin-ubuntu-vulkan-arm64.tar.gz", "68a14957777d41a7641e4258281ff9bc0488478b113227ef70bf20775f1af0c1"),
    ("macos", "arm64", "metal"): ("llama-b9873-bin-macos-arm64.tar.gz", "2499e06ffa95f3bb852579b4b3b80f14a8079061b642c6bf2e6287f6b0a91038"),
    ("macos", "x86_64", "cpu"): ("llama-b9873-bin-macos-x64.tar.gz", "724c1672e32a1c1491cd180e0b64a69c962f2047ac8d0c83b1f7394fe2e40d7d"),
}
GPU_BUILDS = {"vulkan", "metal"}

# Gemma 4 E4B, Q4_K_M, pinned to one revision of the Hugging Face repo. Hash from the repo's LFS record.
MODEL_FILE = "gemma-4-E4B-it-Q4_K_M.gguf"
MODEL_URL = "https://huggingface.co/unsloth/gemma-4-E4B-it-GGUF/resolve/bfc15c382204943c3a8fff0c750b94ae2364d7a3/" + MODEL_FILE
MODEL_SHA256 = "85a896a047553e842f25297ee5b031d64ff30147d9c4af17b1e4b394cd1fab87"
MODEL_SIZE = 4_977_171_584

# The Gemma 4 E4B MTP drafter from the same pinned revision: a small "assistant" model that guesses a few
# tokens ahead; the main model checks every guessed token, so answers are the same, only (often) faster.
# Needs llama.cpp with ggml-org/llama.cpp#24282 (merged 8 Jun 2026; b9873 has it). On by default; --no-draft turns it off.
DRAFT_FILE = "mtp-gemma-4-E4B-it.gguf"
DRAFT_URL = "https://huggingface.co/unsloth/gemma-4-E4B-it-GGUF/resolve/bfc15c382204943c3a8fff0c750b94ae2364d7a3/" + DRAFT_FILE
DRAFT_SHA256 = "b6a723115efa510d3b3215db1e26790dae84cd08c2134a764f3d194f1f0c3376"
DRAFT_SIZE = 98_653_248

# llama-server flags the planner was tested with (see README "Resource usage").
LLAMA_FLAGS = ["-c", "32768", "-np", "1", "--jinja"]
# Added only when the drafter is used. The planner benchmarks ran without it.
DRAFT_FLAGS = ["--spec-type", "draft-mtp", "--spec-draft-n-max", "4"]
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) Gecko/20100101 Firefox/140.0"
IS_WINDOWS = os.name == "nt"


class LaunchError(Exception):
    """A problem the user can fix; printed without a traceback."""


# ---------- places ----------

def data_dir() -> Path:
    """Same base folder as examples/searxng/searxng_local.py uses."""
    if IS_WINDOWS:
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "access-layer"


def manifest_path() -> Path:
    return data_dir() / "installed.json"


def read_manifest() -> dict:
    try:
        return json.loads(manifest_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_manifest(update: dict) -> None:
    data = read_manifest()
    data.update(update)
    manifest_path().parent.mkdir(parents=True, exist_ok=True)
    manifest_path().write_text(json.dumps(data, indent=2), encoding="utf-8")


def venv_python(venv: Optional[Path] = None) -> Path:
    return (venv or VENV) / ("Scripts/python.exe" if IS_WINDOWS else "bin/python")


def searxng_installed() -> bool:
    folder = data_dir() / "searxng"
    return venv_python(folder / ".venv").exists()


# ---------- platform ----------

def detect_platform(system: Optional[str] = None, machine: Optional[str] = None) -> tuple[str, str]:
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    os_name = {"windows": "windows", "linux": "linux", "darwin": "macos"}.get(system)
    arch = {"amd64": "x86_64", "x86_64": "x86_64", "x64": "x86_64", "arm64": "arm64", "aarch64": "arm64"}.get(machine)
    if os_name is None or arch is None:
        raise LaunchError(f"This system ({system} {machine}) has no prebuilt Tor or llama.cpp here; install them by hand (see docs/README.md).")
    return os_name, arch


def default_llama_build(os_name: str, arch: str) -> str:
    return "metal" if (os_name, arch) == ("macos", "arm64") else "cpu"


def tor_asset(os_name: str, arch: str) -> tuple[str, str]:
    key = f"{os_name}-{'aarch64' if arch == 'arm64' else arch}"
    if key not in TOR_SHA256:
        raise LaunchError(f"No Tor Expert Bundle for {key}; install Tor by hand or use start --no-tor.")
    return TOR_URL.format(v=TOR_VERSION, p=key), TOR_SHA256[key]


def llama_asset(os_name: str, arch: str, build: str) -> tuple[str, str, str]:
    key = (os_name, arch, build)
    if key not in LLAMA_ASSETS:
        builds = sorted(b for (o, a, b) in LLAMA_ASSETS if (o, a) == (os_name, arch))
        raise LaunchError(f"No llama.cpp '{build}' build for {os_name} {arch}; choose one of: {', '.join(builds) or 'none'}.")
    name, sha = LLAMA_ASSETS[key]
    return LLAMA_URL.format(tag=LLAMA_TAG, name=name), name, sha


# ---------- downloads ----------

def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url: str, dest: Path, sha256: str, label: str) -> Path:
    """Fetch url to dest unless a file with the right hash is already there. Refuses a wrong hash."""
    if dest.exists() and file_sha256(dest) == sha256:
        print(f"  {label}: already downloaded")
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    h = hashlib.sha256()
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp, open(part, "wb") as out:
            total = int(resp.headers.get("Content-Length") or 0)
            done, shown = 0, -1
            for chunk in iter(lambda: resp.read(1 << 20), b""):
                out.write(chunk)
                h.update(chunk)
                done += len(chunk)
                pct = done * 100 // total if total else -1
                if pct != shown and (pct % 5 == 0 or pct < 0):
                    shown = pct
                    size = f"{done / 1e6:.0f} MB" + (f" of {total / 1e6:.0f} MB ({pct}%)" if total else "")
                    print(f"\r  {label}: {size}   ", end="", flush=True)
        print()
    except OSError as exc:
        part.unlink(missing_ok=True)
        raise LaunchError(f"Could not download {label} from {url}: {exc}") from exc
    if h.hexdigest() != sha256:
        part.unlink(missing_ok=True)
        raise LaunchError(f"{label}: the download does not match its published SHA-256, so it was deleted. Try again later.")
    os.replace(part, dest)
    return dest


def _safe_name(name: str) -> bool:
    p = PurePosixPath(name.replace("\\", "/"))
    return not (p.is_absolute() or ".." in p.parts or (p.parts and ":" in p.parts[0]))


def extract(archive: Path, target: Path) -> Path:
    """Unpack a .zip or .tar.gz into target (replacing it), refusing names or links that leave it."""
    staging = target.with_name(target.name + ".new")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    try:
        if archive.name.endswith(".zip"):
            with zipfile.ZipFile(archive) as zf:
                bad = [n for n in zf.namelist() if not _safe_name(n)]
                if bad:
                    raise LaunchError(f"{archive.name} has unsafe paths ({bad[0]}); not unpacked.")
                zf.extractall(staging)
        else:
            with tarfile.open(archive, "r:gz") as tf:
                members = tf.getmembers()
                for m in members:
                    if not _safe_name(m.name):
                        raise LaunchError(f"{archive.name} has unsafe paths ({m.name}); not unpacked.")
                    if m.issym() or m.islnk():
                        link = m.linkname if m.islnk() else str(PurePosixPath(m.name).parent / m.linkname)
                        if not _safe_name(os.path.normpath(link).replace("\\", "/")):
                            raise LaunchError(f"{archive.name} has a link leaving the folder ({m.name}); not unpacked.")
                    elif not (m.isfile() or m.isdir()):
                        raise LaunchError(f"{archive.name} has a special file ({m.name}); not unpacked.")
                if hasattr(tarfile, "data_filter"):
                    tf.extractall(staging, filter="data")
                else:  # Python before 3.11.4: members were checked above
                    tf.extractall(staging, members=members)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    shutil.rmtree(target, ignore_errors=True)
    os.replace(staging, target)
    return target


def find_program(folder: Path, name: str) -> Optional[Path]:
    """The program `name` inside an unpacked bundle.

    Bundles can hold more than one file with the program's name: the Tor Expert Bundle has the real
    program in tor/tor and its debug symbols in debug/tor, which cannot be run ("Exec format error").
    So files under a debug folder are skipped, runnable files come before the rest, then the shallowest."""
    exe = name + (".exe" if IS_WINDOWS else "")
    hits = [p for p in folder.rglob(exe)
            if p.is_file() and not any(part.lower() in ("debug", ".debug") for part in p.relative_to(folder).parts[:-1])]
    hits.sort(key=lambda p: (not (IS_WINDOWS or os.access(p, os.X_OK)), len(p.parts), str(p)))
    return hits[0] if hits else None


# ---------- setup ----------

def run(cmd: list, **kw) -> None:
    print("  $ " + " ".join(str(c) for c in cmd))
    try:
        subprocess.run([str(c) for c in cmd], check=True, **kw)
    except FileNotFoundError as exc:
        raise LaunchError(f"Could not run {cmd[0]}: {exc}") from exc
    except subprocess.CalledProcessError as exc:
        raise LaunchError(f"This step failed (exit code {exc.returncode}): {' '.join(str(c) for c in cmd)}") from exc


def npm_command() -> str:
    npm = shutil.which("npm")
    if not npm:
        raise LaunchError("Node.js 18+ with npm is needed for the page. Install it from https://nodejs.org, then run setup again.")
    return npm


def setup_python() -> None:
    py = venv_python()
    if not py.exists():
        run([sys.executable, "-m", "venv", VENV])
    if subprocess.run([str(py), "-m", "pip", "--version"], capture_output=True).returncode != 0:
        run([py, "-m", "ensurepip", "--upgrade"])  # a venv made by uv has no pip
    run([py, "-m", "pip", "install", "--disable-pip-version-check", "-q", "-r", SOURCE / "requirements.txt"])


def node_major(version: str) -> int:
    head = version.strip().lstrip("v").split(".")[0]
    return int(head) if head.isdigit() else 0


def setup_web() -> None:
    npm = npm_command()
    node = shutil.which("node")
    found = subprocess.run([node, "--version"], capture_output=True, text=True).stdout.strip() if node else ""
    if node_major(found) < 18:
        raise LaunchError(f"Node.js 18+ is needed (found {found or 'none'}). Install it from https://nodejs.org.")
    if (WEB / "node_modules" / ".package-lock.json").exists():
        print("  web packages: already installed")
        return
    run([npm, "--prefix", WEB, "ci"])


def setup_tor(os_name: str, arch: str) -> None:
    url, sha = tor_asset(os_name, arch)
    archive = download(url, data_dir() / "downloads" / url.rsplit("/", 1)[1], sha, f"Tor {TOR_VERSION}")
    folder = data_dir() / "tor" / TOR_VERSION
    if find_program(folder, "tor") is None:
        extract(archive, folder)
    if find_program(folder, "tor") is None:
        raise LaunchError(f"The Tor bundle has no tor program in {folder}.")
    write_manifest({"tor": {"version": TOR_VERSION, "dir": str(folder)}})


def setup_llama(os_name: str, arch: str, build: str) -> None:
    url, name, sha = llama_asset(os_name, arch, build)
    archive = download(url, data_dir() / "downloads" / name, sha, f"llama.cpp {LLAMA_TAG} ({build})")
    folder = data_dir() / "llama" / f"{LLAMA_TAG}-{build}"
    if find_program(folder, "llama-server") is None:
        extract(archive, folder)
    if find_program(folder, "llama-server") is None:
        raise LaunchError(f"The llama.cpp archive has no llama-server in {folder}.")
    write_manifest({"llama": {"tag": LLAMA_TAG, "build": build, "dir": str(folder)}})


def setup_searxng() -> None:
    if searxng_installed():
        print("  SearXNG: already installed")
        return
    run([venv_python(), SEARXNG_SCRIPT, "install", "--no-tor"])


def setup_model(draft: bool = True) -> None:
    free = shutil.disk_usage(data_dir() if data_dir().exists() else Path.home()).free
    dest = data_dir() / "models" / MODEL_FILE
    draft_dest = data_dir() / "models" / DRAFT_FILE
    need = (0 if dest.exists() else MODEL_SIZE) + (DRAFT_SIZE if draft and not draft_dest.exists() else 0)
    if need and free < need * 1.1:
        raise LaunchError(f"The model needs about {need / 1e9:.1f} GB free; only {free / 1e9:.1f} GB is free.")
    download(MODEL_URL, dest, MODEL_SHA256, "Gemma 4 E4B model")
    write_manifest({"model": str(dest)})
    if draft:
        download(DRAFT_URL, draft_dest, DRAFT_SHA256, "Gemma 4 E4B MTP drafter")
        write_manifest({"draft": str(draft_dest)})


def cmd_setup(args: argparse.Namespace) -> None:
    if sys.version_info < (3, 11):
        raise LaunchError("Python 3.11 or newer is needed (3.13 is what the tests ran on).")
    os_name, arch = detect_platform()
    build = args.llama_build or default_llama_build(os_name, arch)
    steps = [("Python packages", setup_python), ("Web page packages", setup_web),
             ("Tor", lambda: setup_tor(os_name, arch)), ("llama.cpp", lambda: setup_llama(os_name, arch, build))]
    if not args.skip_searxng:
        steps.append(("SearXNG", setup_searxng))
    if args.model:
        draft = not getattr(args, "no_draft", False)
        steps.append(("Gemma 4 E4B model" + (" and MTP drafter" if draft else ""), lambda: setup_model(draft)))
    for i, (label, step) in enumerate(steps, 1):
        print(f"[{i}/{len(steps)}] {label}")
        step()
    print("\nSetup done. Start with:  python source/launch.py start")
    if not args.model:
        print("For the local model, run setup --model once, then start --llama.")


# ---------- start ----------

def port_open(port: int, host: str = HOST) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def wait_port(port: int, seconds: float, proc: Optional[subprocess.Popen] = None) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if port_open(port):
            return True
        if proc is not None and proc.poll() is not None:
            return False
        time.sleep(0.5)
    return False


def lib_env(folder: Path) -> dict:
    """Bundled Linux programs find their shared libraries next to themselves."""
    env = dict(os.environ)
    if sys.platform.startswith("linux"):
        env["LD_LIBRARY_PATH"] = os.pathsep.join(filter(None, [str(folder), env.get("LD_LIBRARY_PATH", "")]))
    return env


def tor_command(tor: Path, data: Path) -> list[str]:
    bundle = tor.parent.parent
    empty = data / "torrc"
    cmd = [str(tor), "-f", str(empty), "--ignore-missing-torrc",
           "--SocksPort", f"{HOST}:{PORTS['tor']}", "--DataDirectory", str(data / "tor-data")]
    for opt, name in (("--GeoIPFile", "geoip"), ("--GeoIPv6File", "geoip6")):
        geo = bundle / "data" / name
        if geo.exists():
            cmd += [opt, str(geo)]
    return cmd


def llama_command(server: Path, model: Path, build: str, draft: Optional[Path] = None) -> list[str]:
    cmd = [str(server), "-m", str(model), "--host", HOST, "--port", str(PORTS["llama"]), *LLAMA_FLAGS]
    if build in GPU_BUILDS:
        cmd += ["-ngl", "99"]
    if draft is not None:
        cmd += ["-md", str(draft), *DRAFT_FLAGS]
        if build in GPU_BUILDS:
            cmd += ["-ngld", "99"]
    return cmd


def pick_draft(args: argparse.Namespace, manifest: dict) -> tuple[Optional[Path], Optional[str]]:
    """The drafter to use with --llama (on by default), and a note when it is left out."""
    if getattr(args, "no_draft", False):
        return None, "llama-server: MTP drafter off (--no-draft)"
    if getattr(args, "draft_path", None):
        draft = Path(args.draft_path)
        if not draft.exists():
            raise LaunchError(f"No drafter file at {draft}.")
        return draft, None
    if args.model_path:
        return None, "llama-server: MTP drafter off (it fits only the Gemma 4 E4B model; pass --draft-path to use one with --model-path)"
    draft = Path(manifest["draft"]) if manifest.get("draft") else None
    if draft is None or not draft.exists():
        raise LaunchError("No MTP drafter file: run  python source/launch.py setup --model  again "
                          "(it keeps the model and fetches the drafter), or start with --no-draft.")
    return draft, None


def backend_command() -> tuple[list[str], dict]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(SOURCE / "src"), env.get("PYTHONPATH", "")]))
    return [str(venv_python()), "-m", "access_layer.app"], env


def find_anvil() -> Optional[str]:
    found = shutil.which("anvil")
    if found:
        return found
    local = Path.home() / ".foundry" / "bin" / ("anvil.exe" if IS_WINDOWS else "anvil")
    return str(local) if local.exists() else None


@dataclass
class Service:
    name: str
    cmd: list
    port: int
    env: Optional[dict] = None
    critical: bool = False
    to_console: bool = False
    wait_seconds: float = 30
    proc: Optional[subprocess.Popen] = field(default=None, repr=False)
    log: Optional[Path] = None


def spawn(svc: Service) -> None:
    kw: dict = {"cwd": str(ROOT), "env": svc.env, "stdin": subprocess.DEVNULL}
    if IS_WINDOWS:
        kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # Ctrl+C reaches only the launcher
    else:
        kw["start_new_session"] = True
    if not svc.to_console:
        svc.log = data_dir() / "logs" / f"{svc.name}.log"
        svc.log.parent.mkdir(parents=True, exist_ok=True)
        out = open(svc.log, "ab")
        kw.update(stdout=out, stderr=subprocess.STDOUT)
    try:
        svc.proc = subprocess.Popen([str(c) for c in svc.cmd], **kw)
        if IS_WINDOWS:
            add_to_job(svc.proc)
    except OSError as exc:
        raise LaunchError(f"Could not start {svc.name}: {exc}") from exc


def stop(svc: Service) -> None:
    p = svc.proc
    if p is None or p.poll() is not None:
        return
    if IS_WINDOWS:
        subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
    else:
        try:
            os.killpg(p.pid, signal.SIGTERM)
            p.wait(5)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        p.wait(5)
    except subprocess.TimeoutExpired:
        pass


def tie_children_to_launcher() -> bool:
    """Make the programs we start stop with us, even if the terminal window is closed.

    Windows: a job object that kills every process in it when the launcher's handle to it closes;
    spawn() puts each program in it as it starts (their own children follow). The launcher itself
    stays out, so a browser it opens is not closed with it. Elsewhere: treat SIGHUP/SIGTERM like
    Ctrl+C so the clean-up in cmd_start runs.
    """
    if not IS_WINDOWS:
        def _stop(_sig, _frame):
            raise KeyboardInterrupt
        for sig in (signal.SIGHUP, signal.SIGTERM):
            signal.signal(sig, _stop)
        return True
    import ctypes
    from ctypes import wintypes

    class _Basic(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

    class _Extended(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", _Basic), ("IoInfo", ctypes.c_uint64 * 6),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = k32.CreateJobObjectW(None, None)
    info = _Extended()
    info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not job or not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):  # 9: extended limits
        return False
    global _JOB
    _JOB = (k32, job)  # never closed by us: Windows closes it when the launcher exits
    return True


_JOB = None


def add_to_job(proc: subprocess.Popen) -> None:
    if _JOB is not None:
        k32, job = _JOB
        k32.AssignProcessToJobObject(job, int(proc._handle))


def plan_services(args: argparse.Namespace, manifest: dict) -> tuple[list[Service], list[str]]:
    """What to start, and notes on what is reused or skipped. Raises LaunchError for missing pieces."""
    if not venv_python().exists():
        raise LaunchError("Python packages are not installed yet: run  python source/launch.py setup")
    if not (WEB / "node_modules").exists():
        raise LaunchError("Web page packages are not installed yet: run  python source/launch.py setup")
    for name in ("backend", "page"):
        if port_open(PORTS[name]):
            raise LaunchError(f"Port {PORTS[name]} ({name}) is already in use. Is Kibo already running? Stop it first.")
    services: list[Service] = []
    notes: list[str] = []
    data = data_dir()

    if args.no_tor:
        notes.append("Tor: not started (--no-tor). The example settings send traffic through Tor; switch Network to direct in Settings.")
    elif port_open(PORTS["tor"]):
        notes.append(f"Tor: already running on {PORTS['tor']}, using it")
    else:
        tor = find_program(Path(manifest.get("tor", {}).get("dir", data / "tor" / TOR_VERSION)), "tor")
        if tor is None:
            raise LaunchError("Tor is not installed: run setup, or start with --no-tor.")
        (data / "tor-data").mkdir(mode=0o700, parents=True, exist_ok=True)
        (data / "torrc").touch()
        services.append(Service("tor", tor_command(tor, data), PORTS["tor"], env=lib_env(tor.parent)))

    if args.anvil:
        if port_open(PORTS["anvil"]):
            notes.append(f"Anvil: already running on {PORTS['anvil']}, using it")
        else:
            anvil = find_anvil()
            if anvil is None:
                raise LaunchError("Anvil is not installed. Install Foundry (https://getfoundry.sh), or start without --anvil to use Sepolia.")
            services.append(Service("anvil", [anvil, "--host", HOST, "--port", str(PORTS["anvil"])], PORTS["anvil"]))

    if args.llama:
        if port_open(PORTS["llama"]):
            notes.append(f"llama-server: already running on {PORTS['llama']}, using it")
        else:
            info = manifest.get("llama", {})
            server = find_program(Path(info["dir"]), "llama-server") if info.get("dir") else None
            if server is None:
                raise LaunchError("llama.cpp is not installed: run  python source/launch.py setup")
            model = Path(args.model_path) if args.model_path else (Path(manifest["model"]) if manifest.get("model") else None)
            if model is None or not model.exists():
                raise LaunchError("No model file: run  python source/launch.py setup --model  (or pass --model-path FILE.gguf).")
            draft, note = pick_draft(args, manifest)
            if note:
                notes.append(note)
            services.append(Service("llama", llama_command(server, model, info.get("build", "cpu"), draft), PORTS["llama"],
                                    env=lib_env(server.parent), wait_seconds=180))

    if args.searxng:
        if port_open(PORTS["searxng"]):
            notes.append(f"SearXNG: already running on {PORTS['searxng']}, using it")
        else:
            if not searxng_installed():
                raise LaunchError("SearXNG is not installed: run  python source/launch.py setup")
            cmd = [str(venv_python()), str(SEARXNG_SCRIPT), "run"] + (["--no-tor"] if args.no_tor else [])
            services.append(Service("searxng", cmd, PORTS["searxng"], wait_seconds=60))

    cmd, env = backend_command()
    services.append(Service("backend", cmd, PORTS["backend"], env=env, critical=True, to_console=True, wait_seconds=60))
    services.append(Service("page", [npm_command(), "--prefix", str(WEB), "run", "dev"], PORTS["page"], critical=True))
    return services, notes


def cmd_start(args: argparse.Namespace) -> int:
    services, notes = plan_services(args, read_manifest())
    for note in notes:
        print(note)
    if not tie_children_to_launcher():
        print("Note: if you close this window instead of pressing Ctrl+C, stop the programs it started yourself.")
    started: list[Service] = []
    try:
        for svc in services:
            print(f"Starting {svc.name} on {HOST}:{svc.port} ...")
            spawn(svc)
            started.append(svc)
            if not wait_port(svc.port, svc.wait_seconds, svc.proc):
                where = f"; see {svc.log}" if svc.log else ""
                if svc.proc.poll() is not None:
                    raise LaunchError(f"{svc.name} stopped while starting (exit code {svc.proc.returncode}){where}")
                print(f"  {svc.name} is not answering yet on port {svc.port}; carrying on{where}")
        print(f"\nKibo is running. Open {PAGE_URL} in ONE tab (the backend serves one page at a time).")
        for svc in started:
            if svc.log:
                print(f"  {svc.name} log: {svc.log}")
        print("Press Ctrl+C to stop everything.\n")
        if not args.no_browser:
            webbrowser.open(PAGE_URL)
        while True:
            time.sleep(1)
            for svc in started:
                code = svc.proc.poll()
                if code is not None:
                    where = f"; see {svc.log}" if svc.log else ""
                    if svc.critical:
                        raise LaunchError(f"{svc.name} stopped (exit code {code}){where}")
                    print(f"{svc.name} stopped (exit code {code}){where}")
                    started.remove(svc)
                    break
    except KeyboardInterrupt:
        print("\nStopping ...")
        return 0
    finally:
        for svc in reversed(started):
            stop(svc)


def cmd_fresh_start(args: argparse.Namespace) -> int:
    """Run the app's fresh-start tool in the app's Python (it needs the keystore package)."""
    py = venv_python()
    if not py.exists():
        raise LaunchError("Run setup first: the app's Python environment is not there yet.")
    cmd, env = backend_command()
    cmd = [cmd[0], "-m", "access_layer.app.fresh_start"]
    cmd += [flag for flag, on in (("--yes", args.yes), ("--dry-run", args.dry_run),
                                  ("--forget-tickets", args.forget_tickets)) if on]
    return subprocess.run(cmd, env=env).returncode


def cmd_status(_args: argparse.Namespace) -> int:
    m = read_manifest()
    print(f"Data folder: {data_dir()}")
    print(f"Python packages: {'installed' if venv_python().exists() else 'missing'} ({VENV})")
    print(f"Web packages:    {'installed' if (WEB / 'node_modules').exists() else 'missing'}")
    print(f"Tor:             {m.get('tor', {}).get('version', 'missing')}")
    llama = m.get("llama")
    print(f"llama.cpp:       {llama['tag'] + ' ' + llama['build'] if llama else 'missing'}")
    print(f"SearXNG:         {'installed' if searxng_installed() else 'missing'}")
    print(f"Model:           {m.get('model') or 'not downloaded (setup --model)'}")
    print(f"MTP drafter:     {m.get('draft') or 'not downloaded (setup --model)'}")
    print()
    for name, port in PORTS.items():
        print(f"{name:8} {HOST}:{port}  {'running' if port_open(port) else '-'}")
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="launch.py", description="Set up and start Kibo.")
    sub = ap.add_subparsers(dest="command", required=True)
    s = sub.add_parser("setup", help="install packages and download Tor, llama.cpp and SearXNG")
    s.add_argument("--model", action="store_true",
                   help="also download the Gemma 4 E4B model (about 5 GB) and its MTP drafter (about 0.1 GB)")
    s.add_argument("--no-draft", action="store_true", help="with --model: do not download the MTP drafter")
    s.add_argument("--llama-build", choices=["cpu", "vulkan", "metal"],
                   help="llama.cpp build (default: cpu; metal on Apple Silicon). vulkan uses the GPU on Windows/Linux")
    s.add_argument("--skip-searxng", action="store_true", help="do not install SearXNG")
    t = sub.add_parser("start", help="start Tor, the backend and the page (plus any extras)")
    t.add_argument("--llama", action="store_true", help="also start llama-server with the local model")
    t.add_argument("--model-path", help="GGUF file for --llama (default: the one setup --model downloaded)")
    t.add_argument("--no-draft", action="store_true",
                   help="start llama-server without the MTP drafter (speculative decoding is on by default)")
    t.add_argument("--draft-path", help="drafter GGUF for --llama (default: the one setup --model downloaded)")
    t.add_argument("--searxng", action="store_true", help="also start the local SearXNG search")
    t.add_argument("--anvil", action="store_true", help="also start the Anvil test chain (needs Foundry)")
    t.add_argument("--no-tor", action="store_true", help="do not start Tor")
    t.add_argument("--no-browser", action="store_true", help="do not open the browser")
    sub.add_parser("status", help="show what is installed and running")
    f = sub.add_parser("fresh-start", help="forget stored keys and the PIN, so the next start is a first start")
    f.add_argument("--yes", action="store_true", help="do it without asking")
    f.add_argument("--dry-run", action="store_true", help="only show what would be removed")
    f.add_argument("--forget-tickets", action="store_true", help="also forget the OA chat tickets (they are lost)")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)  # keep our lines in order with the programs we run
    try:
        if args.command == "setup":
            cmd_setup(args)
            return 0
        if args.command == "start":
            return cmd_start(args) or 0
        if args.command == "fresh-start":
            return cmd_fresh_start(args)
        return cmd_status(args)
    except LaunchError as exc:
        print(f"\nError: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
