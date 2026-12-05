"""Fresh start: forget the keys and the PIN this computer keeps for Kibo, so the next start is a first start.

    python -m access_layer.app.fresh_start              # show what would go, then ask "yes"
    python -m access_layer.app.fresh_start --yes        # no question
    python -m access_layer.app.fresh_start --dry-run    # only show
    python -m access_layer.app.fresh_start --forget-tickets   # also the OA chat tickets (they are then lost)

What it removes from the OS keystore (service "access-layer"):
    - model and search API keys (ACCESS_LAYER_*_API_KEY, TAVILY_API_KEY, ANKR/DRPC keys, and every
      api_key_env the settings file names);
    - the PIN hash, the wrong-PIN record key and its count mirror (including the per-folder key);
    - the settings vault's device key, its "made in this folder" marker and its version counter;
    - the same entries under their names from before the SAYit -> Kibo rename (SAYIT_*).
Files: the settings vault is renamed (kept as a backup, though without its key it no longer opens), and
the wrong-PIN record, .pin.key, a half-written vault (.new) and API key lines in .env are removed.

Kept unless --forget-tickets: the OA chat tickets and the key their file is encrypted with. Tickets are paid
for; without that key the tickets file cannot be read, so they would be lost.

Nothing is printed of any value: only names, and whether each one exists.
The backend must be stopped first (it would write the PIN record and the vault back).
The device key and the PIN are one per computer: other Kibo folders on this computer lose them too.
"""
from __future__ import annotations

import argparse
import json
import socket
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

from . import secrets_store
from .pin_attempts import ATTEMPTS_FILENAME, ATTEMPTS_KEY_NAME, ATTEMPTS_MIRROR_NAME, _folder_key_name
from .settings_vault import (
    DEVICE_KEY_NAME,
    GEN_KEY_PREFIX,
    MADE_KEY_PREFIX,
    _folder_tag,
    _staged_path,
    vault_path_for,
)

BRIDGE_PORT = 8765
_ENV_KEY_NAMES_EXTRA = ("ANKR_API_KEY", "DRPC_API_KEY")
_NEW_PREFIX = "KIBO_"
_OLD_PREFIX = "SAYIT_"


@dataclass
class Plan:
    keystore: list[str] = field(default_factory=list)  # entry names that exist now
    delete_files: list[Path] = field(default_factory=list)
    rename_files: list[tuple[Path, Path]] = field(default_factory=list)
    env_file: Optional[Path] = None
    env_names: list[str] = field(default_factory=list)  # lines to drop from .env
    keystore_available: bool = True

    def empty(self) -> bool:
        return not (self.keystore or self.delete_files or self.rename_files or self.env_names)


def default_settings_path() -> Path:
    return Path(__file__).resolve().parents[3] / "examples" / "app_settings.json"


def env_path_for(settings_path: Path) -> Path:
    """The same rule as app/__main__.py: settings in an 'examples' folder keep .env in its parent."""
    parent = settings_path.parent
    return (parent.parent if parent.name == "examples" else parent) / ".env"


def settings_key_names(settings_path: Path) -> set[str]:
    """Every api_key_env the plain settings file names (best effort: an unreadable file adds none)."""
    names: set[str] = set()
    try:
        data = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return names

    def walk(node: object) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if k == "api_key_env" and isinstance(v, str) and v.strip():
                    names.add(v.strip())
                else:
                    walk(v)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(data)
    return names


def _with_old_names(names: Iterable[str]) -> list[str]:
    out: list[str] = []
    for n in names:
        out.append(n)
        if n.startswith(_NEW_PREFIX):
            out.append(_OLD_PREFIX + n[len(_NEW_PREFIX):])
    return out


def _raw_get(name: str) -> Optional[str]:
    """Read one entry by its exact name (no old-name fallback), or None."""
    import keyring

    try:
        val = keyring.get_password(secrets_store.SERVICE_NAME, name)
    except Exception:  # noqa: BLE001
        return None
    return val if isinstance(val, str) and val else None


