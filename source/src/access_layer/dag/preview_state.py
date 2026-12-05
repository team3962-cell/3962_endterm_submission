"""Per-run preview state table for FIX25 preview runs.

Purpose:
    Track assumed token balances, ERC-20 allowances, gas estimate status,
    step dependencies, and net balance changes across a single preview run.
    Entries load lazily from the chain on first need and are discarded when
    the run ends.

Inputs / Outputs:
    - PreviewState: mutable per-run state used by dag.executor when preview=True.
    - estimate_first_tx_gas(rpc, account, sign_request) -> tuple[str, Optional[Decimal]].

Failure codes:
    - Propagates ModuleError("dag.executor", "bad_balance" | "insufficient_balance", ...)
      from balance checks.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Optional

from ..core import ModuleError, SignRequest, ToolContext
from ..core.tokens import format_amount

MOD = "dag.executor"
_MIN_DISPLAY_FEE_ETH = Decimal("0.000001")
_FEE_SIG_FIGS = 2


def _parse_rpc_int(val: Any) -> Optional[int]:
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


def _parse_nonneg_rpc_int(val: Any) -> Optional[int]:
    parsed = _parse_rpc_int(val)
    if parsed is None or parsed < 0:
        return None
    return parsed


def _safe_rpc_call(rpc: Any, method: str, params: list[Any]) -> Any:
    try:
        return rpc.call(method, params)
    except ModuleError as exc:
        if exc.code == "rpc_behind_wallet":
            raise
        return None
    except Exception:  # noqa: BLE001
        return None


def _read_eip1559_base_fee(rpc: Any) -> Optional[int]:
    history = _safe_rpc_call(rpc, "eth_feeHistory", ["0x1", "latest", []])
    if isinstance(history, dict):
        base_fees = history.get("baseFeePerGas")
        if isinstance(base_fees, list):
            for raw in reversed(base_fees):
                parsed = _parse_nonneg_rpc_int(raw)
                if parsed is not None:
                    return parsed
    block = _safe_rpc_call(rpc, "eth_getBlockByNumber", ["latest", False])
    if isinstance(block, dict):
        return _parse_nonneg_rpc_int(block.get("baseFeePerGas"))
    return None


# Wallets do not use a node's raw suggestion when it is tiny: Sepolia's node reports a base fee of ~8 wei and a
# tip of ~2 wei, while MetaMask asks about 1 gwei per gas (FL-047 hand test: ~$0.05 for a plain send). A reserve
# below what the wallet asks makes a whole-balance send fail, so never estimate under this floor.
MIN_MAX_FEE_PER_GAS_WEI = 3 * 10**9


def estimate_max_fee_per_gas(rpc: Any) -> Optional[int]:
    """Return an EIP-1559 upper fee-per-gas estimate in wei (MetaMask headroom).

    Uses ``2 * baseFee + priorityFee`` from ``eth_feeHistory`` (or latest block's
    ``baseFeePerGas``) and ``eth_maxPriorityFeePerGas``. Falls back to
    ``2 * eth_gasPrice`` when EIP-1559 fee calls are unsupported. Never returns
    less than ``eth_gasPrice``.
    """
    if rpc is None:
        return None
    gas_price = _parse_nonneg_rpc_int(_safe_rpc_call(rpc, "eth_gasPrice", []))
    base_fee = _read_eip1559_base_fee(rpc)
    priority_fee = _parse_nonneg_rpc_int(_safe_rpc_call(rpc, "eth_maxPriorityFeePerGas", []))
    if base_fee is not None and priority_fee is not None:
        max_fee = 2 * base_fee + priority_fee
        if gas_price is not None:
            max_fee = max(max_fee, gas_price)
        return max(max_fee, MIN_MAX_FEE_PER_GAS_WEI)
    if gas_price is not None:
        return max(2 * gas_price, MIN_MAX_FEE_PER_GAS_WEI)
    return None


def format_fee_eth(fee_eth: Decimal) -> str:
    """Format a non-negative ETH fee estimate to a few significant digits."""
    if fee_eth <= 0:
        return "0"
    exp = fee_eth.adjusted() - (_FEE_SIG_FIGS - 1)
    rounded = fee_eth.quantize(Decimal(1).scaleb(exp), rounding=ROUND_HALF_UP)
    return format_amount(rounded)


def format_fee_line(fee_eth: Decimal) -> str:
    """Format the preview/card network fee line as an upper estimate."""
    if fee_eth <= 0:
        return "Network fee: up to about 0 ETH"
    if fee_eth < _MIN_DISPLAY_FEE_ETH:
        return "Network fee: under 0.000001 ETH"
    return f"Network fee: up to about {format_fee_eth(fee_eth)} ETH"


# Fixed gas limits used instead of eth_estimateGas so previews and pre-card ETH sends
# never leak the unsigned transaction (recipient, value, calldata) to the RPC (FIX71 E-4).
PLAIN_ETH_SEND_GAS = 21_000
PREVIEW_CONTRACT_CALL_GAS = 120_000


def _is_plain_eth_send(tx: dict[str, Any]) -> bool:
    raw_data = tx.get("data")
    if raw_data is None:
        return True
    if isinstance(raw_data, str):
        return raw_data.strip().lower() in ("", "0x")
    return False


def estimate_first_tx_gas(
    rpc: Any,
    account: Optional[str],
    sign_request: SignRequest,
) -> tuple[str, Optional[Decimal]]:
    """Estimate fee once for the first previewed transaction step (and plain ETH gas reserve).

    Uses ``PLAIN_ETH_SEND_GAS`` (21,000) for plain ETH transfers (``data`` empty or ``"0x"``)
    and ``PREVIEW_CONTRACT_CALL_GAS`` (120,000) for contract calls rather than calling
    ``eth_estimateGas`` with the real unsigned transaction.
    """
    if rpc is None or not account or not sign_request.tx:
        return "Network fee: could not be estimated", None
    gas_used = PLAIN_ETH_SEND_GAS if _is_plain_eth_send(sign_request.tx) else PREVIEW_CONTRACT_CALL_GAS
    max_fee_per_gas = estimate_max_fee_per_gas(rpc)
    if max_fee_per_gas is None or max_fee_per_gas < 0:
        return "Network fee: could not be estimated", None
    fee_eth = Decimal(gas_used * max_fee_per_gas) / Decimal(10**18)
    return format_fee_line(fee_eth), fee_eth


class PreviewState:
    """In-memory assumed balances and allowances for a single preview run."""

    def __init__(self, ctx: ToolContext) -> None:
        self.ctx = ctx
        self.balances: dict[str, Decimal] = {}
        self.balance_changed_by: dict[str, int] = {}
        self.approx_tokens: set[str] = set()
        self.allowances: dict[tuple[str, str], int] = {}
        self.allowance_changed_by: dict[tuple[str, str], int] = {}
        self.from_allowances: dict[tuple[str, str], int] = {}
        self.from_allowance_changed_by: dict[tuple[str, str], int] = {}
        self.step_descriptions: dict[int, str] = {}
        self.step_id_to_num: dict[str, int] = {}
        self.user_deltas: dict[str, Decimal] = {}
        self.user_approx: set[str] = set()
        self.recipient_deltas: dict[str, dict[str, Decimal]] = {}
        self.recipient_approx: dict[str, set[str]] = {}
        self.recipient_labels: dict[str, str] = {}
        for label, addr in (ctx.address_book or {}).items():
            if isinstance(addr, str) and addr.strip():
                self.recipient_labels.setdefault(addr.strip().lower(), label)
        self.gas_estimated_done: bool = False
        self.gas_fee_eth: Optional[Decimal] = None
        self.step_count: int = 0
        self.has_swap: bool = False

    def next_step_number(self) -> int:
        self.step_count += 1
        return self.step_count

    def get_balance(self, step_id: str, sym: str, tools: Any) -> tuple[Decimal, Optional[int]]:
        """Return (balance, changed_by_step_num_or_None), loading from chain lazily."""
        key = sym.strip().upper()
        if key in self.balances:
            return self.balances[key], self.balance_changed_by.get(key)
        bal_res = tools.get("get_bal").run({"token": key}, self.ctx)
        raw_bal = bal_res.value
        if isinstance(raw_bal, bool) or raw_bal is None:
            raise ModuleError(MOD, "bad_balance", f"invalid get_bal output {raw_bal!r}", {"node_id": step_id})
        try:
            bal = raw_bal if isinstance(raw_bal, Decimal) else Decimal(str(raw_bal))
        except (InvalidOperation, ValueError) as exc:
            raise ModuleError(MOD, "bad_balance", f"non-decimal get_bal output {raw_bal!r}", {"node_id": step_id}) from exc
        if not bal.is_finite():
            raise ModuleError(MOD, "bad_balance", f"non-finite get_bal output {raw_bal!r}", {"node_id": step_id})
        self.balances[key] = bal
        return bal, None

    def has_changed_balance(self, sym: str) -> bool:
        return sym.strip().upper() in self.balance_changed_by

    def get_changed_allowance(self, sym: str, spender: str) -> tuple[Optional[int], Optional[int]]:
        """Return (allowance_base_units, changed_by_step_num) if set by an earlier preview step."""
        key = (sym.strip().upper(), spender.strip().lower())
        if key in self.allowances:
            return self.allowances[key], self.allowance_changed_by.get(key)
        return None, None

    def _add_user_delta(self, sym: str, delta: Decimal, *, approx: bool = False) -> None:
        key = sym.strip().upper()
        self.user_deltas[key] = self.user_deltas.get(key, Decimal(0)) + delta
        if approx:
            self.user_approx.add(key)

    def _add_recipient_delta(self, recipient: str, sym: str, delta: Decimal, *, approx: bool = False) -> None:
        key = sym.strip().upper()
        low = recipient.strip().lower()
        if low not in self.recipient_labels:
            self.recipient_labels[low] = recipient
        tok_map = self.recipient_deltas.setdefault(low, {})
        tok_map[key] = tok_map.get(key, Decimal(0)) + delta
        if approx:
            self.recipient_approx.setdefault(low, set()).add(key)

    def _adjust_balance(self, sym: str, delta: Decimal, step_num: int, tools: Any, step_id: str, *, approx: bool = False) -> None:
        key = sym.strip().upper()
        if key not in self.balances and self.ctx.rpc is not None:
            try:
                self.get_balance(step_id, key, tools)
            except ModuleError:
                self.balances[key] = Decimal(0)
        else:
            self.balances.setdefault(key, Decimal(0))
        self.balances[key] = self.balances[key] + delta
        self.balance_changed_by[key] = step_num
        if approx:
            self.approx_tokens.add(key)

    def record_step(
        self,
        *,
        step_num: int,
        step_id: str,
        tool_name: str,
        arg_values: dict[str, Any],
        sign_request: SignRequest,
        summary_title: str,
        tools: Any,
    ) -> None:
        """Update assumed balances/allowances after a previewed signing step."""
        self.step_id_to_num[step_id] = step_num
        self.step_descriptions[step_num] = summary_title
        display = sign_request.display if isinstance(sign_request.display, dict) else {}
        acct_low = (self.ctx.account or "").strip().lower()

        if tool_name == "send":
            sym = str(display.get("token") or arg_values["token"].value).strip().upper()
            amt = Decimal(str(display.get("amount") or arg_values["amount"].value))
            recip = str(display.get("recipient") or arg_values["to"].value)
            self._adjust_balance(sym, -amt, step_num, tools, step_id)
            self._add_user_delta(sym, -amt)
            if recip.strip().lower() != acct_low:
                self._add_recipient_delta(recip, sym, amt)
            else:
                self._adjust_balance(sym, amt, step_num, tools, step_id)
                self._add_user_delta(sym, amt)
            return

        if tool_name in ("swap", "swap_and_send"):
            self.has_swap = True
            from_tok = str(display.get("from_token") or arg_values["from"].value).strip().upper()
            to_tok = str(display.get("to_token") or arg_values["to"].value).strip().upper()
            amt_in = Decimal(str(display.get("amount_in") or arg_values["amount"].value))
            raw_quote = display.get("quoted_amount_out")
            quoted_out = Decimal(str(raw_quote)) if raw_quote is not None else None
            self._adjust_balance(from_tok, -amt_in, step_num, tools, step_id)
            self._add_user_delta(from_tok, -amt_in)
            if quoted_out is not None:
                recip = str(display.get("recipient") or "")
                if tool_name == "swap" or (recip and recip.strip().lower() == acct_low):
                    self._adjust_balance(to_tok, quoted_out, step_num, tools, step_id, approx=True)
                    self._add_user_delta(to_tok, quoted_out, approx=True)
                elif recip:
                    self._add_recipient_delta(recip, to_tok, quoted_out, approx=True)
            return

        if tool_name == "approve":
            sym = str(display.get("token") or arg_values["token"].value).strip().upper()
            spender = str(display.get("spender") or arg_values["spender"].value).strip().lower()
            raw_base = display.get("amount_base_units")
            if raw_base is not None:
                base_val = int(raw_base)
            else:
                tok = self.ctx.tokens.get(sym, self.ctx.chain_id)
                base_val = self.ctx.tokens.to_base_units(Decimal(str(arg_values["amount"].value)), tok)
            self.allowances[(sym, spender)] = base_val
            self.allowance_changed_by[(sym, spender)] = step_num
            return

        if tool_name in ("revoke_allowance", "reset_allowance"):
            sym = str(display.get("token") or arg_values["token"].value).strip().upper()
            spender = str(display.get("spender") or arg_values["spender"].value).strip().lower()
            self.allowances[(sym, spender)] = 0
            self.allowance_changed_by[(sym, spender)] = step_num
            return

        if tool_name in ("transferfrom", "permit2_transferfrom"):
            sym = str(display.get("token") or arg_values["token"].value).strip().upper()
            from_addr = str(display.get("from") or arg_values["from"].value).strip().lower()
            to_addr = str(display.get("to") or arg_values["to"].value).strip()
            amt = Decimal(str(display.get("amount") or arg_values["amount"].value))
            raw_base = display.get("amount_base_units")
            # Only an ERC-20 transferFrom uses the tracked ERC-20 allowance; Permit2 keeps its own.
            if raw_base is not None and tool_name == "transferfrom":
                base_val = int(raw_base)
                prev = self.from_allowances.get((sym, from_addr))
                if prev is not None:
                    self.from_allowances[(sym, from_addr)] = max(0, prev - base_val)
                    self.from_allowance_changed_by[(sym, from_addr)] = step_num
            if to_addr.lower() == acct_low:
                self._adjust_balance(sym, amt, step_num, tools, step_id)
                self._add_user_delta(sym, amt)
            else:
                self._add_recipient_delta(to_addr, sym, amt)
            return

    def build_totals(self) -> list[str]:
        """Build closing plain-text total lines from net table changes."""
        if self.step_count == 0:
            return []
        lines: list[str] = []
        you_parts: list[str] = []
        for sym, delta in self.user_deltas.items():
            if delta == 0:
                continue
            sign = "+" if delta > 0 else "-"
            prefix = "about " if sym in self.user_approx else ""
            you_parts.append(f"{prefix}{sign}{format_amount(abs(delta))} {sym}")
        if self.gas_fee_eth is not None and self.gas_fee_eth > 0:
            if self.gas_fee_eth < _MIN_DISPLAY_FEE_ETH:
                you_parts.append("under -0.000001 ETH network fee")
            else:
                you_parts.append(f"up to about -{format_fee_eth(self.gas_fee_eth)} ETH network fee")
        if you_parts:
            lines.append(f"You: {', '.join(you_parts)}")
        else:
            lines.append("You: no balance change")

        for recip_low, tok_map in self.recipient_deltas.items():
            parts: list[str] = []
            approx_set = self.recipient_approx.get(recip_low, set())
            for sym, delta in tok_map.items():
                if delta <= 0:
                    continue
                prefix = "about " if sym in approx_set else ""
                parts.append(f"{prefix}+{format_amount(delta)} {sym}")
            if parts:
                label = self.recipient_labels.get(recip_low, recip_low)
                lines.append(f"{label}: {', '.join(parts)}")
        return lines
