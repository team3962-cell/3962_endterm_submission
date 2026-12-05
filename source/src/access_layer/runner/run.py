"""Developer CLI runner logic for one end-to-end DAG execution over the local bridge.

Purpose:
    Load DAG, Dict, address-book, and policy files; verify a loopback JSON-RPC node;
    connect to the browser wallet page via BridgeSubmitter/BridgeServer; execute
    the DAG with terminal approval and ask_user prompts; print per-node results and
    a final summary table; and always forget the run and stop the bridge on exit.

Inputs / Outputs:
    - load_inputs(dag_path, dict_path, address_book_path, policy_path, attachments_path=None) -> LoadedInputs
    - validate_local_rpc_url(url) -> str
    - check_rpc_chain_id(rpc) -> int
    - run_flow(nodes, dict_entries, address_book, policy, *, rpc, bridge, ...) -> RunnerResult

Failure codes (ModuleError with module="runner"):
    - bad_input_file: missing, unreadable, malformed, or schema-invalid input file.
    - rpc_not_local: RPC URL is not an http/https loopback URL (127.0.0.1, localhost, [::1]).
    - rpc_unreachable: eth_chainId failed or returned an invalid chain ID.
    - wallet_not_connected: wallet page did not send a valid hello before connect_timeout.
    - chain_mismatch: wallet chain ID does not match RPC chain ID.
    - bad_config: invalid runner configuration (e.g. connect_timeout <= 0 or mismatched run_id).
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from ..core import file_overlay
import uuid

from pydantic import ValidationError

from ..core import ModuleError, PolicyConfig, RpcClient, SignRequest, ToolContext, default_token_list
from ..core.abi import check_address
from ..dag import DictEntry, Node, RunReport, parse_call, parse_dag, run_dag

MOD = "runner"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_DICT_ALLOWED_KEYS = frozenset({"placeholder", "value", "origins", "origin"})
_SIGN_TOOLS = frozenset(
    {
        "approve",
        "approve_permit2",
        "permit",
        "permit2_transferfrom",
        "revoke_allowance",
        "send",
        "set_permit2_allowance",
        "sign_permit2_permit",
        "swap",
        "swap_and_send",
        "transferfrom",
    }
)


@dataclass(frozen=True)
class LoadedInputs:
    """Validated inputs loaded from the runner files."""

    nodes: list[Node]
    dict_entries: list[DictEntry]
    address_book: dict[str, str]
    policy: PolicyConfig
    attachments: dict[str, str] = field(default_factory=dict, repr=False)


@dataclass
class RunnerResult:
    """Outcome of a single runner execution."""

    exit_code: int
    report: RunReport
    chain_id: int
    account: str


def _err(code: str, message: str, **details: Any) -> ModuleError:
    return ModuleError(MOD, code, message, details)


def _read_text(path: str | Path) -> str:
    p = Path(path)
    try:
        # Settings files come from the encrypted vault once it is open (core/file_overlay.py).
        return file_overlay.read_text(p)
    except (OSError, UnicodeError) as exc:
        raise _err("bad_input_file", f"cannot read file {p}: {exc}", file=str(p)) from exc


def _read_json(path: str | Path) -> Any:
    text = _read_text(path)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise _err("bad_input_file", f"invalid JSON in {path}: {exc}", file=str(path)) from exc


def load_dag_file(path: str | Path) -> list[Node]:
    """Load and parse a YAML DAG file using access_layer.dag.parse_dag."""
    text = _read_text(path)
    try:
        return parse_dag(text)
    except ModuleError as exc:
        raise _err(
            "bad_input_file",
            f"invalid DAG file {path}: {exc.message}",
            file=str(path),
            cause=exc.to_dict(),
        ) from exc


def load_dict_file(path: str | Path) -> list[DictEntry]:
    """Load a JSON list of DictEntry records ({placeholder, value, origins})."""
    data = _read_json(path)
    if not isinstance(data, list):
        raise _err("bad_input_file", f"dict file {path} must contain a JSON array", file=str(path))
    entries: list[DictEntry] = []
    seen: set[str] = set()
    for idx, item in enumerate(data):
        if not isinstance(item, dict):
            raise _err("bad_input_file", f"dict entry {idx} in {path} must be an object", file=str(path), index=idx)
        extra = set(item) - _DICT_ALLOWED_KEYS
        if extra:
            raise _err(
                "bad_input_file",
                f"dict entry {idx} in {path} has unknown keys {sorted(extra)}",
                file=str(path),
                index=idx,
            )
        if "placeholder" not in item or "value" not in item or ("origins" not in item and "origin" not in item):
            raise _err(
                "bad_input_file",
                f"dict entry {idx} in {path} must include 'placeholder', 'value', and 'origins'",
                file=str(path),
                index=idx,
            )
        if not isinstance(item["placeholder"], str) or not item["placeholder"].strip():
            raise _err(
                "bad_input_file",
                f"dict entry {idx} in {path} has invalid placeholder",
                file=str(path),
                index=idx,
            )
        if item["placeholder"] in seen:
            raise _err(
                "bad_input_file",
                f"duplicate placeholder {item['placeholder']!r} in {path}",
                file=str(path),
                index=idx,
            )
        seen.add(item["placeholder"])
        try:
            entries.append(DictEntry.model_validate(item))
        except (ModuleError, ValidationError, TypeError, ValueError) as exc:
            raise _err(
                "bad_input_file",
                f"invalid dict entry {idx} in {path}: {exc}",
                file=str(path),
                index=idx,
            ) from exc
    return entries


def load_address_book_file(path: str | Path) -> dict[str, str]:
    """Load a JSON object mapping contact name -> 0x address."""
    data = _read_json(path)
    if not isinstance(data, dict):
        raise _err("bad_input_file", f"address book file {path} must be a JSON object", file=str(path))
    book: dict[str, str] = {}
    seen_lower: set[str] = set()
    for raw_name, raw_addr in data.items():
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise _err("bad_input_file", f"invalid address book name {raw_name!r} in {path}", file=str(path))
        norm = raw_name.strip().lower()
        if norm in seen_lower:
            raise _err(
                "bad_input_file",
                f"duplicate case-insensitive contact {raw_name!r} in {path}",
                file=str(path),
            )
        seen_lower.add(norm)
        if not isinstance(raw_addr, str):
            raise _err(
                "bad_input_file",
                f"address for {raw_name!r} in {path} must be a string",
                file=str(path),
            )
        try:
            checked = check_address(raw_addr, f"address book entry {raw_name!r}")
        except ModuleError as exc:
            raise _err("bad_input_file", f"invalid address in {path}: {exc.message}", file=str(path)) from exc
        book[raw_name] = checked
    return book


def load_policy_file(path: str | Path) -> PolicyConfig:
    """Load and validate a JSON PolicyConfig file, rejecting unknown fields."""
    data = _read_json(path)
    if not isinstance(data, dict):
        raise _err("bad_input_file", f"policy file {path} must be a JSON object", file=str(path))
    extra = set(data) - set(PolicyConfig.model_fields)
    if extra:
        raise _err(
            "bad_input_file",
            f"unknown policy fields in {path}: {sorted(extra)}",
            file=str(path),
            unknown_fields=sorted(extra),
        )
    try:
        return PolicyConfig.model_validate(data)
    except (ModuleError, ValidationError, TypeError, ValueError) as exc:
        raise _err("bad_input_file", f"invalid policy file {path}: {exc}", file=str(path)) from exc


def load_attachments_file(path: str | Path) -> dict[str, str]:
    """Load and validate a JSON attachments file mapping placeholder ids to text."""
    data = _read_json(path)
    if not isinstance(data, dict):
        raise _err("bad_input_file", f"attachments file {path} must be a JSON object", file=str(path))
    attachments: dict[str, str] = {}
    for key, val in data.items():
        if not isinstance(key, str) or not key.strip():
            raise _err("bad_input_file", f"attachment key in {path} must be a non-empty string", file=str(path))
        if not isinstance(val, str):
            raise _err(
                "bad_input_file",
                f"attachment value for {key!r} in {path} must be a string",
                file=str(path),
            )
        attachments[key] = val
    return attachments


def load_inputs(
    dag_path: str | Path,
    dict_path: str | Path,
    address_book_path: str | Path,
    policy_path: str | Path,
    attachments_path: Optional[str | Path] = None,
) -> LoadedInputs:
    """Load and validate the runner input files (with optional attachments JSON)."""
    return LoadedInputs(
        nodes=load_dag_file(dag_path),
        dict_entries=load_dict_file(dict_path),
        address_book=load_address_book_file(address_book_path),
        policy=load_policy_file(policy_path),
        attachments=load_attachments_file(attachments_path) if attachments_path is not None else {},
    )


def validate_local_rpc_url(url: str) -> str:
    """Require an http/https RPC URL pointing at 127.0.0.1, localhost, or [::1]."""
    if not isinstance(url, str) or not url.strip() or any(ch.isspace() for ch in url):
        raise _err("rpc_not_local", f"RPC URL must be a loopback URL, got {url!r}", url=url)
    parsed = urlsplit(url)
    try:
        _ = parsed.port
    except ValueError as exc:
        raise _err("rpc_not_local", f"invalid RPC port in {url!r}: {exc}", url=url) from exc
    host = (parsed.hostname or "").lower()
    if (
        parsed.scheme.lower() not in ("http", "https")
        or parsed.username is not None
        or parsed.password is not None
        or host not in _LOOPBACK_HOSTS
    ):
        raise _err(
            "rpc_not_local",
            f"RPC URL must target 127.0.0.1, localhost, or [::1], got {url!r}",
            url=url,
        )
    return url


def check_rpc_chain_id(rpc: RpcClient) -> int:
    """Query eth_chainId from rpc and return the positive integer chain ID."""
    try:
        raw = rpc.call("eth_chainId", [])
    except Exception as exc:
        raise _err("rpc_unreachable", f"RPC eth_chainId failed: {exc}") from exc

    if isinstance(raw, bool) or raw is None:
        raise _err("rpc_unreachable", f"RPC eth_chainId returned invalid value {raw!r}")
    if isinstance(raw, int):
        cid = raw
    elif isinstance(raw, str):
        s = raw.strip()
        if not s.startswith(("0x", "0X")):
            raise _err("rpc_unreachable", f"RPC eth_chainId returned non-hex string {raw!r}")
        try:
            cid = int(s, 16)
        except ValueError as exc:
            raise _err("rpc_unreachable", f"RPC eth_chainId returned invalid hex {raw!r}") from exc
    else:
        raise _err("rpc_unreachable", f"RPC eth_chainId returned unsupported type {type(raw).__name__}")

    if cid <= 0:
        raise _err("rpc_unreachable", f"RPC eth_chainId returned non-positive chain ID {cid}")
    return cid


def _get_page_url(bridge: Any) -> str:
    if hasattr(bridge, "page_url") and callable(bridge.page_url):
        return str(bridge.page_url())
    server = getattr(bridge, "server", None)
    if server is not None and hasattr(server, "page_url") and callable(server.page_url):
        return str(server.page_url())
    return ""


def _forget_run(bridge: Any, run_id: str) -> None:
    if hasattr(bridge, "forget_run") and callable(bridge.forget_run):
        bridge.forget_run(run_id)
        return
    server = getattr(bridge, "server", None)
    if server is not None and hasattr(server, "forget_run") and callable(server.forget_run):
        server.forget_run(run_id)


def _node_tools(nodes: list[Node]) -> dict[str, str]:
    tools: dict[str, str] = {}
    for node in nodes:
        try:
            tools[node.id] = parse_call(node.call).tool
        except ModuleError:
            tools[node.id] = node.type
    return tools


def _map_errors_by_step(report: RunReport) -> dict[str, dict[str, Any]]:
    by_step: dict[str, dict[str, Any]] = {}
    unassigned: list[dict[str, Any]] = []
    for err in report.errors:
        nid = err.get("details", {}).get("node_id") if isinstance(err.get("details"), dict) else None
        if isinstance(nid, str) and nid:
            by_step[nid] = err
        else:
            unassigned.append(err)
    if unassigned:
        failed_steps = [
            sid for sid in report.order if report.status.get(sid) in ("failed", "denied") and sid not in by_step
        ]
        for err, sid in zip(unassigned, failed_steps):
            by_step[sid] = err
    return by_step


def _format_step_line(
    step_id: str,
    tool_name: str,
    report: RunReport,
    errors_by_step: dict[str, dict[str, Any]],
    submitted_requests: dict[str, SignRequest],
    submitted_receipts: dict[str, dict[str, Any]],
) -> tuple[str, str]:
    status = report.status.get(step_id, "unknown")
    err = errors_by_step.get(step_id)
    if err is not None:
        detail = f"error={err['module']}.{err['code']}: {err['message']}"
    elif status == "stray":
        detail = "output=-"
    elif step_id in report.outputs:
        suffix = (
            " (expired)"
            if tool_name == "get_permit2_allowance"
            and report.output_meta.get(step_id, {}).get("expired") is True
            else ""
        )
        detail = f"output={report.outputs[step_id]!r}{suffix}"
    else:
        detail = "output=-"

    is_signing = (
        step_id in submitted_requests
        or step_id in report.summaries
        or tool_name in _SIGN_TOOLS
        or step_id.endswith(".approve")
    )
    if is_signing:
        receipt = report.outputs.get(step_id) or submitted_receipts.get(step_id)
        tx_hash = receipt.get("hash") if isinstance(receipt, dict) else None
        sr = submitted_requests.get(step_id)
        if step_id not in submitted_receipts:
            receipt_check = "not_run"
        elif sr is not None and sr.kind != "transaction":
            receipt_check = "skipped (typed_data)"
        elif not isinstance(receipt, dict) or receipt.get("status") != "success":
            receipt_check = "not_run"
        elif status == "ok":
            receipt_check = "verified"
        elif err is not None:
            receipt_check = f"failed ({err['module']}.{err['code']}: {err['message']})"
        else:
            receipt_check = "failed"
        detail = f"{detail} | tx_hash={tx_hash or '-'} | receipt_check={receipt_check}"

    auto_tag = " [auto-approved]" if step_id in report.auto_approved else ""
    return f"{step_id} | {tool_name} | {status}{auto_tag} | {detail}", detail


def _print_report(
    nodes: list[Node],
    report: RunReport,
    submitted_requests: dict[str, SignRequest],
    submitted_receipts: dict[str, dict[str, Any]],
    write_line: Callable[[str], None],
) -> None:
    tool_by_id = _node_tools(nodes)
    errors_by_step = _map_errors_by_step(report)
    ordered_steps = list(report.order) + [sid for sid in report.status if sid not in report.order]

    write_line("--- Node Results ---")
    for sid in ordered_steps:
        tname = "approve" if sid.endswith(".approve") else tool_by_id.get(sid, "?")
        line, _ = _format_step_line(sid, tname, report, errors_by_step, submitted_requests, submitted_receipts)
        write_line(line)

    write_line(f"=== Run Summary (run_id={report.run_id}) ===")
    write_line("ID | Tool | Status | Detail")
    write_line("---+------+--------+-------")
    for sid in report.status:
        tname = "approve" if sid.endswith(".approve") else tool_by_id.get(sid, "?")
        status = report.status[sid]
        _, detail = _format_step_line(sid, tname, report, errors_by_step, submitted_requests, submitted_receipts)
        write_line(f"{sid} | {tname} | {status} | {detail}")


def run_flow(
    nodes: list[Node],
    dict_entries: list[DictEntry],
    address_book: dict[str, str],
    policy: PolicyConfig,
    *,
    rpc: RpcClient,
    bridge: Any,
    attachments: Optional[dict[str, str]] = None,
    extract: Optional[Callable[[str, str, str], str]] = None,
    read_line: Optional[Callable[[], str]] = None,
    write_line: Optional[Callable[[str], None]] = None,
    connect_timeout: float = 300.0,
    run_id: Optional[str] = None,
) -> RunnerResult:
    """Run one validated DAG end-to-end against rpc and bridge with terminal prompts."""
    read_fn = read_line if read_line is not None else input
    write_fn = write_line if write_line is not None else print

    if isinstance(connect_timeout, bool) or not isinstance(connect_timeout, (int, float)):
        raise _err("bad_config", f"connect_timeout must be a positive number, got {connect_timeout!r}")
    if not math.isfinite(connect_timeout) or connect_timeout <= 0:
        raise _err("bad_config", f"connect_timeout must be > 0, got {connect_timeout!r}")

    bridge_run_id = getattr(bridge, "run_id", None)
    if run_id is not None:
        if not isinstance(run_id, str) or not run_id.strip():
            raise _err("bad_config", "run_id must be a non-empty string")
        if isinstance(bridge_run_id, str) and bridge_run_id and bridge_run_id != run_id:
            raise _err(
                "bad_config",
                f"run_id {run_id!r} does not match bridge.run_id {bridge_run_id!r}",
            )
        effective_run_id = run_id
    elif isinstance(bridge_run_id, str) and bridge_run_id.strip():
        effective_run_id = bridge_run_id
    else:
        effective_run_id = f"run-{uuid.uuid4().hex[:12]}"

    rpc_chain_id = check_rpc_chain_id(rpc)
    write_fn(f"Connected to RPC (chain_id={rpc_chain_id}).")

    submitted_requests: dict[str, SignRequest] = {}
    submitted_receipts: dict[str, dict[str, Any]] = {}

    def _ask_user(question: str) -> str:
        write_fn(f"[ask_user] {question}")
        write_fn("Answer (yes/no):")
        try:
            ans = read_fn()
        except EOFError:
            return ""
        return ans.strip() if isinstance(ans, str) else ""

    def _choose(name: str, candidates: list[tuple[str, str]]) -> Optional[str]:
        write_fn(f"[choose] Contact {name!r} has {len(candidates)} matches:")
        for idx, (label, addr) in enumerate(candidates, 1):
            write_fn(f"  {idx}. {label} ({addr})")
        write_fn("Enter contact name or address (blank to cancel):")
        try:
            ans = read_fn()
        except EOFError:
            return None
        if not isinstance(ans, str) or not ans.strip():
            return None
        choice = ans.strip()
        if choice.isdigit():
            pos = int(choice)
            if 1 <= pos <= len(candidates):
                return candidates[pos - 1][0]
        return choice

    def _approve(node: Node, summary: dict[str, Any], sign_request: SignRequest) -> bool:
        write_fn(f"--- Approval required ({node.id}) ---")
        write_fn(str(summary.get("title", "")))
        for line in summary.get("lines", []):
            write_fn(f"  {line}")
        sources = summary.get("sources") or {}
        if sources:
            write_fn("Sources:")
            for arg_name, src_label in sources.items():
                write_fn(f"  {arg_name}: {src_label}")
        authorises = summary.get("authorises")
        if authorises:
            write_fn(f"Authorises: {authorises}")
        write_fn("Approve? [y/N]")
        try:
            ans = read_fn()
        except (EOFError, KeyboardInterrupt):
            write_fn("Denied.")
            return False
        approved = isinstance(ans, str) and ans.strip().lower() in ("y", "yes")
        write_fn("Approved." if approved else "Denied.")
        return approved

    def _submit(step_id: str, sign_request: SignRequest) -> dict[str, Any]:
        submitted_requests[step_id] = sign_request
        summary_meta = sign_request.display.get("summary")
        if isinstance(summary_meta, dict) and summary_meta.get("auto_approved") is True:
            write_fn(f"[{step_id}] Auto-approved by session policy: {summary_meta.get('title', '')}")
        receipt = bridge.submit(step_id, sign_request)
        if isinstance(receipt, dict):
            submitted_receipts[step_id] = receipt
        return receipt

    try:
        bridge.start()
        url = _get_page_url(bridge)
        write_fn(f"Open wallet bridge page: {url}")
        write_fn("Start the page with `npm run dev` in source/web/ and open that URL.")
        write_fn(f"Waiting up to {connect_timeout:g}s for wallet hello...")
        try:
            account = bridge.wait_connected(timeout=connect_timeout)
        except ModuleError as exc:
            if exc.module == "bridge" and exc.code == "not_connected":
                raise _err(
                    "wallet_not_connected",
                    f"wallet page did not connect within {connect_timeout:g}s",
                    timeout=connect_timeout,
                ) from exc
            raise
        if not isinstance(account, str) or not account.strip():
            raise _err("wallet_not_connected", "wallet connected without an account")
        try:
            account = check_address(account, "wallet account")
        except ModuleError as exc:
            raise _err("wallet_not_connected", f"invalid wallet account: {exc.message}", account=account) from exc

        wallet_chain_id = getattr(bridge, "chain_id", None)
        if wallet_chain_id is None or wallet_chain_id != rpc_chain_id:
            raise _err(
                "chain_mismatch",
                f"wallet chain_id {wallet_chain_id!r} does not match RPC chain_id {rpc_chain_id}",
                wallet_chain_id=wallet_chain_id,
                rpc_chain_id=rpc_chain_id,
            )
        write_fn(f"Wallet connected: {account} (chain_id={wallet_chain_id})")

        ctx = ToolContext(
            rpc=rpc,
            chain_id=rpc_chain_id,
            account=account,
            tokens=default_token_list(),
            address_book=address_book,
            ask_user=_ask_user,
            run_id=effective_run_id,
            policy=policy,
            attachments=dict(attachments or {}),
            extract=extract,
        )
        report = run_dag(
            nodes,
            dict_entries,
            ctx,
            approve=_approve,
            submit=_submit,
            choose=_choose,
        )
    finally:
        try:
            _forget_run(bridge, effective_run_id)
        finally:
            bridge.stop()

    _print_report(nodes, report, submitted_requests, submitted_receipts, write_fn)
    has_failure = (
        report.cancelled
        or bool(report.errors)
        or any(st in ("failed", "denied") for st in report.status.values())
    )
    return RunnerResult(
        exit_code=1 if has_failure else 0,
        report=report,
        chain_id=rpc_chain_id,
        account=account,
    )
