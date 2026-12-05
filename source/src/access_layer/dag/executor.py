"""DAG executor (addendum 7.1, 7.2, 7.6).

Purpose:
    Execute statically validated DAGs with pre-flight contact resolution, provenance/trust
    tracking, allowance auto-approval insertion, spending caps, balance pre-checks,
    template summaries, session auto-approval, on-chain receipt checks, and cancel-on-failure.

Inputs / Outputs:
    - RunReport: structured execution report (run_id, status, outputs, errors, order,
      cancelled, cancel_reason, summaries, auto_approved).
    - run_dag(nodes, dict_entries, ctx, tools=None, *, approve=None, submit=None,
              choose=None, verify_receipt=True, check=True, on_node=None) -> RunReport
      on_node(node_id, status, output) is called when a node starts ("running") and
      again when that node reaches its final status, so a page can color the graph live.

Failure codes:
    - Raises ModuleError("dag.executor", "missing_run_id" | "bad_auto_approver" | "insufficient_for_gas", ...)
      before execution, or propagates static-check / pre-flight ModuleErrors.
    - Node/signing failures cancel the run and populate RunReport.errors, cancelled=True, cancel_reason.
"""
from __future__ import annotations

import json
import re
import contextlib
import time
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Iterable, Optional

from pydantic import BaseModel, Field

from ..core import (
    ModuleError,
    RPC_SYNC_POLL_INTERVAL_SECONDS,
    RPC_SYNC_TIMEOUT_SECONDS,
    SignRequest,
    SyncedRpcClient,
    ToolContext,
    ToolResult,
    parse_marker,
    wait_for_block,
)
from ..core.tokens import format_amount
from ..policy import (
    AutoApprover,
    CapLedger,
    Value,
    approval_needed,
    from_dict_entry,
    from_literal,
    from_tool_result,
    source_label,
    spend_of,
    summarize,
    verify_mined,
)
from ..policy.plan_request import check_doc_token_against_request
from ..tools.base import default_spenders_for_chain
from ..tools.websearch import check_no_names_in_source, raise_name_in_query
from .models import Arg, DictEntry, Node, node_num
from .parser import parse_call
from .preflight import preflight
from .preview_state import PreviewState, estimate_first_tx_gas
from .scheduler import Scheduler
from .static_checks import bind_tool_args, check_dag, default_spenders, default_tools, dict_map

MOD = "dag.executor"
RECEIPT_POLL_TIMEOUT_SECONDS = 60.0
RECEIPT_POLL_INTERVAL_SECONDS = 2.0
_RECEIPT_POLL_SLEEP_SLICE_SECONDS = 0.2
_NAME_PLACEHOLDER_RE = re.compile(r"^<name_\d+>$")
_INNER = re.compile(r"<([a-z][a-z_]*)_(\d+)>")


class _StepDenied(Exception):
    def __init__(self, step_id: str) -> None:
        super().__init__(step_id)
        self.step_id = step_id


def _parse_rpc_int(val: Any) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            return int(s, 16) if s.startswith(("0x", "0X")) else int(s, 10)
        except ValueError:
            return None
    return None


def _extract_wallet_block_number(receipt: Any) -> Optional[int]:
    """Return the wallet-reported non-negative int block_number from a bridge result dict, if present."""
    if not isinstance(receipt, dict):
        return None
    raw = receipt.get("block_number")
    if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0:
        return raw
    return None


def _extract_wallet_nonce(receipt: Any) -> Optional[int]:
    """Return the wallet-reported non-negative int nonce from a bridge result dict, if present."""
    if not isinstance(receipt, dict):
        return None
    raw = receipt.get("nonce")
    if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0:
        return raw
    return None


def _verify_mined_when_seen(
    ctx: ToolContext,
    tx_hash: Any,
    step_sr: SignRequest,
    check_cancelled: Optional[Callable[[], None]],
    *,
    min_block: Optional[int] = None,
) -> None:
    """verify_mined, waiting for the app's RPC node to reach the wallet's block first.

    When a wallet-reported block number is known (on a ``SyncedRpcClient`` or via
    ``min_block``), waits until ``eth_blockNumber >= min_block`` (failing with
    ``rpc_behind_wallet`` if the node does not catch up in time) before querying
    the transaction and receipt. If ``verify_mined`` still reports ``not_found``
    (e.g. a load-balanced node or legacy caller with no ``min_block``), retries up
    to the remaining deadline. Any other failure (wrong sender, recipient, value
    or data, reverted, rpc_behind_wallet) is raised at once.
    """
    cfg = ctx.config if isinstance(ctx.config, dict) else {}
    timeout = max(0.0, float(cfg.get("receipt_poll_timeout_s", RECEIPT_POLL_TIMEOUT_SECONDS)))
    interval = max(0.0, float(cfg.get("receipt_poll_interval_s", RECEIPT_POLL_INTERVAL_SECONDS)))
    sync_timeout = max(0.0, float(cfg.get("rpc_sync_timeout_s", timeout)))
    sync_interval = max(0.0, float(cfg.get("rpc_sync_poll_interval_s", RPC_SYNC_POLL_INTERVAL_SECONDS)))

    if isinstance(ctx.rpc, SyncedRpcClient):
        if min_block is not None:
            ctx.rpc.note_wallet_block(min_block)
        ctx.rpc.wait_until_synced(
            timeout=sync_timeout,
            interval=sync_interval,
            check_cancelled=check_cancelled,
        )
    elif min_block is not None and ctx.rpc is not None:
        wait_for_block(
            ctx.rpc,
            min_block,
            timeout=sync_timeout,
            interval=sync_interval,
            check_cancelled=check_cancelled,
        )

    deadline = time.monotonic() + timeout
    while True:
        try:
            verify_mined(ctx.rpc, tx_hash, step_sr, ctx.account or "")
            return
        except ModuleError as exc:
            if exc.code != "not_found" or time.monotonic() >= deadline:
                raise
        if callable(check_cancelled):
            check_cancelled()
        if isinstance(ctx.rpc, SyncedRpcClient) and ctx.rpc.min_block is not None:
            ctx.rpc.invalidate_sync()
        if interval > 0:
            _sleep_cancellable(interval, deadline, check_cancelled)
        elif time.monotonic() >= deadline:
            verify_mined(ctx.rpc, tx_hash, step_sr, ctx.account or "")
            return


def _sleep_cancellable(
    seconds: float,
    deadline: float,
    check_cancelled: Optional[Callable[[], None]],
) -> None:
    """Sleep up to ``seconds`` (capped at ``deadline``) in cancel-checked slices."""
    end = min(deadline, time.monotonic() + max(0.0, seconds))
    while True:
        remaining = end - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(_RECEIPT_POLL_SLEEP_SLICE_SECONDS, remaining))
        if callable(check_cancelled):
            check_cancelled()


def _check_tx_receipt(
    step_id: str,
    tx_hash: str,
    receipt: Any,
    tx_receipt: dict[str, Any],
) -> dict[str, Any]:
    """Return ``tx_receipt`` when mined with status == 1; otherwise raise ``tx_reverted``."""
    status_int = _parse_rpc_int(tx_receipt.get("status"))
    if status_int == 1:
        return tx_receipt
    raise ModuleError(
        MOD,
        "tx_reverted",
        "The transaction was mined but reverted. Nothing was transferred.",
        {"node_id": step_id, "hash": tx_hash, "receipt": receipt, "tx_receipt": tx_receipt},
    )


