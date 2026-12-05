"""Local Helios light-client process manager for verifying remote RPC responses.

Purpose:
    Build the Helios CLI command, start (or reuse) a local Helios process bound
    to 127.0.0.1 for a configured remote execution RPC and consensus beacon RPC,
    wait until it reports the expected chain_id and synced status, and stop it
    on switch or session exit.

Inputs / Outputs:
    - HeliosSettings: validated helios configuration from app_settings.json.
    - build_helios_command(...): returns the exact argv list for Helios.
    - HeliosManager.ensure_running(execution_rpc, chain_id, settings, ...) -> str

Failure codes (ModuleError with module="app"):
    - bad_settings: unsupported chain_id or missing consensus_rpc for chain_id.
    - helios_not_installed: helios binary was not found on PATH / at configured path.
    - helios_not_synced: helios did not finish syncing within sync_timeout_seconds.
    - helios_failed: helios process failed to start or exited unexpectedly.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import collections
import shutil
import subprocess
import threading
import time
from typing import Any, Callable, Optional

from ..core import HttpRpcClient, ModuleError, RpcClient

MOD = "app"

HELIOS_ENGINES = ("wasm", "native")
# The WebAssembly Helios (official @a16z/helios package) run by Node: works on Windows, macOS and any
# Linux. "native" is the `helios` program, which has no Windows build and needs glibc 2.38+ on Linux.
WASM_SCRIPT = Path(__file__).resolve().parents[3] / "web" / "scripts" / "helios-rpc.mjs"
WASM_PACKAGE_DIR = Path(__file__).resolve().parents[3] / "web" / "node_modules" / "@a16z" / "helios"
NPM_INSTALL_HINT = "npm --prefix source/web install"

_CHAIN_NETWORKS: dict[int, str] = {
    1: "mainnet",
    11155111: "sepolia",
    17000: "holesky",
}


def _err(code: str, message: str, **details: Any) -> ModuleError:
    return ModuleError(MOD, code, message, details)


def _scrub(text: str, secrets: tuple[str, ...]) -> str:
    out = text
    for secret in secrets:
        if secret:
            out = out.replace(secret, "[REDACTED]")
    return out


def _parse_chain_id(raw: Any) -> Optional[int]:
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw if raw > 0 else None
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        try:
            val = int(text, 16) if text.lower().startswith("0x") else int(text, 10)
        except ValueError:
            return None
        return val if val > 0 else None
    return None


@dataclass(frozen=True)
class HeliosSettings:
    """Validated Helios light-client settings."""

    binary: str = "helios"
    consensus_rpc: dict[int, str] = field(default_factory=dict)
    checkpoint: dict[int, Optional[str]] = field(default_factory=dict)
    port: int = 8547
    sync_timeout_seconds: float = 120.0
    allow_http: bool = False
    engine: str = "native"  # settings files default to "wasm" (see app.session._parse_helios_settings)
    node: str = "node"


def helios_launch_prefix(cfg: "HeliosSettings") -> list[str]:
    """The program and leading arguments that start Helios for this engine."""
    if cfg.engine == "wasm":
        return [shutil.which(cfg.node) or cfg.node, str(WASM_SCRIPT)]
    return [cfg.binary]


def chain_id_to_helios_network(chain_id: int) -> str:
    """Map an EVM chain_id to the Helios --network name."""
    network = _CHAIN_NETWORKS.get(chain_id)
    if network is None:
        raise _err(
            "bad_settings",
            f"unsupported Helios chain_id: {chain_id}",
            chain_id=chain_id,
        )
    return network


def build_helios_command(
    *,
    binary: str,
    network: str,
    execution_rpc: str,
    consensus_rpc: str,
    rpc_bind_ip: str = "127.0.0.1",
    rpc_port: int = 8547,
    checkpoint: Optional[str] = None,
) -> list[str]:
    """Build the CLI argument list to launch Helios bound to 127.0.0.1."""
    cmd = [
        binary,
        "ethereum",
        "--network",
        network,
        "--execution-rpc",
        execution_rpc,
        "--consensus-rpc",
        consensus_rpc,
        "--rpc-bind-ip",
        rpc_bind_ip,
        "--rpc-port",
        str(rpc_port),
    ]
    if checkpoint:
        cmd.extend(["--checkpoint", checkpoint])
    return cmd


def check_helios(cfg: "HeliosSettings", timeout: float = 20.0) -> tuple[bool, str]:
    """Check once (no network) that Helios can start here, for the configured engine."""
    if cfg.engine != "wasm":
        return check_helios_binary(cfg.binary)
    node = shutil.which(cfg.node)
    if node is None:
        return False, "Node.js is not installed (needed to run Helios). Install Node.js 18 or newer from nodejs.org."
    if not WASM_SCRIPT.is_file():
        return False, "The Helios start script (source/web/scripts/helios-rpc.mjs) is missing from this copy of the app."
    if not WASM_PACKAGE_DIR.is_dir():
        return False, f"The Helios package is not installed. Run: {NPM_INSTALL_HINT}"
    try:
        proc = subprocess.run([node, str(WASM_SCRIPT), "--check"], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "Helios took too long to load in Node.js."
    except OSError as exc:
        return False, f"Node.js could not start Helios ({type(exc).__name__})."
    if proc.returncode != 0:
        return False, f"Helios could not be loaded in Node.js. Run: {NPM_INSTALL_HINT}"
    return True, "installed (WebAssembly)"


def check_helios_binary(binary: str, timeout: float = 5.0) -> tuple[bool, str]:
    """Check once that the Helios binary exists and can start on this computer.

    Runs ``<binary> --help`` (no network). Missing binary, a loader error such as a too-old glibc,
    or a non-zero exit -> (False, plain reason). Used to warn before a run instead of after it.
    """
    import shutil

    path = shutil.which(binary) if not any(sep in binary for sep in ("/", "\\")) else binary
    if path is None:
        return False, f"Helios is not installed (no {binary!r} on PATH). Install Helios or untick Verify with Helios."
    try:
        proc = subprocess.run([path, "--help"], capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return False, f"Helios is not installed ({binary!r} was not found). Install Helios or untick Verify with Helios."
    except subprocess.TimeoutExpired:
        return True, "installed"
    except OSError as exc:
        return False, f"Helios cannot start on this computer ({type(exc).__name__}). Untick Verify with Helios."
    err = (proc.stderr or "").strip()
    if "GLIBC_" in err or "error while loading shared libraries" in err or proc.returncode != 0:
        import re as _re

        glibc = _re.search(r"GLIBC_[0-9.]+", err)
        if glibc:
            first = f"it needs a newer system C library ({glibc.group(0)}) than this computer has"
        else:
            first = (err.splitlines()[0].rsplit(":", 1)[-1].strip() if err else f"exit code {proc.returncode}")[:160]
        return False, f"Helios is installed but cannot run on this computer: {first}. Untick Verify with Helios."
    return True, "installed"


class HeliosWaitCancelled(Exception):
    """The run stopped while Helios was still syncing (Helios keeps syncing for the next request)."""


class HeliosManager:
    """Lifecycle manager for a single local Helios subprocess."""

    def __init__(
        self,
        *,
        popen: Callable[..., Any] = subprocess.Popen,
        rpc_factory: Callable[[str], RpcClient] = lambda url: HttpRpcClient(url, timeout=2.0),
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        poll_interval: float = 0.25,
    ) -> None:
        self._popen = popen
        self._rpc_factory = rpc_factory
        self._clock = clock
        self._sleep = sleep
        self._poll_interval = poll_interval
        self._proc: Any = None
        self._execution_rpc: Optional[str] = None
        self._chain_id: Optional[int] = None
        self._consensus_rpc: Optional[str] = None
        self._port: Optional[int] = None
        self._rpc_url: Optional[str] = None
        # One start at a time: a request that arrives while Helios is still syncing (for example
        # during the start-up warm-up) waits for that sync instead of starting a second Helios.
        self._lock = threading.RLock()
        # The node a still-syncing Helios was started for: a later call for the same node resumes the
        # wait instead of restarting (a run stopped mid-sync leaves Helios syncing for the next one).
        self._starting: Optional[tuple[str, int, str, int]] = None

    @property
    def rpc_url(self) -> Optional[str]:
        return self._rpc_url

    def _start_stderr_drain(self) -> None:
        """Read Helios stderr in a thread so a full pipe cannot stall the child (RT2 T-H19)."""
        self._stderr_thread = None
        self._stderr_lines = collections.deque(maxlen=50)
        stderr = getattr(self._proc, "stderr", None)
        if stderr is None or not hasattr(stderr, "readline"):
            return
        lines = self._stderr_lines

        def _drain() -> None:
            try:
                while True:
                    line = stderr.readline()
                    # EOF is "" (text pipe) or b"" (bytes pipe); anything else that is not text ends it too.
                    if not isinstance(line, (str, bytes)) or not line:
                        return
                    if isinstance(line, bytes):
                        line = line.decode("utf-8", errors="replace")
                    lines.append(line.rstrip("\n"))
            except Exception:  # noqa: BLE001 - closed pipe at stop
                pass

        t = threading.Thread(target=_drain, name="helios-stderr", daemon=True)
        t.start()
        self._stderr_thread = t

    def _read_stderr_tail(self, secrets: tuple[str, ...], max_lines: int = 10) -> str:
        proc = self._proc
        if proc is None:
            return ""
        stderr = getattr(proc, "stderr", None)
        if stderr is None:
            return ""
        drain = getattr(self, "_stderr_thread", None)
        if drain is not None:
            # A reader thread keeps the pipe empty and holds the last lines.
            drain.join(timeout=1.0)
            text = "\n".join(self._stderr_lines)
        else:
            try:
                raw = stderr.read()
            except Exception:  # noqa: BLE001
                return ""
            if isinstance(raw, bytes):
                text = raw.decode("utf-8", errors="replace")
            else:
                text = str(raw or "")
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        tail = "\n".join(lines[-max_lines:])
        return _scrub(tail, secrets)

    def _caught_up(self, local_url: str) -> bool:
        """Ask the running Helios whether it is current (it reports syncing while it lags the chain)."""
        try:
            return self._rpc_factory(local_url).call("eth_syncing", []) is False
        except Exception:  # noqa: BLE001 - treated as not ready; the wait loop decides
            return False

    def is_ready_for(self, execution_rpc: str, chain_id: int) -> bool:
        """True when Helios is running for this node and chain and is caught up with the chain."""
        proc = self._proc
        return (
            proc is not None
            and proc.poll() is None
            and self._execution_rpc == execution_rpc
            and self._chain_id == chain_id
            and self._rpc_url is not None
            and self._caught_up(self._rpc_url)
        )

    def ensure_running(
        self,
        execution_rpc: str,
        chain_id: int,
        settings: Optional[HeliosSettings],
        *,
        secrets: tuple[str, ...] = (),
        cancelled: Optional[Callable[[], bool]] = None,
    ) -> str:
        """Start or reuse Helios for (execution_rpc, chain_id) and wait until synced.

        ``cancelled`` is polled while waiting; when it returns True the wait ends with
        HeliosWaitCancelled and Helios keeps syncing in the background for the next request.
        """
        with self._lock:
            return self._ensure_running_locked(
                execution_rpc, chain_id, settings, secrets=secrets, cancelled=cancelled
            )

    def _ensure_running_locked(
        self,
        execution_rpc: str,
        chain_id: int,
        settings: Optional[HeliosSettings],
        *,
        secrets: tuple[str, ...] = (),
        cancelled: Optional[Callable[[], bool]] = None,
    ) -> str:
        cfg = settings or HeliosSettings()
        consensus_rpc = cfg.consensus_rpc.get(chain_id)
        if not consensus_rpc:
            raise _err(
                "bad_settings",
                (
                    f"helios.consensus_rpc is not configured for chain_id {chain_id}; "
                    "configure it in app_settings.json or untick 'Verify with Helios'"
                ),
                chain_id=chain_id,
            )

        network = chain_id_to_helios_network(chain_id)
        local_url = f"http://127.0.0.1:{cfg.port}"

        if (
            self._proc is not None
            and self._proc.poll() is None
            and self._execution_rpc == execution_rpc
            and self._chain_id == chain_id
            and self._consensus_rpc == consensus_rpc
            and self._port == cfg.port
        ):
            if self._caught_up(local_url):
                return local_url
            # Running for this node but behind the chain ("out of sync"): wait for it to catch up.
            return self._wait_synced(cfg, chain_id, local_url, (execution_rpc, chain_id, consensus_rpc, cfg.port), secrets, cancelled)

        key = (execution_rpc, chain_id, consensus_rpc, cfg.port)
        if self._proc is not None and self._proc.poll() is None and self._starting == key:
            # Started earlier for this node and still syncing: keep waiting on it.
            return self._wait_synced(cfg, chain_id, local_url, key, secrets, cancelled)

        self.stop()

        checkpoint = cfg.checkpoint.get(chain_id)
        cmd = build_helios_command(
            binary="helios",
            network=network,
            execution_rpc=execution_rpc,
            consensus_rpc=consensus_rpc,
            rpc_bind_ip="127.0.0.1",
            rpc_port=cfg.port,
            checkpoint=checkpoint,
        )
        cmd = helios_launch_prefix(cfg) + cmd[1:]

        try:
            self._proc = self._popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
        except FileNotFoundError as exc:
            self._proc = None
            if cfg.engine == "wasm":
                raise _err(
                    "helios_not_installed",
                    "Node.js was not found, so Helios cannot start. Install Node.js 18 or newer, "
                    "or untick 'Verify with Helios'.",
                    binary=cfg.node,
                ) from exc
            raise _err(
                "helios_not_installed",
                (
                    f"Helios binary {cfg.binary!r} was not found. "
                    "Install Helios (https://github.com/a16z/helios) and ensure it is on PATH, "
                    "or untick 'Verify with Helios' to use the remote RPC directly."
                ),
                binary=cfg.binary,
            ) from exc
        except OSError as exc:
            self._proc = None
            raise _err(
                "helios_failed",
                f"Failed to start Helios: {_scrub(str(exc), secrets)}",
                binary=cfg.binary,
            ) from exc

        self._start_stderr_drain()
        self._starting = key
        return self._wait_synced(cfg, chain_id, local_url, key, secrets, cancelled)

    def _wait_synced(
        self,
        cfg: HeliosSettings,
        chain_id: int,
        local_url: str,
        key: tuple[str, int, str, int],
        secrets: tuple[str, ...],
        cancelled: Optional[Callable[[], bool]],
    ) -> str:
        execution_rpc, _cid, consensus_rpc, _port = key
        client = self._rpc_factory(local_url)
        deadline = self._clock() + cfg.sync_timeout_seconds
        while True:
            if cancelled is not None and cancelled():
                raise HeliosWaitCancelled()
            proc = self._proc
            if proc is None:
                raise HeliosWaitCancelled()
            rc = proc.poll()
            if rc is not None:
                tail = self._read_stderr_tail(secrets)
                self.stop()
                msg = f"Helios exited with code {rc}."
                if tail:
                    msg = f"{msg} Last stderr lines:\n{tail}"
                raise _err("helios_failed", msg, returncode=rc)

            try:
                raw_cid = client.call("eth_chainId", [])
                parsed_cid = _parse_chain_id(raw_cid)
                if parsed_cid == chain_id:
                    syncing = client.call("eth_syncing", [])
                    if syncing is False:
                        self._execution_rpc = execution_rpc
                        self._chain_id = chain_id
                        self._consensus_rpc = consensus_rpc
                        self._port = cfg.port
                        self._rpc_url = local_url
                        self._starting = None
                        return local_url
            except ModuleError:
                pass
            except Exception:  # noqa: BLE001
                pass

            if self._clock() >= deadline:
                self.stop()
                raise _err(
                    "helios_not_synced",
                    (
                        f"Helios did not finish syncing within {cfg.sync_timeout_seconds:g}s. "
                        "Try again, increase helios.sync_timeout_seconds, or untick "
                        "'Verify with Helios' to use the remote RPC directly."
                    ),
                    chain_id=chain_id,
                    timeout_seconds=cfg.sync_timeout_seconds,
                )
            self._sleep(self._poll_interval)

    def stop(self) -> None:
        """Stop any running Helios subprocess and clear cached state."""
        proc = self._proc
        self._proc = None
        self._starting = None
        self._execution_rpc = None
        self._chain_id = None
        self._consensus_rpc = None
        self._port = None
        self._rpc_url = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except Exception:  # noqa: BLE001
                    proc.kill()
                    try:
                        proc.wait(timeout=2)
                    except Exception:  # noqa: BLE001
                        pass
        finally:
            stderr = getattr(proc, "stderr", None)
            if stderr is not None:
                try:
                    stderr.close()
                except Exception:  # noqa: BLE001
                    pass
