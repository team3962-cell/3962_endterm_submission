"""python -m access_layer.app --settings examples/app_settings.json : run the browser-driven app loop."""
from __future__ import annotations

import argparse
import logging
from pathlib import Path
import sys

from .. import screening
from ..bridge import BridgeServer, BridgeSession, DEFAULT_REQUEST_TIMEOUT_SECONDS
from ..core import HttpRpcClient, ModuleError
from .settings_lock import SettingsLockGate
from .session import (
    AppSession,
    AppSettings,
    _is_loopback_url,
    _scrub,
    load_env_file,
    load_settings,
    make_llm_for_option,
    migrate_secrets_on_start,
)

# One settings file for Anvil, Sepolia and Mainnet; the page switches between them.
DEFAULT_SETTINGS = Path(__file__).resolve().parents[3] / "examples" / "app_settings.json"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="access_layer.app",
        description="Run the browser-driven access layer app loop.",
    )
    parser.add_argument(
        "--settings",
        default=str(DEFAULT_SETTINGS),
        help="Path to app_settings.json (default: source/examples/app_settings.json, which covers Anvil, Sepolia and Mainnet)",
    )
    parser.add_argument(
        "--connect-timeout",
        type=float,
        default=None,
        help="Deprecated and ignored (the bridge now stays on until stopped).",
    )
    parser.add_argument(
        "--request-timeout",
        type=float,
        default=DEFAULT_REQUEST_TIMEOUT_SECONDS,
        help=f"Seconds to wait for each page question or signing request (default: {int(DEFAULT_REQUEST_TIMEOUT_SECONDS)})",
    )
    parser.add_argument(
        "--reset-settings-vault",
        action="store_true",
        help="The encrypted settings vault is missing: start again from the plain template files (saved settings are lost).",
    )
    parser.add_argument(
        "--accept-older-settings-vault",
        action="store_true",
        help="Use a restored older copy of the settings vault instead of refusing it.",
    )
    return parser


def build_llm_clients(settings: AppSettings) -> dict:
    """One client per model option.

    A ``kind: "oa"`` option is left out. ``AppSession`` builds ``OaChatLlm`` for it on first use, so
    the ephemeral key is registered with the run's scrubbers.
    A plain ``make_llm`` client has no tickets and never redeems a key.
    """
    from ..front import make_llm  # noqa: F401  (kept for callers that patch it)

    clients: dict = {}
    for opt in settings.model_options:
        if opt.kind == "oa":
            continue
        clients[opt.id] = make_llm_for_option(opt)
    return clients


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    screening.install_log_redaction_filter()
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.connect_timeout is not None:
        logging.getLogger("access_layer.app").warning(
            "--connect-timeout is deprecated and ignored; the bridge stays on until stopped."
        )
    secrets: tuple[str, ...] = ()
    session: AppSession | None = None
    gate: SettingsLockGate | None = None
    bridge: BridgeSession | None = None
    try:
        settings_path = Path(args.settings).expanduser().resolve()
        env_path = (
            settings_path.parent.parent / ".env"
            if settings_path.parent.name == "examples"
            else settings_path.parent / ".env"
        )
        migrate_secrets_on_start(settings_path, env_path)
        loaded_env = load_env_file(env_path)
        if loaded_env:
            logging.getLogger("access_layer.app").info("Loaded from %s: %s", env_path, ", ".join(sorted(loaded_env)))
        # The settings, policy and address books are encrypted with the PIN (app/settings_vault.py), so
        # start with only the bridge and its PIN screen, and load the settings once the PIN opens them.
        bridge = BridgeSession(BridgeServer(pin_required=True), timeout=args.request_timeout)
        gate = SettingsLockGate(
            settings_path,
            env_path.parent / ".pin.key",
            reset_vault=args.reset_settings_vault,
            accept_older_vault=args.accept_older_settings_vault,
        )
        bridge.set_pin_handler(gate.apply_pin_auth)
        bridge.set_pin_configured(gate.pin_configured)
        bridge.start()
        print(f"Open the page: {bridge.page_url()}")
        print("Your settings are encrypted. Enter your PIN on the page to unlock them.")
        while not gate.wait_unlocked(0.5):
            pass
        gate.close()
        settings = load_settings(settings_path)
        secrets = settings.all_secrets or tuple(s for s in (settings.api_key, settings.cloud_api_key) if s)
        from ..front import default_temperature, make_llm, plan, tag_request

        llm_clients = build_llm_clients(settings)
        llm = llm_clients.get(settings.model_default) or make_llm(
            settings.llm.base_url,
            settings.llm.model,
            settings.api_key,
            timeout=settings.llm.timeout_seconds,
        )
        cloud_llm = (
            llm_clients.get(settings.cloud_model_default)
            if settings.cloud_model_default is not None
            else (
                make_llm(
                    settings.cloud_llm.base_url,
                    settings.cloud_llm.model,
                    settings.cloud_api_key,
                    timeout=settings.cloud_llm.timeout_seconds,
                    temperature=default_temperature(settings.cloud_llm.base_url, settings.cloud_llm.model),
                )
                if settings.cloud_llm is not None
                else None
            )
        )
        rpc_clients = {opt.id: HttpRpcClient(opt.effective_url()) for opt in settings.rpc_options}
        rpc = rpc_clients.get(settings.rpc_default) or HttpRpcClient(settings.rpc)
        # The bridge already runs (it carried the PIN screen); the session publishes its options to it.
        session = AppSession(
            bridge=bridge,
            tagger=tag_request,
            planner=plan,
            llm=llm,
            rpc=rpc,
            address_book=settings.address_book,
            address_books=settings.address_books,
            blocklist=settings.blocklist,
            policy=settings.policy,
            cloud_llm=cloud_llm,
            cloud_threshold=settings.cloud_threshold,
            cloud_planner_ask=settings.cloud_planner_ask,
            planner_mode=settings.planner_mode,
            receipt_source=settings.receipt_source,
            network=settings.network,
            allow_remote_extractor=settings.allow_remote_extractor,
            llm_is_local=_is_loopback_url(settings.llm.base_url),
            llm_url=settings.llm.base_url,
            cloud_llm_url=settings.cloud_llm.base_url if settings.cloud_llm is not None else None,
            rpc_url=settings.rpc,
            secret_values=secrets,
            rpc_options=settings.rpc_options,
            rpc_default=settings.rpc_default,
            rpc_clients=rpc_clients,
            model_options=settings.model_options,
            model_default=settings.model_default,
            cloud_model_default=settings.cloud_model_default,
            llm_clients=llm_clients,
            exchange_options=settings.exchange_options,
            exchange_default=settings.exchange_default,
            search_options=settings.search_options,
            search_default=settings.search_default,
            helios=settings.helios,
            ask_before_every_signing=settings.ask_before_every_signing,
            run_record_dir=settings.run_record_dir,
            settings_path=str(settings_path),
            env_path=str(env_path),
            page_defaults=settings.page_defaults,
        )
        session.start()
        session.run_forever()
        return 0
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 0
    except ModuleError as exc:
        msg = _scrub(exc.message, secrets)
        print(f"ERROR [{exc.module}] {exc.code}: {msg}", file=sys.stderr)
        return 1
    finally:
        if session is not None:
            session.stop()  # also stops the bridge and the PIN attempt record
        else:
            # Stopped before the app was built (Ctrl+C at the PIN screen, or settings that failed to
            # load): close what did start, so the attempt record is saved and the bridge port is freed.
            if gate is not None:
                gate.close()
            if bridge is not None:
                bridge.stop()


if __name__ == "__main__":
    raise SystemExit(main())