def _raise_if_nonce_gap(
    step_id: str,
    tx_hash: str,
    receipt: Any,
    tx: dict[str, Any],
    ctx: ToolContext,
) -> None:
    """Raise ``tx_stuck_nonce_gap`` when ``tx`` carries a nonce ahead of the chain account nonce."""
    sender = tx.get("from")
    if not isinstance(sender, str) or not sender.strip():
        sender = ctx.account or ""
    tx_nonce = _parse_rpc_int(tx.get("nonce"))
    acct_nonce = None
    if sender and tx_nonce is not None and ctx.rpc is not None:
        acct_nonce = _parse_rpc_int(ctx.rpc.call("eth_getTransactionCount", [sender, "latest"]))

    if tx_nonce is not None and acct_nonce is not None and tx_nonce > acct_nonce:
        raise ModuleError(
            MOD,
            "tx_stuck_nonce_gap",
            (
                f"The wallet sent this transaction with nonce {tx_nonce} but the chain expects "
                f"{acct_nonce}, so it will wait for ever. This usually means the local chain was "
                "restarted. Clear your wallet's pending or activity data for this account (MetaMask: Settings, Advanced, "
                "Clear activity tab data; Rabby and others: clear pending transactions), then try again."
            ),
            {
                "node_id": step_id,
                "hash": tx_hash,
                "tx_nonce": tx_nonce,
                "expected_nonce": acct_nonce,
                "receipt": receipt,
            },
        )


def _classify_non_success_tx(
    step_id: str,
    receipt: Any,
    ctx: ToolContext,
    *,
    check_cancelled: Optional[Callable[[], None]] = None,
) -> dict[str, Any]:
    """Inspect a non-success signing result; poll pending hashes on ``ctx.rpc`` and return receipt iff status == 1.

    Raises _StepDenied on wallet rejection or ModuleError with one of:
    tx_reverted, tx_stuck_nonce_gap, tx_pending, tx_not_found, tx_failed, or wallet_no_answer.
    """
    if isinstance(receipt, dict) and receipt.get("status") == "rejected":
        raise _StepDenied(step_id)

    raw_hash = receipt.get("hash") if isinstance(receipt, dict) else None
    tx_hash = raw_hash.strip() if isinstance(raw_hash, str) else ""
    is_timeout = (
        isinstance(receipt, dict)
        and receipt.get("status") == "error"
        and receipt.get("error") == "timeout"
    )
    if not tx_hash or ctx.rpc is None:
        if is_timeout:
            if receipt.get("wallet_pending") is False:
                raise ModuleError(
                    MOD,
                    "approval_timeout",
                    "You did not approve or deny this request in time. Nothing was sent.",
                    {"node_id": step_id, "receipt": receipt, **({"hash": tx_hash} if tx_hash else {})},
                )
            raise ModuleError(
                MOD,
                "wallet_no_answer",
                "The wallet did not answer in time. Check the wallet window before trying again.",
                {"node_id": step_id, "receipt": receipt, **({"hash": tx_hash} if tx_hash else {})},
            )
        raise ModuleError(
            MOD,
            "tx_failed",
            "The wallet could not send the transaction.",
            {"node_id": step_id, "receipt": receipt, **({"hash": tx_hash} if tx_hash else {})},
        )

    is_pending = isinstance(receipt, dict) and receipt.get("status") == "pending"
    if is_pending:
        cfg = ctx.config if isinstance(ctx.config, dict) else {}
        timeout = max(0.0, float(cfg.get("receipt_poll_timeout_s", RECEIPT_POLL_TIMEOUT_SECONDS)))
        interval = max(0.0, float(cfg.get("receipt_poll_interval_s", RECEIPT_POLL_INTERVAL_SECONDS)))

        # The wallet has already broadcast this transaction. If any confirmation lookup or
        # polling step is interrupted (an RPC error, Stop, a page reload or a wallet change),
        # still report tx_pending with the hash, so the user is told it was sent and does not
        # send it again.
        try:
            if callable(check_cancelled):
                check_cancelled()
            tx_receipt = ctx.rpc.call("eth_getTransactionReceipt", [tx_hash])
            if isinstance(tx_receipt, dict):
                return _check_tx_receipt(step_id, tx_hash, receipt, tx_receipt)

            tx = ctx.rpc.call("eth_getTransactionByHash", [tx_hash])
            if isinstance(tx, dict):
                _raise_if_nonce_gap(step_id, tx_hash, receipt, tx, ctx)

            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if callable(check_cancelled):
                    check_cancelled()
                if interval > 0:
                    _sleep_cancellable(interval, deadline, check_cancelled)
                tx_receipt = ctx.rpc.call("eth_getTransactionReceipt", [tx_hash])
                if isinstance(tx_receipt, dict):
                    return _check_tx_receipt(step_id, tx_hash, receipt, tx_receipt)

            if not isinstance(tx, dict):
                tx = ctx.rpc.call("eth_getTransactionByHash", [tx_hash])
                if isinstance(tx, dict):
                    _raise_if_nonce_gap(step_id, tx_hash, receipt, tx, ctx)
        except ModuleError as exc:
            if exc.code in ("tx_reverted", "tx_stuck_nonce_gap", "rpc_behind_wallet"):
                raise
            raise ModuleError(
                MOD,
                "tx_pending",
                "The transaction was sent but could not be confirmed. Check your wallet before sending it again.",
                {"node_id": step_id, "hash": tx_hash, "receipt": receipt, "poll_interrupted": exc.code},
            ) from exc
        except Exception as exc:  # network errors from the RPC client
            raise ModuleError(
                MOD,
                "tx_pending",
                "The transaction was sent but could not be confirmed. Check your wallet before sending it again.",
                {"node_id": step_id, "hash": tx_hash, "receipt": receipt, "poll_interrupted": type(exc).__name__},
            ) from exc
    else:
        tx_receipt = ctx.rpc.call("eth_getTransactionReceipt", [tx_hash])
        if isinstance(tx_receipt, dict):
            return _check_tx_receipt(step_id, tx_hash, receipt, tx_receipt)

        tx = ctx.rpc.call("eth_getTransactionByHash", [tx_hash])
        if isinstance(tx, dict):
            _raise_if_nonce_gap(step_id, tx_hash, receipt, tx, ctx)

    if not isinstance(tx, dict):
        raise ModuleError(
            MOD,
            "tx_not_found",
            (
                "The wallet reported a transaction that this chain does not know. "
                "Check that the wallet is on the same network as the app."
            ),
            {"node_id": step_id, "hash": tx_hash, "receipt": receipt},
        )

    raise ModuleError(
        MOD,
        "tx_pending",
        "The transaction was sent and is still waiting to be mined. Check your wallet before sending it again.",
        {"node_id": step_id, "hash": tx_hash, "receipt": receipt},
    )


class RunReport(BaseModel):
    run_id: str = ""
    status: dict[str, str] = Field(default_factory=dict)   # ok|true|false|failed|denied|stray|preview
    outputs: dict[str, Any] = Field(default_factory=dict)
    errors: list[dict[str, Any]] = Field(default_factory=list)
    order: list[str] = Field(default_factory=list)
    cancelled: bool = False
    cancel_reason: Optional[str] = None
    summaries: dict[str, dict[str, Any]] = Field(default_factory=dict)
    auto_approved: list[str] = Field(default_factory=list)
    output_meta: dict[str, dict[str, Any]] = Field(default_factory=dict)
    preview: bool = False
    preview_totals: list[str] = Field(default_factory=list)


def _status_sort_key(node_id: str) -> tuple[int, int, str]:
    head, dot, tail = node_id.partition(".")
    try:
        num = node_num(head)
    except ValueError:
        num = 0
    return (num, 1 if dot else 0, tail)