def build_plan(settings_path: Path, *, forget_tickets: bool = False) -> Plan:
    settings_path = Path(settings_path).expanduser().resolve()
    vault = vault_path_for(settings_path)
    env_path = env_path_for(settings_path)
    record = env_path.parent / ATTEMPTS_FILENAME
    plan = Plan(keystore_available=secrets_store.available())

    api_names = set(secrets_store.KNOWN_API_KEY_ENVS) | set(_ENV_KEY_NAMES_EXTRA) | settings_key_names(settings_path)
    pin_names = [secrets_store.PIN_SECRET_NAME, ATTEMPTS_KEY_NAME, ATTEMPTS_MIRROR_NAME, _folder_key_name(record)]
    vault_names = [DEVICE_KEY_NAME, MADE_KEY_PREFIX + _folder_tag(vault)]
    candidates = sorted(api_names) + _with_old_names(pin_names + vault_names)
    if forget_tickets:
        candidates += [secrets_store.TICKETS_FILE_KEY_NAME, secrets_store.LEGACY_TICKETS_FILE_KEY_NAME]

    if plan.keystore_available:
        # The "made" marker holds the vault id, which names the vault's version counter.
        for made in (MADE_KEY_PREFIX + _folder_tag(vault), _OLD_PREFIX + MADE_KEY_PREFIX[len(_NEW_PREFIX):] + _folder_tag(vault)):
            vid = _raw_get(made)
            if vid:
                prefix = GEN_KEY_PREFIX if made.startswith(_NEW_PREFIX) else _OLD_PREFIX + GEN_KEY_PREFIX[len(_NEW_PREFIX):]
                candidates.append(prefix + vid.strip())
        seen: set[str] = set()
        for name in candidates:
            if name not in seen and _raw_get(name) is not None:
                plan.keystore.append(name)
            seen.add(name)

    stamp = time.strftime("%Y%m%d-%H%M%S")
    if vault.is_file():
        plan.rename_files.append((vault, vault.with_name(f"{vault.name}.before-fresh-start-{stamp}")))
    for p in (_staged_path(vault), record, env_path.parent / ".pin.key"):
        if p.is_file():
            plan.delete_files.append(p)

    env_drop = set(api_names) | {secrets_store.PIN_SECRET_NAME}
    if forget_tickets:
        env_drop |= {"OA_TICKETS_FILE", "ZKAPI_TICKETS_FILE"}
    if env_path.is_file():
        present = []
        for line in env_path.read_text(encoding="utf-8").splitlines():
            key = line.split("=", 1)[0].strip().removeprefix("export ").strip() if "=" in line else ""
            if key in env_drop and key not in present:
                present.append(key)
        if present:
            plan.env_file, plan.env_names = env_path, present

    if forget_tickets:
        tickets = _tickets_file(env_path)
        if tickets is not None and tickets.is_file():
            plan.rename_files.append((tickets, tickets.with_name(f"{tickets.name}.before-fresh-start-{stamp}")))
    return plan


def _tickets_file(env_path: Path) -> Optional[Path]:
    if not env_path.is_file():
        return None
    for line in env_path.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith(("OA_TICKETS_FILE=", "ZKAPI_TICKETS_FILE=")):
            raw = line.split("=", 1)[1].strip().strip('"').strip("'")
            return Path(raw).expanduser() if raw else None
    return None


def apply_plan(plan: Plan) -> list[str]:
    """Carry out the plan; return the problems (empty when everything went)."""
    import keyring

    problems: list[str] = []
    for name in plan.keystore:
        try:
            keyring.delete_password(secrets_store.SERVICE_NAME, name)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"keystore entry {name}: {type(exc).__name__}")
    for src, dst in plan.rename_files:
        try:
            src.rename(dst)
        except OSError as exc:
            problems.append(f"{src.name}: {exc.strerror or exc}")
    for p in plan.delete_files:
        try:
            p.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            problems.append(f"{p.name}: {exc.strerror or exc}")
    if plan.env_file is not None and plan.env_names:
        try:
            lines = plan.env_file.read_text(encoding="utf-8").splitlines(keepends=True)
            keep = [
                ln for ln in lines
                if not ("=" in ln and ln.split("=", 1)[0].strip().removeprefix("export ").strip() in plan.env_names)
            ]
            plan.env_file.write_text("".join(keep), encoding="utf-8")
        except OSError as exc:
            problems.append(f"{plan.env_file.name}: {exc.strerror or exc}")
    return problems


def backend_running(port: int = BRIDGE_PORT) -> bool:
    """True when something already listens on the bridge port (checked by binding it, no connection made)."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.bind(("127.0.0.1", port))
    except OSError:
        return True
    finally:
        probe.close()
    return False


def _describe(plan: Plan) -> str:
    out = []
    if not plan.keystore_available:
        out.append("No system keystore here: only files are cleared.")
    if plan.keystore:
        out.append("Keystore entries to delete (service 'access-layer'):")
        out += [f"  - {n}" for n in plan.keystore]
    for src, dst in plan.rename_files:
        out.append(f"Rename {src} -> {dst.name}")
    for p in plan.delete_files:
        out.append(f"Delete {p}")
    if plan.env_names:
        out.append(f"Remove from {plan.env_file}: {', '.join(plan.env_names)}")
    return "\n".join(out)


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m access_layer.app.fresh_start",
        description="Forget Kibo's stored keys and PIN on this computer, so the next start is a first start.",
    )
    ap.add_argument("--settings", default=str(default_settings_path()), help="path to app_settings.json")
    ap.add_argument("--yes", action="store_true", help="do it without asking")
    ap.add_argument("--dry-run", action="store_true", help="only show what would be removed")
    ap.add_argument("--forget-tickets", action="store_true",
                    help="also forget the OA chat tickets (paid for: they are lost)")
    args = ap.parse_args(argv)

    if backend_running() and not args.dry_run:
        print(f"The Kibo backend is running (port {BRIDGE_PORT}). Stop it first, then run this again.")
        return 2
    plan = build_plan(Path(args.settings), forget_tickets=args.forget_tickets)
    if plan.empty():
        print("Nothing to remove: this computer has no stored Kibo keys or PIN for these settings.")
        return 0
    print(_describe(plan))
    if not args.forget_tickets:
        print("Kept: your OA chat tickets and the key that unlocks them (use --forget-tickets to drop them too).")
    print("Note: the PIN and the vault key are shared by every Kibo folder on this computer.")
    if args.dry_run:
        return 0
    if not args.yes:
        answer = input("Type 'yes' to remove these: ").strip().lower()
        if answer != "yes":
            print("Nothing changed.")
            return 1
    problems = apply_plan(plan)
    if problems:
        print("Done, except:")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("Done. Start Kibo as usual: it will ask you to set a new pincode.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
