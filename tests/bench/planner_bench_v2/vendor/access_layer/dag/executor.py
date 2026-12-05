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
from typing import Any, Callable, Optional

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
from .models import Arg, DictEntry, Node, node_num
from .parser import parse_call
from .preflight import preflight
from .scheduler import Scheduler
from .static_checks import check_dag, default_spenders, default_tools, dict_map

MOD = "dag.executor"
_INNER = re.compile(r"<([a-z][a-z_]*)_(\d+)>")


class _StepDenied(Exception):
    def __init__(self, step_id: str) -> None:
        super().__init__(step_id)
        self.step_id = step_id


class RunReport(BaseModel):
    run_id: str = ""
    status: dict[str, str] = Field(default_factory=dict)   # ok|true|false|failed|denied|stray
    outputs: dict[str, Any] = Field(default_factory=dict)
    errors: list[dict[str, Any]] = Field(default_factory=list)
    order: list[str] = Field(default_factory=list)
    cancelled: bool = False
    cancel_reason: Optional[str] = None
    summaries: dict[str, dict[str, Any]] = Field(default_factory=dict)
    auto_approved: list[str] = Field(default_factory=list)
    output_meta: dict[str, dict[str, Any]] = Field(default_factory=dict)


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
        return from_dict_entry(d[a.raw])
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

        def sub(m: re.Match[str]) -> str:
            if m.group(1) in ("doc", "paste"):
                raise ModuleError(
                    MOD,
                    "attachment_position",
                    f"attachment {m.group(0)} cannot appear inside a string",
                    {"node_id": node.id},
                )
            if m.group(1) == "output":
                v = out_val(int(m.group(2)), m.group(0))
            else:
                if m.group(0) not in d:
                    raise ModuleError(
                        MOD,
                        "unknown_placeholder",
                        f"{m.group(0)} not in Dict",
                        {"node_id": node.id},
                    )
                v = from_dict_entry(d[m.group(0)])
            embedded.append(v)
            if tag_untrusted and not v.trusted and not _is_chain_marker(v):
                return f"{v.value} ({source_label(v)})"
            return str(v.value)

        text = _INNER.sub(sub, a.raw)
        if not embedded:
            return from_literal(text)
        origins = frozenset().union(*(v.origins for v in embedded))
        trusted = all(v.trusted for v in embedded)
        return Value(value=text, origins=origins, trusted=trusted)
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
) -> dict[str, Any]:
    if submit is None:
        raise ModuleError(
            MOD,
            "no_submit_configured",
            "no submit callback configured for signing step",
            {"node_id": step_id, "tool": step_tool_name},
        )

    sym, spend_amt, spend_rec = spend_of(
        step_tool_name,
        step_arg_values,
        step_sr,
        account=ctx.account,
        tokens=ctx.tokens,
        max_permit_deadline_seconds=ctx.policy.max_permit_deadline_seconds,
    )
    cap_ledger.check(sym, spend_amt, spend_rec)

    if step_tool_name in ("send", "swap", "swap_and_send"):
        _balance_check(step_id, sym, spend_amt, ctx, tools)

    summary = summarize(
        step_tool_name,
        step_arg_values,
        step_sr,
        account=ctx.account,
        tokens=ctx.tokens,
        max_permit_deadline_seconds=ctx.policy.max_permit_deadline_seconds,
    )
    rep.summaries[step_id] = summary

    is_auto, _reason = auto_approver.eligible(step_tool_name, step_arg_values, sym, spend_amt)
    step_sr_copy = step_sr.model_copy(deep=True)
    step_sr_copy.display["summary"] = {
        **summary,
        "lines": list(summary["lines"]),
        "sources": dict(summary["sources"]),
        "auto_approved": bool(is_auto),
    }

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
        if isinstance(receipt, dict) and receipt.get("status") == "rejected":
            raise _StepDenied(step_id)
        raise ModuleError(
            MOD,
            "tx_failed",
            "transaction not successful",
            {"node_id": step_id, "receipt": receipt},
        )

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
) -> RunReport:
    """Validate, pre-flight, and execute a DAG with full policy enforcement."""
    if not isinstance(ctx.run_id, str) or not ctx.run_id.strip():
        raise ModuleError(MOD, "missing_run_id", "ctx.run_id must be a non-empty string")
    auto_approver = _get_auto_approver(ctx)
    tools = tools if tools is not None else default_tools()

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
        )

    preflight_values = preflight(nodes, dict_entries, ctx, tools, choose=choose)
    d = dict_map(dict_entries, default_origins={"doc"})
    by_id = {n.id: n for n in nodes}
    sched = Scheduler(nodes)
    cap_ledger = CapLedger(ctx.policy)
    rep = RunReport(run_id=ctx.run_id)
    output_values: dict[str, Value] = {}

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
            rep.outputs[nid] = cond_val
            rep.status[nid] = "true" if cond_val else "false"
            sched.finish(nid, rep.status[nid])
            continue

        if node.type == "tool" and tool.spec.exec_class == "sign":
            if result.sign_request is None:
                cancel_run(nid, ModuleError(MOD, "no_sign_request", "sign tool returned no request", {"node_id": nid}))
                continue

            pre_steps: list[tuple[str, str, Node, dict[str, Value], SignRequest]] = []

            if result.reset_sign_request is not None:
                tok_v = arg_values.get("token")
                if tok_v is not None:
                    spender_v = arg_values["spender"] if "spender" in arg_values else from_literal("permit2")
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
                            "token": Value(value=needed["token"], origins=from_v.origins, trusted=from_v.trusted),
                            "spender": from_literal(needed["spender"]),
                            "amount": Value(
                                value=needed["amount"],
                                origins=amt_v.origins,
                                trusted=amt_v.trusted,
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
            output_values[nid] = from_tool_result(result, tool.spec, vals)
            rep.outputs[nid] = result.value
            if result.meta:
                rep.output_meta[nid] = dict(result.meta)
            rep.status[nid] = "ok"
            sched.finish(nid, "ok")

    for s in sched.strays():
        rep.status[s] = "stray"
    rep.status = dict(sorted(rep.status.items(), key=lambda kv: _status_sort_key(kv[0])))
    return rep
