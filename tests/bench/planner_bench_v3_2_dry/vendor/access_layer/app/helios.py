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
import subprocess
import time
from typing import Any, Callable, Optional

from ..core import HttpRpcClient, ModuleError, RpcClient

MOD = "app"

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

    @property
    def rpc_url(self) -> Optional[str]:
        return self._rpc_url

    def _read_stderr_tail(self, secrets: tuple[str, ...], max_lines: int = 10) -> str:
        proc = self._proc
        if proc is None:
            return ""
        stderr = getattr(proc, "stderr", None)
        if stderr is None:
            return ""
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

    def ensure_running(
        self,
        execution_rpc: str,
        chain_id: int,
        settings: Optional[HeliosSettings],
        *,
        secrets: tuple[str, ...] = (),
    ) -> str:
        """Start or reuse Helios for (execution_rpc, chain_id) and wait until synced."""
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
            return local_url

        self.stop()

        checkpoint = cfg.checkpoint.get(chain_id)
        cmd = build_helios_command(
            binary=cfg.binary,
            network=network,
            execution_rpc=execution_rpc,
            consensus_rpc=consensus_rpc,
            rpc_bind_ip="127.0.0.1",
            rpc_port=cfg.port,
            checkpoint=checkpoint,
        )

        try:
            self._proc = self._popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
        except FileNotFoundError as exc:
            self._proc = None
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

        client = self._rpc_factory(local_url)
        deadline = self._clock() + cfg.sync_timeout_seconds
        while True:
            rc = self._proc.poll()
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
