"""python -m access_layer.app --settings examples/app_settings.json : run the browser-driven app loop."""
from __future__ import annotations

import argparse
import logging
import sys

from .. import screening
from ..bridge import BridgeServer, BridgeSession, DEFAULT_REQUEST_TIMEOUT_SECONDS
from ..core import HttpRpcClient, ModuleError
from .session import AppSession, _is_loopback_url, _scrub, load_settings


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="access_layer.app",
        description="Run the browser-driven access layer app loop.",
    )
    parser.add_argument("--settings", required=True, help="Path to app_settings.json")
    parser.add_argument(
        "--connect-timeout",
        type=float,
        default=300.0,
        help="Seconds to wait for initial wallet hello (default: 300)",
    )
    parser.add_argument(
        "--request-timeout",
        type=float,
        default=DEFAULT_REQUEST_TIMEOUT_SECONDS,
        help=f"Seconds to wait for each page question or signing request (default: {int(DEFAULT_REQUEST_TIMEOUT_SECONDS)})",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    screening.install_log_redaction_filter()
    parser = _build_parser()
    args = parser.parse_args(argv)
    secrets: tuple[str, ...] = ()
    session: AppSession | None = None
    try:
        settings = load_settings(args.settings)
        secrets = settings.all_secrets or tuple(s for s in (settings.api_key, settings.cloud_api_key) if s)
        from ..front import make_llm, plan, tag_request

        llm_clients = {
            opt.id: make_llm(
                opt.base_url,
                opt.model,
                opt.api_key,
                timeout=opt.timeout_seconds,
            )
            for opt in settings.model_options
        }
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
                )
                if settings.cloud_llm is not None
                else None
            )
        )
        rpc_clients = {opt.id: HttpRpcClient(opt.effective_url()) for opt in settings.rpc_options}
        rpc = rpc_clients.get(settings.rpc_default) or HttpRpcClient(settings.rpc)
        bridge = BridgeSession(
            BridgeServer(
                cloud_reader_available=cloud_llm is not None,
                rpc_options=[
                    {"id": o.id, "label": o.label, "kind": o.kind, "chain_id": o.chain_id}
                    for o in settings.rpc_options
                ],
                rpc_default=settings.rpc_default,
                model_options=[{"id": o.id, "label": o.label, "kind": o.kind} for o in settings.model_options],
                model_default=settings.model_default,
                cloud_model_default=settings.cloud_model_default,
                exchange_options=[
                    {"id": o.id, "label": o.label, "chain_id": o.chain_id}
                    for o in settings.exchange_options
                ],
                exchange_default=settings.exchange_default,
                ask_before_every_signing=settings.ask_before_every_signing,
            ),
            timeout=args.request_timeout,
        )
        session = AppSession(
            bridge=bridge,
            tagger=tag_request,
            planner=plan,
            llm=llm,
            rpc=rpc,
            address_book=settings.address_book,
            policy=settings.policy,
            cloud_llm=cloud_llm,
            cloud_threshold=settings.cloud_threshold,
            cloud_planner_ask=settings.cloud_planner_ask,
            allow_remote_extractor=settings.allow_remote_extractor,
            llm_is_local=_is_loopback_url(settings.llm.base_url),
            llm_url=settings.llm.base_url,
            cloud_llm_url=settings.cloud_llm.base_url if settings.cloud_llm is not None else None,
            rpc_url=settings.rpc,
            connect_timeout=args.connect_timeout,
            secret_values=secrets,
            injection_classifier=settings.injection_classifier,
            rpc_options=settings.rpc_options,
            rpc_default=settings.rpc_default,
            rpc_clients=rpc_clients,
            model_options=settings.model_options,
            model_default=settings.model_default,
            cloud_model_default=settings.cloud_model_default,
            llm_clients=llm_clients,
            exchange_options=settings.exchange_options,
            exchange_default=settings.exchange_default,
            helios=settings.helios,
            ask_before_every_signing=settings.ask_before_every_signing,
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
            session.stop()


if __name__ == "__main__":
    raise SystemExit(main())