def _resolve_arg(
    node: Node,
    a: Arg,
    d: dict[str, DictEntry],
    output_values: dict[str, Value],
    *,
    tag_untrusted: bool = False,
    allow_placeholders: bool = True,
) -> Value:
    def out_val(idx: int, raw: str) -> Value:
        pid = f"n{idx}"
        if pid not in node.parents or pid not in output_values:
            raise ModuleError(MOD, "output_not_parent", f"{raw} is not an output of a parent", {"node_id": node.id})
        return output_values[pid]

    if a.kind == "placeholder":
        if a.ptype == "doc":
            return Value(value=a.raw, origins=frozenset({"doc"}), trusted=False)
        if a.raw not in d:
            raise ModuleError(MOD, "unknown_placeholder", f"{a.raw} not in Dict", {"node_id": node.id})
        v = from_dict_entry(d[a.raw])
        if a.ptype == "name":
            return Value(
                value=v.value,
                origins=v.origins,
                trusted=v.trusted,
                meta={**v.meta, "has_name_placeholder": True},
            )
        return v
    if a.kind == "output":
        return out_val(a.index or 0, a.raw)
    if a.kind == "literal":
        val: Any = Decimal(a.raw) if a.raw.replace(".", "", 1).isdigit() else a.raw
        return from_literal(val)
    if a.kind == "string":
        if not allow_placeholders:
            if _INNER.search(a.raw):
                raise ModuleError(
                    MOD,
                    "placeholder_in_description",
                    f"placeholder not allowed in description string for node {node.id}",
                    {"node_id": node.id},
                )
            return from_literal(a.raw)
        embedded: list[Value] = []
        has_name_placeholder = False

        def sub(m: re.Match[str]) -> str:
            nonlocal has_name_placeholder
            if m.group(1) in ("doc", "paste"):
                raise ModuleError(
                    MOD,
                    "attachment_position",
                    f"attachment {m.group(0)} cannot appear inside a string",
                    {"node_id": node.id},
                )
            if m.group(1) == "output":
                v = out_val(int(m.group(2)), m.group(0))
                if v.meta.get("has_name_placeholder"):
                    has_name_placeholder = True
            else:
                if m.group(0) not in d:
                    raise ModuleError(
                        MOD,
                        "unknown_placeholder",
                        f"{m.group(0)} not in Dict",
                        {"node_id": node.id},
                    )
                v = from_dict_entry(d[m.group(0)])
                if m.group(1) == "name":
                    has_name_placeholder = True
            embedded.append(v)
            if tag_untrusted and not v.trusted and not _is_chain_marker(v):
                return f"{v.value} ({source_label(v)})"
            return str(v.value)

        text = _INNER.sub(sub, a.raw)
        if not embedded:
            return from_literal(text)
        origins = frozenset().union(*(v.origins for v in embedded))
        trusted = all(v.trusted for v in embedded)
        meta = {"has_name_placeholder": True} if has_name_placeholder else {}
        return Value(value=text, origins=origins, trusted=trusted, meta=meta)
    raise ModuleError(MOD, "bad_arg", f"cannot resolve {a.kind}", {"node_id": node.id})


def _is_chain_marker(v: Value) -> bool:
    """A time marker made by a chain-read tool; inserted into a question without a source label."""
    return (
        "chain" in v.origins
        and (v.origins - {"planner"}) <= frozenset({"chain", "user", "paste", "address_book"})
        and parse_marker(v.value) is not None
    )


def _is_sign(node: Node, tools: Any) -> bool:
    if node.type != "tool":
        return False
    try:
        return tools.get(parse_call(node.call).tool).spec.exec_class == "sign"
    except ModuleError:
        return False


def _get_auto_approver(ctx: ToolContext) -> Any:
    aa = ctx.config.get("auto_approver")
    if aa is None:
        return AutoApprover(ctx.policy)
    if not (hasattr(aa, "eligible") and callable(aa.eligible) and hasattr(aa, "commit") and callable(aa.commit)):
        raise ModuleError(MOD, "bad_auto_approver", "ctx.config['auto_approver'] must be an AutoApprover")
    return aa


def _balance_check(step_id: str, sym: str, spend_amt: Decimal, ctx: ToolContext, tools: Any) -> None:
    bal_res = tools.get("get_bal").run({"token": sym}, ctx)
    raw_bal = bal_res.value
    if isinstance(raw_bal, bool) or raw_bal is None:
        raise ModuleError(MOD, "bad_balance", f"invalid get_bal output {raw_bal!r}", {"node_id": step_id})
    try:
        bal = raw_bal if isinstance(raw_bal, Decimal) else Decimal(str(raw_bal))
    except (InvalidOperation, ValueError) as exc:
        raise ModuleError(MOD, "bad_balance", f"non-decimal get_bal output {raw_bal!r}", {"node_id": step_id}) from exc
    if not bal.is_finite():
        raise ModuleError(MOD, "bad_balance", f"non-finite get_bal output {raw_bal!r}", {"node_id": step_id})
    if bal < spend_amt:
        raise ModuleError(
            MOD,
            "insufficient_balance",
            "insufficient balance for transaction",
            {"node_id": step_id, "token": sym, "balance": str(bal), "required": str(spend_amt)},
        )


def _make_reset_pre_step(
    base_id: str,
    base_parents: list[str],
    token_val: Value,
    spender_val: Value,
    reset_sr: SignRequest,
) -> tuple[str, str, Node, dict[str, Value], SignRequest]:
    """Build a zero-allowance reset pre-signing step before an approve step."""
    reset_id = f"{base_id}.reset"
    reset_node = Node(
        id=reset_id,
        type="tool",
        call=f"revoke_allowance({token_val.value}, {spender_val.value})",
        parents=list(base_parents),
    )
    return (
        reset_id,
        "reset_allowance",
        reset_node,
        {"token": token_val, "spender": spender_val},
        reset_sr,
    )


def _format_calc_operand(val: Any) -> str:
    if isinstance(val, Decimal):
        s = format(val, "f")
        if "." in s:
            s = s.rstrip("0").rstrip(".")
        return s or "0"
    return str(val)


def _merge_tuple_items(*seqs: Any) -> tuple[Any, ...]:
    out: list[Any] = []
    for seq in seqs:
        if not seq:
            continue
        for item in seq:
            if item not in out:
                out.append(item)
    return tuple(out)


def _collect_branch_causes(
    node_id: str,
    by_id: dict[str, Node],
    cond_branch_causes: dict[str, tuple[dict[str, Any], ...]],
    status: dict[str, str],
) -> tuple[dict[str, Any], ...]:
    visited: set[str] = set()
    stack = list(by_id[node_id].parents)
    cond_ancestors: list[str] = []
    while stack:
        pid = stack.pop()
        if pid in visited or pid not in by_id:
            continue
        visited.add(pid)
        pnode = by_id[pid]
        if pnode.type == "cond" and status.get(pid) == "true" and cond_branch_causes.get(pid):
            cond_ancestors.append(pid)
        stack.extend(pnode.parents)
    cond_ancestors.sort(key=node_num)
    return _merge_tuple_items(*(cond_branch_causes[cid] for cid in cond_ancestors))


def _merge_math_trace(*seqs: Any, current_step: Optional[str] = None) -> tuple[str, ...]:
    merged = list(_merge_tuple_items(*seqs))
    if current_step and current_step not in merged:
        merged.append(current_step)

    def _order_key(item: tuple[int, str]) -> tuple[int, int, int]:
        idx, entry = item
        head = entry.split(":", 1)[0].strip()
        if head.startswith("n") and head[1:].isdigit():
            return (0, int(head[1:]), idx)
        return (1, 0, idx)

    return tuple(entry for _, entry in sorted(enumerate(merged), key=_order_key))


