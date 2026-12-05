"""DAG executor (addendum 7.1, 7.2, 7.6).

Purpose:
    Execute statically validated DAGs with pre-flight contact resolution, provenance/trust
    tracking, allowance auto-approval insertion, spending caps, balance pre-checks,
    template summaries, session auto-approval, on-chain receipt checks, and cancel-on-failure.

Inputs / Outputs:
    - RunReport: structured execution report (run_id, status, outputs, errors, order,
      cancelled, cancel_reason, summaries, auto_approved).
    - run_dag(nodes, dict_entries, ctx, tools=None, *, approve=None, submit=None,
              choose=None, verify_receipt=True, check=True) -> RunReport

Failure codes:
    - Raises ModuleError("dag.executor", "missing_run_id" | "bad_auto_approver", ...) before execution,
      or propagates static-check / pre-flight ModuleErrors.
    - Node/signing failures cancel the run and populate RunReport.errors, cancelled=True, cancel_reason.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Iterable, Optional

from pydantic import BaseModel, Field

from ..core import ModuleError, SignRequest, ToolContext, ToolResult, parse_marker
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
from ..tools.websearch import check_no_names_in_source, raise_name_in_query
from .models import Arg, DictEntry, Node, node_num
from .parser import parse_call
from .preflight import preflight
from .preview_state import PreviewState, estimate_first_tx_gas
from .scheduler import Scheduler
from .static_checks import check_dag, default_spenders, default_tools, dict_map

MOD = "dag.executor"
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


def _classify_non_success_tx(step_id: str, receipt: Any, ctx: ToolContext) -> bool:
    """Inspect a non-success signing result; return True iff RPC shows mined status == 1.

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

    tx = ctx.rpc.call("eth_getTransactionByHash", [tx_hash])
    tx_receipt = ctx.rpc.call("eth_getTransactionReceipt", [tx_hash])
    if isinstance(tx_receipt, dict):
        status_int = _parse_rpc_int(tx_receipt.get("status"))
        if status_int == 1:
            return True
        raise ModuleError(
            MOD,
            "tx_reverted",
            "The transaction was mined but reverted. Nothing was transferred.",
            {"node_id": step_id, "hash": tx_hash, "receipt": receipt, "tx_receipt": tx_receipt},
        )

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

    sender = tx.get("from")
    if not isinstance(sender, str) or not sender.strip():
        sender = ctx.account or ""
    tx_nonce = _parse_rpc_int(tx.get("nonce"))
    acct_nonce = None
    if sender and tx_nonce is not None:
        acct_nonce = _parse_rpc_int(ctx.rpc.call("eth_getTransactionCount", [sender, "latest"]))

    if tx_nonce is not None and acct_nonce is not None and tx_nonce > acct_nonce:
        raise ModuleError(
            MOD,
            "tx_stuck_nonce_gap",
            (
                f"The wallet sent this transaction with nonce {tx_nonce} but the chain expects "
                f"{acct_nonce}, so it will wait for ever. This usually means the local chain was "
                "restarted. In MetaMask: Settings, Advanced, Clear activity tab data, then try again."
            ),
            {
                "node_id": step_id,
                "hash": tx_hash,
                "tx_nonce": tx_nonce,
                "expected_nonce": acct_nonce,
                "receipt": receipt,
            },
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
    elif node_type == "tool" and pc.tool in ("doc_search", "websearch"):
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
    ask_before_every: bool = False,
) -> dict[str, Any]:
    if preview_state is None and submit is None:
        raise ModuleError(
            MOD,
            "no_submit_configured",
            "no submit callback configured for signing step",
            {"node_id": step_id, "tool": step_tool_name},
        )

    spend_kwargs: dict[str, Any] = {
        "account": ctx.account,
        "tokens": ctx.tokens,
        "max_permit_deadline_seconds": ctx.policy.max_permit_deadline_seconds,
    }
    if not policy_verify:
        spend_kwargs["policy_verify"] = False
    sym, spend_amt, spend_rec = spend_of(
        step_tool_name,
        step_arg_values,
        step_sr,
        **spend_kwargs,
    )
    cap_ledger.check(sym, spend_amt, spend_rec)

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
    summary = summarize(
        step_tool_name,
        step_arg_values,
        step_sr,
        **sum_kwargs,
    )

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

        cap_ledger.commit(sym, spend_amt, spend_rec)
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
        )
        if not is_auto and reason:
            if reason.startswith("Over your no-click limit:"):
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

    try:
        receipt = submit(step_id, step_sr_copy)
    except ModuleError:
        raise
    except Exception as exc:
        raise ModuleError(MOD, "submit_error", repr(exc), {"node_id": step_id}) from exc

    if not isinstance(receipt, dict) or receipt.get("status") != "success":
        rep.outputs[step_id] = receipt
        _classify_non_success_tx(step_id, receipt, ctx)

    if step_sr_copy.kind == "transaction" and verify_receipt and ctx.rpc is not None:
        verify_mined(ctx.rpc, receipt.get("hash"), step_sr_copy, ctx.account or "")

    cap_ledger.commit(sym, spend_amt, spend_rec)
    if is_auto:
        auto_approver.commit(sym, spend_amt)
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
    masked_prompt: Optional[str] = None,
    search_name_consent: Optional[Iterable[str]] = None,
    ask_before_every: bool = False,
) -> RunReport:
    """Validate, pre-flight, and execute a DAG with full policy enforcement."""
    if not isinstance(ctx.run_id, str) or not ctx.run_id.strip():
        raise ModuleError(MOD, "missing_run_id", "ctx.run_id must be a non-empty string")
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
        )

    preflight_values = preflight(nodes, dict_entries, ctx, tools, choose=choose)
    d = dict_map(dict_entries, default_origins={"doc"})
    by_id = {n.id: n for n in nodes}
    sched = Scheduler(nodes)
    cap_ledger = CapLedger(ctx.policy)
    rep = RunReport(run_id=ctx.run_id, preview=bool(preview))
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
        sched.finish(nid, "ok")

    def cancel_run(nid: str, err: ModuleError, status: str = "failed", extra_id: Optional[str] = None) -> None:
        if extra_id is not None:
            rep.status[extra_id] = status
        rep.status[nid] = status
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

        try:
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
                    allow_placeholders=not (pc.tool in ("doc_search", "websearch") and pos == 2),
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
                arg_values = {s.name: v for s, v in zip(tool.spec.args, vals)}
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
                        ask_before_every=ask_before_every,
                    )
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
                    ask_before_every=ask_before_every,
                )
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
            sched.finish(nid, "ok")

    for s in sched.strays():
        rep.status[s] = "stray"
    rep.status = dict(sorted(rep.status.items(), key=lambda kv: _status_sort_key(kv[0])))
    if preview_state is not None:
        rep.preview_totals = preview_state.build_totals()
    return rep
