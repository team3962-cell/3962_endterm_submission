"""python -m access_layer.runner : run a hand-written DAG end-to-end against local RPC + browser wallet."""
from __future__ import annotations

import argparse
import sys
import uuid

from ..bridge import BridgeServer, BridgeSubmitter
from ..core import HttpRpcClient, ModuleError
from ..core.rpc import DEFAULT_RPC_URL
from .run import load_inputs, run_flow, validate_local_rpc_url


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="access_layer.runner",
        description="Run a hand-written DAG against a local RPC node and browser wallet.",
    )
    parser.add_argument("--dag", required=True, help="Path to YAML DAG file")
    parser.add_argument("--dict", required=True, help="Path to JSON Dict file")
    parser.add_argument("--address-book", required=True, help="Path to JSON address book file")
    parser.add_argument("--policy", required=True, help="Path to JSON policy config file")
    parser.add_argument(
        "--attachments",
        default=None,
        help="Optional path to JSON attachments mapping file (e.g. {\"<doc_1>\": \"...\"})",
    )
    parser.add_argument("--rpc", default=DEFAULT_RPC_URL, help=f"Loopback RPC URL (default: {DEFAULT_RPC_URL})")
    parser.add_argument(
        "--connect-timeout",
        type=float,
        default=300.0,
        help="Seconds to wait for wallet hello (default: 300)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        inputs = load_inputs(
            args.dag,
            args.dict,
            args.address_book,
            args.policy,
            attachments_path=args.attachments,
        )
        rpc_url = validate_local_rpc_url(args.rpc)
        rpc = HttpRpcClient(rpc_url)
        run_id = f"run-{uuid.uuid4().hex[:12]}"
        server = BridgeServer()
        bridge = BridgeSubmitter(server, run_id=run_id)
        result = run_flow(
            inputs.nodes,
            inputs.dict_entries,
            inputs.address_book,
            inputs.policy,
            rpc=rpc,
            bridge=bridge,
            attachments=inputs.attachments,
            read_line=input,
            write_line=print,
            connect_timeout=args.connect_timeout,
            run_id=run_id,
        )
        return result.exit_code
    except ModuleError as exc:
        print(f"ERROR [{exc.module}] {exc.code}: {exc.message}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