def _with_calc_provenance(
    out_val: Value,
    *,
    pc: ParsedCall,
    node_type: str,
    vals: list[Value],
    result_meta: dict[str, Any],
    raw_args: dict[str, Any],
    node_id: Optional[str] = None,
) -> Value:
    meta = dict(out_val.meta)
    parent_bal_tokens = _merge_tuple_items(*(v.meta.get("balance_tokens") for v in vals))
    parent_causes = _merge_tuple_items(*(v.meta.get("doc_web_causes") for v in vals))
    if node_type == "tool" and pc.tool == "get_bal":
        sym = result_meta.get("symbol") or raw_args.get("token")
        if isinstance(sym, str) and sym.strip():
            meta["balance_tokens"] = (sym.strip().upper(),)
    elif node_type == "tool" and pc.tool in ("doc_search", "product_info", "websearch"):
        sname = result_meta.get("source_name") or str(result_meta.get("source", ""))
        cause: dict[str, Any] = {
            "source_name": sname,
            "answer": str(out_val.value),
            "description": str(result_meta.get("description") or result_meta.get("source") or ""),
        }
        if isinstance(result_meta.get("quote"), str):
            cause["quote"] = result_meta["quote"]
        meta["doc_web_causes"] = (cause,)
    elif node_type == "math":
        meta["calculated"] = True
        step_expr: Optional[str] = None
        current_step: Optional[str] = None
        if pc.op is not None and len(vals) >= 2:
            step_expr = f"{_format_calc_operand(vals[0].value)} {pc.op} {_format_calc_operand(vals[1].value)}"
            current_step = f"{node_id}: {step_expr}" if node_id else step_expr
        trace = _merge_math_trace(*(v.meta.get("math_trace") for v in vals), current_step=current_step)
        child_steps = sum(int(v.meta.get("math_steps", 0)) for v in vals)
        math_steps = len(trace) if trace else (1 if pc.op is not None else 0) + child_steps
        meta["math_steps"] = math_steps
        if trace:
            meta["math_trace"] = trace
        if parent_bal_tokens:
            meta["balance_tokens"] = parent_bal_tokens
        if parent_causes:
            meta["doc_web_causes"] = parent_causes
        if math_steps == 1:
            if step_expr is not None:
                meta["math_expr"] = step_expr
            elif len(vals) == 1 and isinstance(vals[0].meta.get("math_expr"), str):
                meta["math_expr"] = vals[0].meta["math_expr"]
    else:
        if parent_bal_tokens:
            meta["balance_tokens"] = parent_bal_tokens
        if parent_causes:
            meta["doc_web_causes"] = parent_causes
    if meta == out_val.meta:
        return out_val
    return Value(value=out_val.value, origins=out_val.origins, trusted=out_val.trusted, meta=meta)


def _preview_ancestor_steps(
    parents: list[str],
    by_id: dict[str, Node],
    preview_state: PreviewState,
) -> list[int]:
    visited: set[str] = set()
    stack = list(parents)
    steps: set[int] = set()
    while stack:
        pid = stack.pop()
        if pid in visited:
            continue
        visited.add(pid)
        if pid in preview_state.step_id_to_num:
            steps.add(preview_state.step_id_to_num[pid])
        for suffix in (".reset", ".approve"):
            sub_id = f"{pid}{suffix}"
            if sub_id in preview_state.step_id_to_num:
                steps.add(preview_state.step_id_to_num[sub_id])
        if pid in by_id:
            stack.extend(by_id[pid].parents)
    return sorted(steps)


def _maybe_reserve_native_eth_gas(
    *,
    step_id: str,
    step_tool_name: str,
    step_sr: SignRequest,
    spend_amt: Decimal,
    sym: str,
    ctx: ToolContext,
    tools: Any,
    preview_state: Optional[PreviewState],
) -> tuple[SignRequest, Decimal, list[str]]:
    """Keep enough native ETH for the fee when a send would otherwise empty the account."""
    extra_lines: list[str] = []
    if preview_state is not None or step_tool_name != "send" or not step_sr.tx:
        return step_sr, spend_amt, extra_lines
    try:
        token = ctx.tokens.get(sym, ctx.chain_id)
    except ModuleError:
        return step_sr, spend_amt, extra_lines
    if not token.is_native:
        return step_sr, spend_amt, extra_lines
    try:
        bal_res = tools.get("get_bal").run({"token": token.symbol}, ctx)
        raw_bal = bal_res.value
        bal = raw_bal if isinstance(raw_bal, Decimal) else Decimal(str(raw_bal))
    except ModuleError as exc:
        if exc.code == "rpc_behind_wallet":
            raise
        return step_sr, spend_amt, extra_lines
    except (InvalidOperation, ValueError, TypeError, AttributeError):
        return step_sr, spend_amt, extra_lines
    if not isinstance(bal, Decimal) or not bal.is_finite() or bal <= 0:
        return step_sr, spend_amt, extra_lines
    _gas_line, fee_eth = estimate_first_tx_gas(ctx.rpc, ctx.account, step_sr)
    if fee_eth is None or fee_eth < 0:
        if spend_amt == bal:
            raise ModuleError(
                MOD,
                "insufficient_for_gas",
                (
                    f"Could not estimate the network fee for a send of the whole "
                    f"{format_amount(bal)} {sym} balance, so nothing was sent"
                ),
                {"node_id": step_id, "token": sym, "balance": str(bal)},
            )
        return step_sr, spend_amt, extra_lines
    if spend_amt + fee_eth <= bal:
        return step_sr, spend_amt, extra_lines
    if spend_amt != bal:
        raise ModuleError(
            MOD,
            "insufficient_for_gas",
            (
                f"amount {format_amount(spend_amt)} {sym} plus network fee "
                f"{format_amount(fee_eth)} ETH exceeds the {format_amount(bal)} {sym} balance"
            ),
            {
                "node_id": step_id,
                "token": sym,
                "amount": str(spend_amt),
                "fee": str(fee_eth),
                "balance": str(bal),
            },
        )
    reserved = bal - fee_eth
    if reserved <= 0:
        raise ModuleError(
            MOD,
            "insufficient_for_gas",
            (
                f"ETH balance {format_amount(bal)} is not enough to cover the network fee "
                f"{format_amount(fee_eth)} ETH"
            ),
            {"node_id": step_id, "token": sym, "fee": str(fee_eth), "balance": str(bal)},
        )
    raw = ctx.tokens.to_base_units(reserved, token)
    human = format_amount(reserved)
    sr = step_sr.model_copy(deep=True)
    if sr.tx is None:
        return step_sr, spend_amt, extra_lines
    sr.tx["value"] = hex(raw)
    if isinstance(sr.display, dict):
        sr.display["amount"] = human
        sr.display["amount_base_units"] = str(raw)
        recipient = sr.display.get("recipient") or ""
        sr.summary = f"Send {human} {sym} to {recipient}".strip()
    extra_lines.append(
        f"Kept {format_amount(fee_eth)} ETH for the network fee; sending {human} {sym} of your "
        f"{format_amount(bal)} {sym} balance."
    )
    extra_lines.append(_gas_line)
    return sr, reserved, extra_lines


# Approvals a later swap through the same spender uses up (policy.caps.CapLedger.record_approval).
_CAP_CREDIT_TOOLS = frozenset({"approve", "permit"})


def _check_blocklist(step_id: str, sr: SignRequest, ctx: ToolContext) -> None:
    """Settings -> Blocklist, checked on what would be signed: a blocked address anywhere in the
    transaction (recipient, contract, or an address argument such as a spender) or in the typed data stops
    the step before its approval card or preview. Covers every source of the address: typed, a contact, a
    document, a web page or a name lookup. Plain matching of the 40 hex characters, any letter case."""
    blocked = ctx.config.get("blocklist") if isinstance(ctx.config, dict) else None
    if not blocked:
        return
    haystack = (json.dumps(sr.tx or {}, default=str) + json.dumps(sr.typed_data or {}, default=str)).lower()
    for addr in blocked:
        hexpart = str(addr).strip().lower().removeprefix("0x")
        if len(hexpart) == 40 and hexpart in haystack:
            raise ModuleError(
                MOD,
                "blocklisted",
                f"This step would pay or give permission to {addr}, which is on your blocklist, so it was "
                "stopped before your approval card. Nothing was sent. To allow it, remove the address from "
                "Settings -> Blocklist.",
                {"node_id": step_id, "blocked": str(addr)},
            )


# Errors from submit() that prove nothing reached the wallet or was broadcast.
_PRE_BROADCAST_SUBMIT_ERROR_CODES = frozenset(
    {"not_connected", "request_changed", "bad_run_id", "bad_node_id", "pin_required"}
)


def _release_auto_reservation(
    auto_approver: Any,
    sym: str,
    spend_amt: Decimal,
    *,
    account: Optional[str],
    chain_id: Optional[int],
) -> None:
    release_fn = getattr(auto_approver, "release", None)
    if callable(release_fn):
        release_fn(sym, spend_amt, account=account, chain_id=chain_id)


