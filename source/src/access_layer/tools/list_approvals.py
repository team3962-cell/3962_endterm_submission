"""list_approvals(period, kind, count?): approvals and permits the user gave through this app.

Reads the app's own record (core/approval_record.py), not the chain: the chain cannot list every
allowance, and a signed permit that was never used is not on the chain at all. Read tool, no RPC.

  period: 'day' | 'week' | 'month' | 'year' | 'all'
  kind:   'all' | 'approve' (ERC-20 approve and revoke) | 'permit' (EIP-2612) | 'permit2'
  count:  how many periods back (a number the user typed, e.g. "last 3 days"); default 1
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from types import SimpleNamespace
from typing import Any

from ..core.approval_record import KIND_FILTERS, PERIOD_SECONDS, describe_entries
from ..core import ArgSpec, ToolContext, ToolResult, ToolSpec
from ..core.tokens import chain_name
from .base import TOOLS, Tool

_PERIOD_WORDS = {"day": "day", "week": "week", "month": "month", "year": "year"}
_KIND_WORDS = {
    "all": "approvals and permits",
    "approve": "approvals",
    "permit": "permits",
    "permit2": "Permit2 approvals and permits",
}


class ListApprovalsTool(Tool):
    spec = ToolSpec(
        name="list_approvals",
        exec_class="read",
        output_trusted=False,  # shown to the user only; no tool accepts output:list_approvals
        description="Approvals, permits and Permit2 permissions the user gave through this app, by time.",
        args=[
            ArgSpec(name="period", accepted=["string"],
                    description="'day', 'week', 'month', 'year' or 'all'"),
            ArgSpec(name="kind", accepted=["string"],
                    description="'all', 'approve', 'permit' or 'permit2'"),
            ArgSpec(name="count", accepted=["number"], optional=True,
                    description="how many periods back, from the user's number (\"last 3 days\")"),
        ],
    )

    def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.check_args(args)
        period = str(args["period"]).strip().lower()
        kind = str(args["kind"]).strip().lower()
        if period not in PERIOD_SECONDS:
            raise self.error("bad_period", f"period must be one of {sorted(PERIOD_SECONDS)}, got {period!r}")
        if kind not in KIND_FILTERS:
            raise self.error("bad_kind", f"kind must be one of {sorted(KIND_FILTERS)}, got {kind!r}")
        count = 1
        if args.get("count") is not None:
            try:
                dec = Decimal(str(args["count"]).strip())
            except (InvalidOperation, ValueError):
                raise self.error("bad_count", f"count must be a whole number, got {args['count']!r}") from None
            if dec != dec.to_integral_value() or not 1 <= dec <= 3650:
                raise self.error("bad_count", f"count must be a whole number from 1 to 3650, got {args['count']!r}")
            count = int(dec)

        record = ctx.config.get("approval_record")
        if record is None:
            raise self.error("no_record", "this app has no approvals record (it needs a settings folder with a .env)")
        entries = record.query(period=period, count=count, kind=kind, owner=ctx.account, chain_id=ctx.chain_id)

        what = _KIND_WORDS[kind]
        if period == "all":
            span = "so far"
        else:
            unit = _PERIOD_WORDS[period]
            span = f"in the last {unit}" if count == 1 else f"in the last {count} {unit}s"
        network = chain_name(ctx.chain_id)
        if not entries:
            text = f"No {what} given through this app {span} on {network}."
        else:
            dn = ctx.config.get("display_names")
            if dn is None:
                from ..app.display_names import DisplayNames  # noqa: PLC0415

                exchange_options = []
                ex_router = ctx.config.get("exchange_router")
                ex_label = ctx.config.get("exchange_label")
                if isinstance(ex_router, str) and isinstance(ex_label, str) and ex_router.strip() and ex_label.strip():
                    exchange_options.append(
                        SimpleNamespace(router=ex_router.strip(), label=ex_label.strip(), chain_id=ctx.chain_id)
                    )
                dn = DisplayNames.build(
                    address_book=ctx.address_book,
                    wallet_address=ctx.account,
                    chain_id=ctx.chain_id,
                    exchange_options=exchange_options,
                    spenders=ctx.spenders,
                    tokens=ctx.tokens,
                )
            lines = describe_entries(
                entries,
                format_spender=lambda addr: dn.format_address(addr, with_address=True),
            )
            # "1 approval and permit", not "1 approvals and permits" (FL-086).
            shown = what if len(entries) != 1 else what.replace("approvals", "approval").replace("permits", "permit")
            text = f"{len(entries)} {shown} given through this app {span} on {network}:\n" + "\n".join(
                f"- {line}" for line in lines
            )
        return ToolResult(
            tool=self.spec.name,
            value=text,
            trusted=False,
            meta={"count": len(entries), "period": period, "kind": kind, "periods": count},
        )


TOOLS.register("list_approvals")(ListApprovalsTool())