def _run_signing_step(
    step_id: str,
    step_tool_name: str,
    step_node: Node,
    step_arg_values: dict[str, Value],
    step_sr: SignRequest,
    ctx: ToolContext,
    tools: Any,
    cap_ledger: CapLedger,
    auto_approver: Any,
    approve: Optional[Callable[[Node, dict[str, Any], SignRequest], bool]],
    submit: Optional[Callable[[str, SignRequest], dict[str, Any]]],
    verify_receipt: bool,
    rep: RunReport,
    branch_causes: tuple[dict[str, Any], ...] = (),
    preview_state: Optional[PreviewState] = None,
    show_preview: Optional[Callable[[Node, dict[str, Any], SignRequest, dict[str, Any]], None]] = None,
    assumes_steps: Optional[list[int]] = None,
    not_checked_steps: Optional[list[int]] = None,
    policy_verify: bool = True,
    origin_rules: bool = True,
    ask_before_every: bool = False,
    check_cancelled: Optional[Callable[[], None]] = None,
) -> dict[str, Any]:
    if preview_state is None and submit is None:
        raise ModuleError(
            MOD,
            "no_submit_configured",
            "no submit callback configured for signing step",
            {"node_id": step_id, "tool": step_tool_name},
        )

    protections_off = set(ctx.config.get("protections_off") or ())
    if "plan_request_check" not in protections_off:
        token_arg_names = ("from", "to") if step_tool_name in ("swap", "swap_and_send") else ("token",)
        user_text = ctx.config.get("_user_text")
        user_currencies = ctx.config.get("_user_currencies") or ()
        known_syms = [t.symbol for t in ctx.tokens.all()] if ctx.tokens is not None else []
        for t_arg in token_arg_names:
            t_val = step_arg_values.get(t_arg)
            if isinstance(t_val, Value) and "doc" in t_val.origins:
                check_doc_token_against_request(
                    str(t_val.value),
                    user_text if isinstance(user_text, str) else None,
                    user_currencies=user_currencies,
                    known_symbols=known_syms,
                    node_id=step_id,
                )

    spend_kwargs: dict[str, Any] = {
        "account": ctx.account,
        "tokens": ctx.tokens,
        "max_permit_deadline_seconds": ctx.policy.max_permit_deadline_seconds,
    }
    if not policy_verify:
        spend_kwargs["policy_verify"] = False
    if not origin_rules:
        spend_kwargs["origin_rules"] = False
    # Second check against the app's own tables (FIX53): a swap must go to the exchange router the
    # settings choose (C2), and a spender name must be the address it stands for (C6).
    spender_table = {**default_spenders_for_chain(ctx.chain_id), **{k.lower(): v for k, v in (ctx.spenders or {}).items()}}
    spend_kwargs["spender_table"] = spender_table
    expected_router: Optional[str] = None
    if step_tool_name in ("swap", "swap_and_send"):
        ex_val = step_arg_values.get("exchange")
        if ex_val is not None:
            ex_name = ex_val.value.strip().lower() if isinstance(ex_val.value, str) else ""
            if isinstance(ctx.config, dict) and "exchange_choices" in ctx.config:
                raw_choices = ctx.config["exchange_choices"]
                choices = (
                    {
                        k.strip().lower(): v.strip()
                        for k, v in raw_choices.items()
                        if isinstance(k, str)
                        and k.strip().lower() in ("uniswap", "sushiswap")
                        and isinstance(v, str)
                        and v.strip()
                    }
                    if isinstance(raw_choices, dict)
                    else {}
                )
            else:
                choices = {
                    name: spender_table[name]
                    for name in ("uniswap", "sushiswap")
                    if isinstance(spender_table.get(name), str) and spender_table[name].strip()
                }
            expected_router = choices.get(ex_name) if ex_name in ("uniswap", "sushiswap") else None
            if not expected_router:
                raise ModuleError(
                    MOD,
                    "exchange_not_available",
                    f"exchange {ex_val.value!r} is not available for this network, so the swap cannot be checked",
                    {"node_id": step_id, "tool": step_tool_name, "exchange": ex_val.value},
                )
        else:
            expected_router = ctx.config.get("exchange_router") or spender_table.get("uniswap_v2_router")
            if not expected_router:
                raise ModuleError(
                    MOD,
                    "no_exchange_router",
                    "no exchange router is configured for this network, so the swap cannot be checked",
                    {"node_id": step_id, "tool": step_tool_name},
                )
        spend_kwargs["expected_router"] = expected_router
    sym, spend_amt, spend_rec = spend_of(
        step_tool_name,
        step_arg_values,
        step_sr,
        **spend_kwargs,
    )
    original_spend = spend_amt
    step_sr, spend_amt, gas_reserve_lines = _maybe_reserve_native_eth_gas(
        step_id=step_id,
        step_tool_name=step_tool_name,
        step_sr=step_sr,
        spend_amt=spend_amt,
        sym=sym,
        ctx=ctx,
        tools=tools,
        preview_state=preview_state,
    )
    if spend_amt != original_spend:
        amt_val = step_arg_values.get("amount")
        if isinstance(amt_val, Value):
            step_arg_values["amount"] = replace(amt_val, value=spend_amt)
    _check_blocklist(step_id, step_sr, ctx)
    # A swap pays through its router: an approval or permit this run already counted for that router
    # and token covers the same amount, so the approve-then-swap pair counts against the caps once.
    cap_via: Optional[str] = None
    if step_tool_name in ("swap", "swap_and_send") and isinstance(step_sr.tx, dict):
        router_to = step_sr.tx.get("to")
        cap_via = router_to if isinstance(router_to, str) and router_to else None
    cap_ledger.check(sym, spend_amt, spend_rec, via=cap_via)

    step_assumes: set[int] = set(assumes_steps or ())
    if step_tool_name in ("send", "swap", "swap_and_send"):
        if preview_state is not None:
            bal, changed_by = preview_state.get_balance(step_id, sym, tools)
            if changed_by is not None:
                step_assumes.add(changed_by)
            if bal < spend_amt:
                raise ModuleError(
                    MOD,
                    "insufficient_balance",
                    "insufficient balance for transaction",
                    {"node_id": step_id, "token": sym, "balance": str(bal), "required": str(spend_amt)},
                )
        else:
            _balance_check(step_id, sym, spend_amt, ctx, tools)

    sum_kwargs: dict[str, Any] = {
        "account": ctx.account,
        "tokens": ctx.tokens,
        "max_permit_deadline_seconds": ctx.policy.max_permit_deadline_seconds,
        "branch_causes": branch_causes or None,
    }
    if not policy_verify:
        sum_kwargs["policy_verify"] = False
    if not origin_rules:
        sum_kwargs["origin_rules"] = False
    sum_kwargs["spender_table"] = spender_table
    if expected_router is not None:
        sum_kwargs["expected_router"] = expected_router
    summary = summarize(
        step_tool_name,
        step_arg_values,
        step_sr,
        **sum_kwargs,
    )
    if gas_reserve_lines:
        summary["lines"] = [*summary["lines"], *gas_reserve_lines]

    if preview_state is not None:
        extra_lines: list[str] = []
        for snum in sorted(step_assumes):
            desc = preview_state.step_descriptions.get(snum, "earlier step")
            extra_lines.append(f"Assumes step {snum} ({desc}) went through")
        for snum in sorted(set(not_checked_steps or ())):
            extra_lines.append(f"Not checked: depends on step {snum}")
        if step_sr.kind == "typed_data":
            extra_lines.append("Signature only: no network fee")
        elif not preview_state.gas_estimated_done:
            preview_state.gas_estimated_done = True
            gas_line, fee_eth = estimate_first_tx_gas(ctx.rpc, ctx.account, step_sr)
            preview_state.gas_fee_eth = fee_eth
            extra_lines.append(gas_line)
        else:
            extra_lines.append("Network fee: not estimated (depends on an earlier step)")
        summary["lines"] = [*summary["lines"], *extra_lines]

    rep.summaries[step_id] = summary

    if preview_state is not None:
        step_sr_copy = step_sr.model_copy(deep=True)
        summary_copy: dict[str, Any] = {
            **summary,
            "lines": list(summary["lines"]),
            "sources": dict(summary["sources"]),
            "auto_approved": False,
        }
        if "line_math" in summary:
            summary_copy["line_math"] = {k: list(v) for k, v in summary["line_math"].items()}
        step_sr_copy.display["summary"] = summary_copy

        cap_ledger.commit(sym, spend_amt, spend_rec, via=cap_via)
        if step_tool_name in _CAP_CREDIT_TOOLS:
            cap_ledger.record_approval(sym, spend_amt, spend_rec)
        step_num = preview_state.next_step_number()
        would = str(summary.get("authorises") or summary.get("title") or f"Would run {step_tool_name}")
        stand_in: dict[str, Any] = {"status": "preview", "step": step_id, "would": would}
        preview_state.record_step(
            step_num=step_num,
            step_id=step_id,
            tool_name=step_tool_name,
            arg_values=step_arg_values,
            sign_request=step_sr_copy,
            summary_title=str(summary.get("title", step_tool_name)),
            tools=tools,
        )
        if show_preview is not None:
            show_preview(
                step_node,
                summary_copy,
                step_sr_copy,
                {"step": step_num, "step_id": step_id, "tool": step_tool_name, "would": would},
            )
        rep.outputs[step_id] = stand_in
        rep.status[step_id] = "preview"
        return stand_in

    if callable(check_cancelled):
        check_cancelled()

    if ask_before_every:
        is_auto = False
        reason = ""
    else:
        is_auto, reason = auto_approver.eligible(
            step_tool_name,
            step_arg_values,
            sym,
            spend_amt,
            branch_causes=branch_causes or None,
            origin_rules=origin_rules,
            account=ctx.account,
            chain_id=ctx.chain_id,
        )
        if not is_auto and reason:
            if reason.startswith(("Over your no-click limit:", "Approvals ", "This ")):
                extra_line = reason
            else:
                clean_reason = reason.rstrip(".")
                extra_line = f"Needs your click: {clean_reason}."
            summary["lines"] = [*summary["lines"], extra_line]
    step_sr_copy = step_sr.model_copy(deep=True)
    summary_copy = {
        **summary,
        "lines": list(summary["lines"]),
        "sources": dict(summary["sources"]),
        "auto_approved": bool(is_auto),
    }
    if "line_math" in summary:
        summary_copy["line_math"] = {k: list(v) for k, v in summary["line_math"].items()}
    step_sr_copy.display["summary"] = summary_copy

    if is_auto:
        rep.auto_approved.append(step_id)
    else:
        if approve is None:
            ok = False
        else:
            try:
                ok = bool(approve(step_node, summary, step_sr_copy))
            except ModuleError:
                raise
            except Exception as exc:
                raise ModuleError(MOD, "approve_error", repr(exc), {"node_id": step_id}) from exc
        if not ok:
            raise _StepDenied(step_id)
        if callable(check_cancelled):
            check_cancelled()

    if is_auto:
        auto_approver.commit(sym, spend_amt, account=ctx.account, chain_id=ctx.chain_id)

    try:
        receipt = submit(step_id, step_sr_copy)
    except ModuleError as exc:
        if is_auto and (
            exc.code in _PRE_BROADCAST_SUBMIT_ERROR_CODES
            or (exc.code == "timeout" and exc.details.get("wallet_pending") is False)
        ):
            _release_auto_reservation(auto_approver, sym, spend_amt, account=ctx.account, chain_id=ctx.chain_id)
        raise
    except Exception as exc:
        raise ModuleError(MOD, "submit_error", repr(exc), {"node_id": step_id}) from exc

    wallet_block = _extract_wallet_block_number(receipt)
    wallet_nonce = _extract_wallet_nonce(receipt)
    if isinstance(ctx.rpc, SyncedRpcClient):
        if wallet_block is not None:
            ctx.rpc.note_wallet_block(wallet_block)
        if wallet_nonce is not None:
            ctx.rpc.note_wallet_nonce(wallet_nonce)

    if not isinstance(receipt, dict) or receipt.get("status") != "success":
        rep.outputs[step_id] = receipt
        try:
            mined_receipt = _classify_non_success_tx(
                step_id, receipt, ctx, check_cancelled=check_cancelled
            )
        except _StepDenied:
            if is_auto:
                _release_auto_reservation(auto_approver, sym, spend_amt, account=ctx.account, chain_id=ctx.chain_id)
            raise
        except ModuleError as exc:
            if is_auto and (
                exc.code == "approval_timeout"
                or (exc.code == "tx_failed" and not exc.details.get("hash"))
            ):
                _release_auto_reservation(auto_approver, sym, spend_amt, account=ctx.account, chain_id=ctx.chain_id)
            raise
        if isinstance(receipt, dict):
            receipt = {**receipt, "status": "success", "receipt": mined_receipt}

    if step_sr_copy.kind == "transaction" and verify_receipt and ctx.rpc is not None:
        # Once broadcast, a transaction cannot be unsent: keep watching its receipt even if the user stopped the run.
        with (ctx.rpc.uncancellable() if isinstance(ctx.rpc, SyncedRpcClient) else contextlib.nullcontext()):
            _verify_mined_when_seen(
                ctx,
                receipt.get("hash"),
                step_sr_copy,
                None,
                min_block=wallet_block,
            )

    cap_ledger.commit(sym, spend_amt, spend_rec, via=cap_via)
    if step_tool_name in _CAP_CREDIT_TOOLS:
        cap_ledger.record_approval(sym, spend_amt, spend_rec)
    rep.outputs[step_id] = receipt
    rep.status[step_id] = "ok"
    return receipt


def run_dag(
    nodes: list[Node],
    dict_entries: Any,
    ctx: ToolContext,
    tools: Any = None,
    *,
    approve: Optional[Callable[[Node, dict[str, Any], SignRequest], bool]] = None,
    submit: Optional[Callable[[str, SignRequest], dict[str, Any]]] = None,
    choose: Optional[Callable[[str, list[tuple[str, str]]], Optional[str]]] = None,
    verify_receipt: bool = True,
    check: bool = True,
    preview: bool = False,
    show_preview: Optional[Callable[[Node, dict[str, Any], SignRequest, dict[str, Any]], None]] = None,
    policy_verify: bool = True,
    origin_rules: bool = True,
    masked_prompt: Optional[str] = None,
    search_name_consent: Optional[Iterable[str]] = None,
    ask_before_every: bool = False,
    on_node: Optional[Callable[[str, str, Any], None]] = None,
    check_cancelled: Optional[Callable[[], None]] = None,
) -> RunReport:
    """Validate, pre-flight, and execute a DAG with full policy enforcement."""
    if not isinstance(ctx.run_id, str) or not ctx.run_id.strip():
        raise ModuleError(MOD, "missing_run_id", "ctx.run_id must be a non-empty string")
    effective_check_cancelled: Optional[Callable[[], None]] = check_cancelled
    if effective_check_cancelled is None and isinstance(ctx.config, dict):
        cfg_check = ctx.config.get("check_cancelled")
        if callable(cfg_check):
            effective_check_cancelled = cfg_check
    if ctx.rpc is not None and not isinstance(ctx.rpc, SyncedRpcClient):
        cfg = ctx.config if isinstance(ctx.config, dict) else {}
        sync_timeout = max(0.0, float(cfg.get("rpc_sync_timeout_s", RPC_SYNC_TIMEOUT_SECONDS)))
        sync_interval = max(0.0, float(cfg.get("rpc_sync_poll_interval_s", RPC_SYNC_POLL_INTERVAL_SECONDS)))
        ctx = replace(
            ctx,
            rpc=SyncedRpcClient(
                ctx.rpc,
                timeout=sync_timeout,
                interval=sync_interval,
                check_cancelled=effective_check_cancelled,
            ),
        )
    elif isinstance(ctx.rpc, SyncedRpcClient) and ctx.rpc.check_cancelled is None and effective_check_cancelled is not None:
        ctx.rpc.check_cancelled = effective_check_cancelled
    auto_approver = _get_auto_approver(ctx)
    tools = tools if tools is not None else default_tools()
    consented_search_nodes: frozenset[str] = frozenset(search_name_consent or ())

    if check:
        known_spenders = default_spenders() | {
            k.strip().lower() for k in ctx.spenders if isinstance(k, str) and k.strip()
        }
        check_dag(
            nodes,
            dict_entries,
            tools,
            known_spenders=known_spenders,
            enabled_tools=ctx.policy.enabled_tools,
            attachments=set(ctx.attachments),
            search_name_consent=consented_search_nodes,
            origin_rules=origin_rules,
        )

    preflight_values = preflight(nodes, dict_entries, ctx, tools, choose=choose)
    d = dict_map(dict_entries, default_origins={"doc"})
    user_currencies = tuple(
        str(entry.value).strip()
        for ph, entry in d.items()
        if ph.startswith("<currency_")
        and "user" in (entry.origins or ())
        and isinstance(entry.value, str)
        and entry.value.strip()
    )
    if user_currencies and "_user_currencies" not in ctx.config:
        ctx.config["_user_currencies"] = user_currencies
    by_id = {n.id: n for n in nodes}
    sched = Scheduler(nodes)
    cap_ledger = CapLedger(ctx.policy)
    rep = RunReport(run_id=ctx.run_id, preview=bool(preview))

    def _tell(nid: str, status: str, output: Any = None) -> None:
        if on_node is None:
            return
        on_node(nid, status, None if status == "running" else output)

    preview_state = PreviewState(ctx) if preview else None
    output_values: dict[str, Value] = {}
    cond_branch_causes: dict[str, tuple[dict[str, Any], ...]] = {}
    effective_masked_prompt: Optional[str] = (
        masked_prompt
        if isinstance(masked_prompt, str)
        else (
            ctx.config.get("_masked_prompt")
            if isinstance(ctx.config, dict) and isinstance(ctx.config.get("_masked_prompt"), str)
            else None
        )
    )

    for nid, val in preflight_values.items():
        output_values[nid] = val
        rep.outputs[nid] = val.value
        rep.status[nid] = "ok"
        rep.order.append(nid)
        _tell(nid, "running")
        _tell(nid, "ok", val.value)
        sched.finish(nid, "ok")

    def cancel_run(nid: str, err: ModuleError, status: str = "failed", extra_id: Optional[str] = None) -> None:
        if extra_id is not None:
            rep.status[extra_id] = status
            _tell(extra_id, status, rep.outputs.get(extra_id))
        rep.status[nid] = status
        _tell(nid, status, rep.outputs.get(nid))
        rep.errors.append(err.to_dict())
        rep.cancelled = True
        rep.cancel_reason = err.code
        sched.finish(nid, "cancel")

    while True:
        ready = sched.ready()
        if not ready:
            break
        non_sign = [i for i in ready if not _is_sign(by_id[i], tools)]
        nid = non_sign[0] if non_sign else ready[0]
        node = by_id[nid]
        rep.order.append(nid)
        _tell(nid, "running")

        try:
            # Stop, a page reload or a wallet change ends the run before the next step,
            # including non-signing steps (web, cloud model) after a broadcast.
            if callable(effective_check_cancelled):
                effective_check_cancelled()
            pc = parse_call(node.call)
            if ctx.policy.enabled_tools is not None and pc.tool not in ctx.policy.enabled_tools:
                raise ModuleError(
                    MOD,
                    "tool_disabled",
                    f"tool {pc.tool!r} is disabled by policy.enabled_tools",
                    {"node_id": nid, "tool": pc.tool},
                )
            vals = [
                _resolve_arg(
                    node,
                    a,
                    d,
                    output_values,
                    tag_untrusted=(pc.tool == "ask_user"),
                    allow_placeholders=not (
                        (pc.tool in ("doc_search", "websearch") and pos == 2)
                        or (pc.tool == "product_info" and pos == 0)
                    ),
                )
                for pos, a in enumerate(pc.args)
            ]
            tool = tools.get(pc.tool)
            if node.type in ("math", "cond"):
                raw_args: dict[str, Any] = {
                    "left": vals[0].value,
                    "op": pc.op,
                    "right": vals[1].value if len(vals) > 1 else None,
                }
                arg_values: dict[str, Value] = {}
            else:
                arg_values = {s.name: vals[pos] for pos, _a, s in bind_tool_args(tool.spec, pc.args)}
                raw_args = {name: val.value for name, val in arg_values.items()}
            if (
                preview_state is not None
                and node.type == "tool"
                and pc.tool == "get_bal"
                and isinstance(raw_args.get("token"), str)
                and preview_state.has_changed_balance(raw_args["token"])
            ):
                bal_sym = raw_args["token"].strip().upper()
                bal_val, _ = preview_state.get_balance(nid, bal_sym, tools)
                result = ToolResult(
                    tool="get_bal",
                    value=bal_val,
                    trusted=False,
                    origins={"chain"},
                    meta={"symbol": bal_sym, "about": True, "preview": True},
                )
            else:
                if pc.tool == "websearch":
                    source_val = arg_values.get("source")
                    if (
                        source_val is not None
                        and source_val.meta.get("has_name_placeholder")
                        and nid not in consented_search_nodes
                    ):
                        raise_name_in_query()
                    if isinstance(raw_args.get("source"), str) and effective_masked_prompt:
                        dict_names = [
                            entry.value
                            for entry in d.values()
                            if _NAME_PLACEHOLDER_RE.fullmatch(entry.placeholder)
                            and isinstance(entry.value, str)
                            and entry.value.strip()
                        ]
                        candidate_names = [*dict_names, *(ctx.address_book or {}).keys()]
                        check_no_names_in_source(
                            raw_args["source"],
                            candidate_names,
                            masked_prompt=effective_masked_prompt,
                        )
                result = tool.run(raw_args, ctx)
        except ModuleError as e:
            if (
                e.code == "not_in_source"
                and tool.spec.name == "doc_search"
                and str(raw_args.get("type", "")).strip().lower() == "yes_no"
                and e.details.get("reason") == "not_found"
                and not any(nid in other.parents for other in nodes)
            ):
                result = ToolResult(
                    tool="doc_search",
                    value="no",
                    trusted=False,
                    origins={"doc"},
                    meta={
                        "source": raw_args.get("source"),
                        "type": "yes_no",
                        "description": raw_args.get("description", ""),
                        "not_found_as_no": True,
                    },
                )
            else:
                cancel_run(nid, e)
                continue
        except Exception as e:
            cancel_run(nid, ModuleError(MOD, "tool_exception", repr(e), {"node_id": nid}))
            continue

        if node.type == "cond":
            cond_val = bool(result.value)
            output_values[nid] = from_tool_result(result, tool.spec, vals)
            cond_causes = _merge_tuple_items(*(v.meta.get("doc_web_causes") for v in vals))
            if cond_causes:
                cond_branch_causes[nid] = cond_causes
            rep.outputs[nid] = cond_val
            rep.status[nid] = "true" if cond_val else "false"
            _tell(nid, rep.status[nid], cond_val)
            sched.finish(nid, rep.status[nid])
            continue

        if node.type == "tool" and tool.spec.exec_class == "sign":
            if result.sign_request is None:
                cancel_run(nid, ModuleError(MOD, "no_sign_request", "sign tool returned no request", {"node_id": nid}))
                continue

            pre_steps: list[tuple[str, str, Node, dict[str, Value], SignRequest]] = []
            step_assumes = _preview_ancestor_steps(node.parents, by_id, preview_state) if preview_state is not None else []
            step_not_checked: list[int] = []

            if result.reset_sign_request is not None:
                tok_v = arg_values.get("token")
                if tok_v is not None:
                    spender_v = (
                        arg_values["spender"]
                        if "spender" in arg_values
                        else Value(value="permit2", origins=frozenset({"address_book"}), trusted=True)
                    )
                    skip_reset = False
                    if preview_state is not None:
                        spender_addr = str(result.sign_request.display.get("spender") or spender_v.value)
                        chg_val, chg_by = preview_state.get_changed_allowance(str(tok_v.value), spender_addr)
                        if chg_val is not None:
                            if chg_by is not None:
                                step_assumes.append(chg_by)
                            if chg_val == 0:
                                skip_reset = True
                    if not skip_reset:
                        pre_steps.append(
                            _make_reset_pre_step(
                                nid,
                                node.parents,
                                tok_v,
                                spender_v,
                                result.reset_sign_request,
                            )
                        )

            if pc.tool in ("swap", "swap_and_send"):
                approve_id = f"{nid}.approve"
                try:
                    if preview_state is not None:
                        info = result.meta.get("needs_allowance") if isinstance(result.meta, dict) else None
                        if isinstance(info, dict) and info.get("token") and info.get("spender") and info.get("amount") is not None:
                            chg_val, chg_by = preview_state.get_changed_allowance(
                                str(info["token"]), str(info["spender"])
                            )
                            if chg_val is not None:
                                if chg_by is not None:
                                    step_assumes.append(chg_by)
                                needed_raw = int(info["amount"])
                                if chg_val >= needed_raw:
                                    needed = None
                                else:
                                    tok = ctx.tokens.get(str(info["token"]), ctx.chain_id)
                                    needed = {
                                        "token": tok.symbol,
                                        "spender": str(info["spender"]),
                                        "amount": ctx.tokens.from_base_units(needed_raw, tok),
                                    }
                            else:
                                needed = approval_needed(ctx, result)
                        else:
                            needed = approval_needed(ctx, result)
                    else:
                        needed = approval_needed(ctx, result)
                    if needed is not None:
                        if ctx.policy.enabled_tools is not None and "approve" not in ctx.policy.enabled_tools:
                            raise ModuleError(
                                MOD,
                                "tool_disabled",
                                "tool 'approve' is disabled by policy.enabled_tools",
                                {"node_id": approve_id, "tool": "approve"},
                            )
                        approve_tool = tools.get("approve")
                        approve_res = approve_tool.run(needed, ctx)
                        if approve_res.sign_request is None:
                            raise ModuleError(
                                MOD,
                                "no_sign_request",
                                "approve tool returned no request",
                                {"node_id": approve_id},
                            )
                        from_v = arg_values["from"]
                        amt_v = arg_values["amount"]
                        approve_arg_values = {
                            "token": Value(
                                value=needed["token"],
                                origins=from_v.origins,
                                trusted=from_v.trusted,
                                meta=dict(from_v.meta),
                            ),
                            "spender": Value(
                                value=needed["spender"],
                                origins=frozenset({"address_book"}),
                                trusted=True,
                            ),
                            "amount": Value(
                                value=needed["amount"],
                                origins=amt_v.origins,
                                trusted=amt_v.trusted,
                                meta=dict(amt_v.meta),
                            ),
                        }
                        if approve_res.reset_sign_request is not None:
                            pre_steps.append(
                                _make_reset_pre_step(
                                    approve_id,
                                    node.parents,
                                    approve_arg_values["token"],
                                    approve_arg_values["spender"],
                                    approve_res.reset_sign_request,
                                )
                            )
                        approve_node = Node(
                            id=approve_id,
                            type="tool",
                            call=f"approve({needed['token']}, {needed['spender']}, {needed['amount']})",
                            parents=list(node.parents),
                        )
                        pre_steps.append(
                            (approve_id, "approve", approve_node, approve_arg_values, approve_res.sign_request)
                        )
                except ModuleError as e:
                    cancel_run(nid, e)
                    continue
                except Exception as e:
                    cancel_run(
                        nid,
                        ModuleError(MOD, "tool_exception", repr(e), {"node_id": nid}),
                    )
                    continue

            branch_causes = _collect_branch_causes(nid, by_id, cond_branch_causes, rep.status)
            pre_failed = False
            for step_id, step_tool_name, step_node, step_arg_values, step_sr in pre_steps:
                rep.order.insert(-1, step_id)
                _tell(step_id, "running")
                try:
                    _run_signing_step(
                        step_id,
                        step_tool_name,
                        step_node,
                        step_arg_values,
                        step_sr,
                        ctx,
                        tools,
                        cap_ledger,
                        auto_approver,
                        approve,
                        submit,
                        verify_receipt,
                        rep,
                        branch_causes=branch_causes,
                        preview_state=preview_state,
                        show_preview=show_preview,
                        assumes_steps=step_assumes,
                        not_checked_steps=step_not_checked,
                        policy_verify=policy_verify,
                        origin_rules=origin_rules,
                        ask_before_every=ask_before_every,
                        check_cancelled=effective_check_cancelled,
                    )
                    _tell(step_id, rep.status.get(step_id, "ok"), rep.outputs.get(step_id))
                except _StepDenied:
                    cancel_run(
                        nid,
                        ModuleError(MOD, "denied", "user denied signing", {"node_id": step_id}),
                        status="denied",
                        extra_id=step_id,
                    )
                    pre_failed = True
                    break
                except ModuleError as e:
                    cancel_run(nid, e, extra_id=step_id)
                    pre_failed = True
                    break
                except Exception as e:
                    cancel_run(
                        nid,
                        ModuleError(MOD, "tool_exception", repr(e), {"node_id": step_id}),
                        extra_id=step_id,
                    )
                    pre_failed = True
                    break

            if pre_failed:
                continue

            if preview_state is not None:
                for pre_id, *_ in pre_steps:
                    if pre_id in preview_state.step_id_to_num:
                        step_assumes.append(preview_state.step_id_to_num[pre_id])

            try:
                receipt = _run_signing_step(
                    nid,
                    pc.tool,
                    node,
                    arg_values,
                    result.sign_request,
                    ctx,
                    tools,
                    cap_ledger,
                    auto_approver,
                    approve,
                    submit,
                    verify_receipt,
                    rep,
                    branch_causes=branch_causes,
                    preview_state=preview_state,
                    show_preview=show_preview,
                    assumes_steps=step_assumes,
                    not_checked_steps=step_not_checked,
                    policy_verify=policy_verify,
                    origin_rules=origin_rules,
                    ask_before_every=ask_before_every,
                    check_cancelled=effective_check_cancelled,
                )
                _tell(nid, rep.status.get(nid, "ok"), rep.outputs.get(nid))
            except _StepDenied:
                cancel_run(nid, ModuleError(MOD, "denied", "user denied signing", {"node_id": nid}), status="denied")
                continue
            except ModuleError as e:
                cancel_run(nid, e)
                continue
            except Exception as e:
                cancel_run(nid, ModuleError(MOD, "tool_exception", repr(e), {"node_id": nid}))
                continue

            output_values[nid] = from_tool_result(
                ToolResult(tool=pc.tool, value=receipt, origins=result.origins),
                tool.spec,
                vals,
            )
            sched.finish(nid, "ok")
        else:
            out_val = from_tool_result(result, tool.spec, vals)
            output_values[nid] = _with_calc_provenance(
                out_val,
                pc=pc,
                node_type=node.type,
                vals=vals,
                result_meta=result.meta if isinstance(result.meta, dict) else {},
                raw_args=raw_args,
                node_id=nid,
            )
            rep.outputs[nid] = result.value
            if result.meta:
                rep.output_meta[nid] = dict(result.meta)
            rep.status[nid] = "ok"
            _tell(nid, "ok", rep.outputs.get(nid))
            sched.finish(nid, "ok")

    for s in sched.strays():
        rep.status[s] = "stray"
        _tell(s, "stray")
    rep.status = dict(sorted(rep.status.items(), key=lambda kv: _status_sort_key(kv[0])))
    if preview_state is not None:
        rep.preview_totals = preview_state.build_totals()
    return rep
