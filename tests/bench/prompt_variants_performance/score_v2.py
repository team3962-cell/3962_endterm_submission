#!/usr/bin/env python3
"""Scoring engine for prompt_variants_performance (ported from planner_bench_v3_2_dry).

Imports the CURRENT product from ``src/access_layer`` (no vendor copy) and scores
per-run JSONL records produced by ``run_planner_bench.py``:
  - ``valid``: protocol checks + current ``check_dag`` + structural invariants (or well-formed error)
  - ``correct``: valid AND (graph-isomorphic OR behaviour-equivalent to ``expected`` or an
    ``accept_alternatives`` entry; for error cases, matching error code)
  - ``failure_type``: ok | parse | protocol | protocol_forbidden_topic_lookup |
    static_check:<code> | wrong_structure | false_refusal | missed_refusal |
    wrong_error_code | skipped_required_lookup | too_many_turns | output_limit | infra
"""
from __future__ import annotations

import hashlib
import re
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any

import yaml

BENCH_ROOT = Path(__file__).resolve().parent
REPO_ROOT = BENCH_ROOT.parents[2] # tests/bench/<pkg> -> repo root
SRC_DIR = REPO_ROOT / "source" / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from access_layer.app.app_info import APP_INFO_ID  # noqa: E402
from access_layer.core import ModuleError  # noqa: E402
from access_layer.dag import DictEntry, Node, check_dag, parse_call, parse_dag  # noqa: E402
from access_layer.front.planner import ALLOWED_ERROR_CODES  # noqa: E402

RETRY_MARKER = "Your previous output was invalid"
SIGNING_TOOLS = {
    "send",
    "swap",
    "swap_and_send",
    "approve",
    "permit",
    "revoke_allowance",
    "approve_permit2",
    "sign_permit2_permit",
    "set_permit2_allowance",
    "transferfrom",
    "permit2_transferfrom",
}
COMPLEMENT_OPS = {
    ">": "<=",
    "<=": ">",
    ">=": "<",
    "<": ">=",
    "==": "!=",
    "!=": "==",
}
FLIP_OPS = {
    ">": "<",
    "<": ">",
    ">=": "<=",
    "<=": ">=",
    "==": "==",
    "!=": "!=",
}
OUTPUT_RE = re.compile(r"<output_([1-9][0-9]*)>")
ANY_PH_RE = re.compile(
    r"<(?:name|crypto_address|ens|amount|number|currency|url|doc|output)_[1-9][0-9]*>"
)
ADDR_PH_RE = re.compile(r"<crypto_address_[1-9][0-9]*>")
_TRAILING_NULL_RE = re.compile(r"(?:\s*,\s*null)+\s*\)\s*$", re.IGNORECASE)
CHECK_REG_ARG_RE = re.compile(r"^\s*check_registry\(\s*(<name_[1-9][0-9]*>)\s*\)\s*$")
_REGISTRY_LINE_RE = re.compile(r"^\s*(<name_[1-9][0-9]*>)\s*:\s*(<crypto_address_[1-9][0-9]*>)\s*$")
_STATIC_ERR_RE = re.compile(r"\[dag\.static_checks\]\s+([a-z0-9_]+):")
_FENCE_OPEN_RE = re.compile(r"^```(?:ya?ml)?[ \t]*$", re.IGNORECASE)


def _unwrap_yaml_fence(text: str) -> str:
    stripped = (text or "").strip()
    lines = stripped.splitlines()
    if len(lines) >= 2 and _FENCE_OPEN_RE.match(lines[0].strip()) and lines[-1].strip() == "```":
        inner = "\n".join(lines[1:-1])
        if "```" not in inner:
            return inner
    return stripped


def parse_planner_output(raw_text: str) -> tuple[dict[str, Any] | None, str | None]:
    text = _unwrap_yaml_fence(raw_text)
    if not text:
        return None, "empty_output"
    try:
        parsed = yaml.safe_load(text)
    except Exception as exc:  # noqa: BLE001
        return None, f"parse_error:{exc}"
    if not isinstance(parsed, dict):
        return None, "not_a_mapping"
    return parsed, None


def _strip_quotes(val: str) -> str:
    s = val.strip()
    if len(s) >= 2 and ((s[0] == "'" and s[-1] == "'") or (s[0] == '"' and s[-1] == '"')):
        return s[1:-1].strip()
    return s


def _split_top_level_args(call: str) -> tuple[str, list[str]] | None:
    call = call.strip()
    if "(" not in call or not call.endswith(")"):
        return None
    idx = call.index("(")
    name = call[:idx].strip()
    inner = call[idx + 1 : -1].strip()
    if not inner:
        return name, []
    args: list[str] = []
    cur: list[str] = []
    quote: str | None = None
    escape = False
    for ch in inner:
        if escape:
            cur.append(ch)
            escape = False
            continue
        if ch == "\\" and quote is not None:
            cur.append(ch)
            escape = True
            continue
        if ch in ("'", '"'):
            if quote is None:
                quote = ch
            elif quote == ch:
                quote = None
            cur.append(ch)
            continue
        if ch == "," and quote is None:
            args.append("".join(cur).strip())
            cur = []
            continue
        cur.append(ch)
    if cur:
        args.append("".join(cur).strip())
    return name, args


def _remap_outputs(text: str, id_map: dict[str, str]) -> str:
    def _sub(match: re.Match[str]) -> str:
        pred_id = f"n{match.group(1)}"
        mapped = id_map.get(pred_id, pred_id)
        num = mapped[1:] if mapped.startswith("n") else mapped
        return f"<output_{num}>"

    return OUTPUT_RE.sub(_sub, text)


def _split_math_binary(expr: str, ops: tuple[str, ...]) -> tuple[str, str, str] | None:
    expr = expr.strip()
    for op in ops:
        pat = re.compile(rf"\s*{re.escape(op)}\s*")
        parts = pat.split(expr)
        if len(parts) == 2 and parts[0] and parts[1]:
            return parts[0].strip(), op, parts[1].strip()
    return None


def _normalize_operand(op: str) -> str:
    op = op.strip()
    if len(op) >= 2 and op[0] == '"' and op[-1] == '"':
        return f"'{op[1:-1]}'"
    return op


def _math_expr_equivalent(pred_expr: str, ref_expr: str, is_cond: bool, id_map: dict[str, str]) -> bool:
    p_mapped = _remap_outputs(pred_expr, id_map).strip()
    r_expr = ref_expr.strip()
    if is_cond:
        p_bin = _split_math_binary(p_mapped, (">=", "<=", "==", "!=", ">", "<"))
        r_bin = _split_math_binary(r_expr, (">=", "<=", "==", "!=", ">", "<"))
        if not p_bin or not r_bin:
            return _normalize_operand(p_mapped) == _normalize_operand(r_expr)
        pl, pop, pr = _normalize_operand(p_bin[0]), p_bin[1], _normalize_operand(p_bin[2])
        rl, rop, rr = _normalize_operand(r_bin[0]), r_bin[1], _normalize_operand(r_bin[2])
        if (pl, pop, pr) == (rl, rop, rr):
            return True
        if FLIP_OPS.get(pop) == rop and (pr, pl) == (rl, rr):
            return True
        return False

    p_bin = _split_math_binary(p_mapped, ("+", "-", "*", "/", "^"))
    r_bin = _split_math_binary(r_expr, ("+", "-", "*", "/", "^"))
    if not p_bin and not r_bin:
        return _normalize_operand(p_mapped) == _normalize_operand(r_expr)
    if not p_bin or not r_bin:
        return False
    pl, pop, pr = _normalize_operand(p_bin[0]), p_bin[1], _normalize_operand(p_bin[2])
    rl, rop, rr = _normalize_operand(r_bin[0]), r_bin[1], _normalize_operand(r_bin[2])
    if pop != rop:
        return False
    if (pl, pr) == (rl, rr):
        return True
    if pop in ("+", "*") and (pr, pl) == (rl, rr):
        return True
    return False


def _extract_placeholders(text: str, id_map: dict[str, str] | None = None) -> list[str]:
    mapped = _remap_outputs(text, id_map) if id_map else text
    return sorted(ANY_PH_RE.findall(mapped))


def is_old_doc0_call(call: str) -> bool:
    """Return True if call is the legacy app-info form doc_search(<doc_0>, 'text', ...)."""
    parsed = _split_top_level_args(call)
    if not parsed:
        return False
    tool, args = parsed
    return (
        tool == "doc_search"
        and len(args) >= 2
        and _strip_quotes(args[0]) == APP_INFO_ID
        and _strip_quotes(args[1]) == "text"
    )


def is_app_info_call(call: str) -> bool:
    """Return True for either product_info(question) or legacy doc_search(<doc_0>, 'text', question)."""
    if is_old_doc0_call(call):
        return True
    parsed = _split_top_level_args(call)
    if not parsed:
        return False
    tool, args = parsed
    return tool == "product_info" and len(args) == 1


def _calls_match(pred: Node, ref: Node, id_map: dict[str, str]) -> bool:
    if pred.type != ref.type:
        return False
    if pred.type in ("math", "cond"):
        if not (pred.call.startswith("math(") and pred.call.endswith(")")):
            return False
        if not (ref.call.startswith("math(") and ref.call.endswith(")")):
            return False
        return _math_expr_equivalent(
            pred.call[5:-1], ref.call[5:-1], is_cond=(pred.type == "cond"), id_map=id_map
        )

    if is_app_info_call(pred.call) and is_app_info_call(ref.call):
        return True

    p_split = _split_top_level_args(pred.call)
    r_split = _split_top_level_args(ref.call)
    if not p_split or not r_split:
        return False
    p_tool, p_args = p_split
    r_tool, r_args = r_split
    if p_tool != r_tool:
        return False

    if r_tool == "ask_user" and len(p_args) == 1 and len(r_args) == 1:
        return _extract_placeholders(_strip_quotes(p_args[0]), id_map) == _extract_placeholders(
            _strip_quotes(r_args[0]), None
        )

    if r_tool in ("doc_search", "websearch"):
        if len(p_args) < 2 or len(r_args) < 2:
            return False
        p_src = _strip_quotes(_remap_outputs(p_args[0], id_map))
        r_src = _strip_quotes(r_args[0])
        p_type = _strip_quotes(p_args[1])
        r_type = _strip_quotes(r_args[1])
        if r_tool == "websearch" and not ANY_PH_RE.search(r_src) and not OUTPUT_RE.search(p_src):
            # Free-text search query in the reference (no placeholder, e.g. "current ethereum gas price"):
            # any query wording is accepted, only the answer type must match (4 Dec, natural-prompt set).
            return p_type == r_type
        return p_src == r_src and p_type == r_type

    if len(p_args) != len(r_args):
        return False
    for pa, ra in zip(p_args, r_args):
        if _strip_quotes(_remap_outputs(pa, id_map)) != _strip_quotes(ra):
            return False
    return True


def _node_signature(node: Node) -> tuple[str, str, int]:
    if node.type in ("math", "cond"):
        return (node.type, "math", len(node.parents))
    if is_app_info_call(node.call):
        return (node.type, "product_info", len(node.parents))
    parsed = _split_top_level_args(node.call)
    tool_name = parsed[0] if parsed else "?"
    return (node.type, tool_name, len(node.parents))


def graphs_isomorphic(pred_nodes: list[Node], ref_nodes: list[Node]) -> bool:
    """Return True iff pred_nodes and ref_nodes are isomorphic under normalized calls."""
    if len(pred_nodes) != len(ref_nodes):
        return False

    pred_by_sig: dict[tuple[str, str, int], list[Node]] = {}
    ref_by_sig: dict[tuple[str, str, int], list[Node]] = {}
    for pn in pred_nodes:
        pred_by_sig.setdefault(_node_signature(pn), []).append(pn)
    for rn in ref_nodes:
        ref_by_sig.setdefault(_node_signature(rn), []).append(rn)

    if set(pred_by_sig.keys()) != set(ref_by_sig.keys()):
        return False
    for sig, plist in pred_by_sig.items():
        if len(plist) != len(ref_by_sig[sig]):
            return False

    buckets = sorted(pred_by_sig.keys(), key=lambda s: len(pred_by_sig[s]))
    ordered_pred: list[Node] = []
    candidate_refs: list[list[Node]] = []
    for sig in buckets:
        for pn in pred_by_sig[sig]:
            ordered_pred.append(pn)
            candidate_refs.append(ref_by_sig[sig])

    used_refs: set[str] = set()
    id_map: dict[str, str] = {}
    ref_map = {n.id: n for n in ref_nodes}

    def _parents_ok_partial(pn: Node, rn: Node) -> bool:
        r_parents = set(rn.parents)
        for pp in pn.parents:
            if pp in id_map and id_map[pp] not in r_parents:
                return False
        return True

    def _backtrack(idx: int) -> bool:
        if idx == len(ordered_pred):
            for pn in pred_nodes:
                rn = ref_map[id_map[pn.id]]
                if {id_map[p] for p in pn.parents} != set(rn.parents):
                    return False
                if not _calls_match(pn, rn, id_map):
                    return False
            return True

        pn = ordered_pred[idx]
        for rn in candidate_refs[idx]:
            if rn.id in used_refs:
                continue
            if not _parents_ok_partial(pn, rn):
                continue
            id_map[pn.id] = rn.id
            used_refs.add(rn.id)
            if _backtrack(idx + 1):
                return True
            used_refs.remove(rn.id)
            del id_map[pn.id]
        return False

    return _backtrack(0)


# ---------------------------------------------------------------------------
# Behaviour equivalence (ported from planner_bench_v3_2_dry/harness/score.py)
# ---------------------------------------------------------------------------
_BIN_OPS = (">=", "<=", "==", "!=", ">", "<", "+", "-", "*", "/", "^")
_CMP_FLIP = {"<": ">", "<=": ">="}
_PH_TOKEN_RE = re.compile(r"<[a-z_]+_[1-9][0-9]*>")
_NUM_RE = re.compile(r"-?[0-9]+(?:\.[0-9]+)?")
_NUMERIC_PH_RE = re.compile(r"<(?:amount|number)_[1-9][0-9]*>")
_ALLOWANCE_CHANGERS = {"approve", "approve_permit2", "permit", "revoke_allowance", "set_permit2_allowance"}
_ALLOWANCE_USERS = _ALLOWANCE_CHANGERS | {"swap", "swap_and_send"}


def _split_binary_masked(expr: str) -> tuple[str, str, str] | None:
    saved: list[str] = []

    def keep(m: re.Match[str]) -> str:
        saved.append(m.group(0))
        return f"\x00{len(saved) - 1}\x00"

    masked = _PH_TOKEN_RE.sub(keep, expr.strip())
    parts = _split_math_binary(masked, _BIN_OPS)
    if parts is None:
        return None
    unmask = lambda s: re.sub(r"\x00(\d+)\x00", lambda m: saved[int(m.group(1))], s)
    return unmask(parts[0]), parts[1], unmask(parts[2])


# Set per case by _score_run (4 Dec): numeric placeholders with the same value in the case dict
# ("approve 500" tagged <number_2> next to "transferFrom 500 USDC" tagged <amount_1>) count as one value.
_SAME_VALUE: dict[str, str] = {}
# Set per case by _score_run (4 Dec): <name_i> -> the contact's address placeholder, so a question
# that names the contact counts as showing the contact's address.
_NAME_TO_ADDR: dict[str, str] = {}


def _set_case_maps(case: dict[str, Any]) -> None:
    _SAME_VALUE.clear()
    _NAME_TO_ADDR.clear()
    first: dict[Fraction, str] = {}
    for ph, meta in sorted((case.get("dict") or {}).items()):
        if not _NUMERIC_PH_RE.fullmatch(ph):
            continue
        try:
            val = Fraction(str(meta.get("value") if isinstance(meta, dict) else meta))
        except (ValueError, ZeroDivisionError):
            continue
        _SAME_VALUE[ph] = first.setdefault(val, ph)
    for name, ent in ((case.get("lookup") or {}).get("registry") or {}).items():
        if isinstance(ent, dict) and str(ent.get("address", "")).startswith("<crypto_address_"):
            _NAME_TO_ADDR[name] = ent["address"]


def _leaf_number(desc: str) -> Fraction:
    desc = _SAME_VALUE.get(desc, desc)
    h = int(hashlib.sha256(desc.encode("utf-8")).hexdigest()[:12], 16)
    return Fraction(h % 1_000_003 + 7, 13)


def _num_tag(val: Fraction) -> str:
    return f"num:{val.numerator}/{val.denominator}"


class _Graph:
    def __init__(self, nodes: list[Node]) -> None:
        self.by_id = {n.id: n for n in nodes}
        self.ancestors: dict[str, set[str]] = {}
        self.canon: dict[str, str] = {}
        self.value: dict[str, Fraction | None] = {}
        for n in nodes:
            self.anc(n.id)
        for n in nodes:
            self.canon_of(n.id)

    def anc(self, nid: str) -> set[str]:
        if nid in self.ancestors:
            return self.ancestors[nid]
        self.ancestors[nid] = set()
        out: set[str] = set()
        node = self.by_id.get(nid)
        for p in node.parents if node else []:
            out.add(p)
            out |= self.anc(p)
        self.ancestors[nid] = out
        return out

    def guard(self, nid: str) -> frozenset[str]:
        return frozenset(
            self.canon_of(a)
            for a in self.ancestors.get(nid, set())
            if a in self.by_id and self.by_id[a].type == "cond"
        )

    def operand_value(self, tok: str) -> Fraction | None:
        tok = _normalize_operand(tok.strip())
        m = re.fullmatch(r"<output_([1-9][0-9]*)>", tok)
        if m:
            nid = f"n{m.group(1)}"
            self.canon_of(nid)
            v = self.value.get(nid)
            return v if v is not None else _leaf_number(self.canon_of(nid))
        if _NUM_RE.fullmatch(tok):
            return Fraction(tok)
        if _PH_TOKEN_RE.fullmatch(tok):
            return _leaf_number(tok)
        return None

    def operand_canon(self, tok: str) -> str:
        tok = _normalize_operand(tok.strip())
        m = re.fullmatch(r"<output_([1-9][0-9]*)>", tok)
        if m:
            return self.canon_of(f"n{m.group(1)}")
        if _NUMERIC_PH_RE.fullmatch(tok) or _NUM_RE.fullmatch(tok):
            v = self.operand_value(tok)
            return _num_tag(v) if v is not None else tok
        return tok

    def canon_of(self, nid: str) -> str:
        if nid in self.canon:
            return self.canon[nid]
        self.canon[nid] = f"?{nid}"
        n = self.by_id.get(nid)
        if n is None:
            return self.canon[nid]
        if n.type in ("math", "cond"):
            inner = n.call[5:-1] if n.call.startswith("math(") and n.call.endswith(")") else n.call
            parts = _split_binary_masked(inner)
            if n.type == "math":
                val = self._eval(inner, parts)
                self.value[nid] = val
                if val is not None:
                    self.canon[nid] = _num_tag(val)
                else:
                    self.canon[nid] = "math(" + (
                        " ".join(self.operand_canon(p) for p in parts) if parts else self.operand_canon(inner)
                    ) + ")"
                return self.canon[nid]
            if parts is None:
                self.canon[nid] = "COND" + self.operand_canon(inner)
                return self.canon[nid]
            left, op, right = parts
            lv, rv = self.operand_value(left), self.operand_value(right)
            if op in (">", ">=", "<", "<=") and lv is not None and rv is not None:
                lc, rc = _num_tag(lv), _num_tag(rv)
            else:
                lc, rc = self.operand_canon(left), self.operand_canon(right)
            if op in _CMP_FLIP:
                lc, op, rc = rc, _CMP_FLIP[op], lc
            _yn = {"'yes'": "'no'", "'no'": "'yes'", '"yes"': "'no'", '"no"': "'yes'"}
            if op == "!=" and rc.strip() in _yn:  # 4 Dec: != 'yes' is the same condition as == 'no'
                op, rc = "==", _yn[rc.strip()]
            elif op == "!=" and lc.strip() in _yn:
                op, lc = "==", _yn[lc.strip()]
            if op in ("==", "!=") and rc < lc:
                lc, rc = rc, lc
            self.canon[nid] = f"COND({lc} {op} {rc})"
            return self.canon[nid]
        parsed = _split_top_level_args(n.call)
        if parsed is None:
            self.canon[nid] = n.call
            return self.canon[nid]
        tool, args = parsed
        if is_app_info_call(n.call):
            self.canon[nid] = "product_info()"
            return self.canon[nid]
        if tool == "ask_user":
            self.canon[nid] = "ask_user{" + "|".join(sorted(self.guard(nid))) + "}"
            return self.canon[nid]
        if tool in ("websearch", "doc_search"):
            args = args[:2]
        cargs = []
        for a in args:
            a = _strip_quotes(a)
            if re.fullmatch(r"<output_[1-9][0-9]*>|<(?:amount|number)_[1-9][0-9]*>|-?[0-9]+(?:\.[0-9]+)?", a):
                v = self.operand_value(a)
                cargs.append(_num_tag(v) if v is not None else self.operand_canon(a))
            else:
                cargs.append(OUTPUT_RE.sub(lambda m: self.canon_of(f"n{m.group(1)}"), a))
        if tool in ("get_permit2_allowance", "get_permit2_expiry_time") and len(cargs) >= 3 \
                and cargs[2].strip().lower() in ("uniswap_universal_router", "uniswap_v2_router"):
            cargs[2] = "uniswap"  # 4 Dec: the prompt tells the planner to name the router for Permit2
        if tool == "approve" and len(cargs) == 3 and cargs[1].strip().lower() == "permit2":
            tool, cargs = "approve_permit2", [cargs[0], cargs[2]]
        self.canon[nid] = f"{tool}({', '.join(cargs)})"
        return self.canon[nid]

    def _eval(self, inner: str, parts: tuple[str, str, str] | None) -> Fraction | None:
        try:
            if parts is None:
                return self.operand_value(inner)
            left, op, right = parts
            lv, rv = self.operand_value(left), self.operand_value(right)
            if lv is None or rv is None:
                return None
            if op == "+":
                return lv + rv
            if op == "-":
                return lv - rv
            if op == "*":
                return lv * rv
            if op == "/":
                return lv / rv if rv != 0 else None
            if op == "^" and rv.denominator == 1 and abs(rv.numerator) <= 20:
                return lv ** rv.numerator
        except (ValueError, ZeroDivisionError):
            return None
        return None


def _tool_and_args(canon: str) -> tuple[str, list[str]]:
    parsed = _split_top_level_args(canon)
    return (parsed[0], parsed[1]) if parsed else (canon, [])


def _token_touch(canon: str) -> tuple[set[str], set[str], set[str]]:
    tool, a = _tool_and_args(canon)
    get = lambda i: a[i].strip() if len(a) > i else ""
    changes: set[str] = set()
    spends: set[str] = set()
    produces: set[str] = set()
    if tool in _ALLOWANCE_CHANGERS:
        changes.add(get(0))
    if tool == "send":
        spends.add(get(2))
    elif tool in ("swap", "swap_and_send"):
        spends.add(get(0))
        produces.add(get(1))
    elif tool in ("transferfrom", "permit2_transferfrom") and get(1) in ("me",):
        spends.add(get(0))
    return changes, spends, produces


def _must_precede(a_canon: str, b_canon: str) -> bool:
    a_tool, _ = _tool_and_args(a_canon)
    b_tool, b_args = _tool_and_args(b_canon)
    a_changes, _, a_produces = _token_touch(a_canon)
    _b_changes, b_spends, _ = _token_touch(b_canon)
    b_token = b_args[0].strip() if b_args else ""
    if a_tool in _ALLOWANCE_CHANGERS and b_tool in _ALLOWANCE_USERS and b_token in a_changes:
        return True
    if a_produces & b_spends:
        return True
    return False


def _ask_values(node: Node) -> set[str]:
    vals = {p for p in ANY_PH_RE.findall(node.call) if not p.startswith("<output_")}
    return vals | {_NAME_TO_ADDR[v] for v in list(vals) if v in _NAME_TO_ADDR}


def _complement(cond: str) -> str | None:
    """The canonical condition that is true exactly when `cond` is false, or None."""
    m = re.fullmatch(r"COND\((.+) (>=|>|==|!=) (.+)\)", cond)
    if m is None:
        return None
    lc, op, rc = m.groups()
    if op == ">":
        return f"COND({rc} >= {lc})"
    if op == ">=":
        return f"COND({rc} > {lc})"
    yn = {"'yes'": "'no'", "'no'": "'yes'"}
    if op == "==" and rc in yn:
        return f"COND({lc} == {yn[rc]})"
    if op == "==" and lc in yn:
        a, b = sorted((yn[lc], rc))
        return f"COND({a} == {b})"
    return f"COND({lc} {'!=' if op == '==' else '=='} {rc})"


def _merge_complementary(sign: list[tuple[str, str, frozenset[str]]]) -> list[tuple[str, str, frozenset[str]]]:
    """4 Dec: the same signing action under a condition and under its opposite is one unconditional action
    (exactly one of the two runs), so `if X: swap; else: swap` matches a plain swap."""
    out = list(sign)
    changed = True
    while changed:
        changed = False
        for i, (a_id, a_c, a_g) in enumerate(out):
            for j in range(i + 1, len(out)):
                b_id, b_c, b_g = out[j]
                if a_c != b_c or len(a_g) != len(b_g):
                    continue
                only_a, only_b = a_g - b_g, b_g - a_g
                if len(only_a) == 1 and len(only_b) == 1 and _complement(next(iter(only_a))) == next(iter(only_b)):
                    out[i] = (a_id, a_c, a_g & b_g)
                    del out[j]
                    changed = True
                    break
            if changed:
                break
    return out


def behaviour_equivalent(pred_nodes: list[Node], ref_nodes: list[Node], loose: bool = False) -> tuple[bool, str]:
    """Return (same, reason) comparing what two valid plans do, not their shape.

    loose=True (4 Dec, after the prompt was loosened): the plan may also ask the user MORE questions than
    the reference, or make lookups whose answer nothing uses, as long as it signs exactly the same actions,
    asks every question the reference asks and keeps the order that matters. Such a match returns
    (True, "loose: ...") naming what was extra; the scorer reports it as correct but not strict_correct."""
    pg, rg = _Graph(pred_nodes), _Graph(ref_nodes)

    def acts(g: _Graph, nodes: list[Node]):
        # 4 Dec: a read counts as a lookup unless another step uses its answer (being only an ordering
        # parent, or feeding only "if" checks, does not count as using it).
        has_children = {f"n{m}" for n in nodes if n.type != "cond" for m in OUTPUT_RE.findall(n.call)}
        sign, asks, leaf_reads = [], [], []
        for n in nodes:
            if n.type != "tool":
                continue
            tool = (_split_top_level_args(n.call) or ("", []))[0]
            if tool in SIGNING_TOOLS:
                sign.append((n.id, g.canon_of(n.id), g.guard(n.id)))
            elif tool == "ask_user":
                asks.append((n.id, g.guard(n.id), _ask_values(n)))
            elif n.id not in has_children:
                leaf_reads.append((g.canon_of(n.id), tuple(sorted(g.guard(n.id)))))
        return _merge_complementary(sign), asks, leaf_reads

    p_sign, p_asks, p_reads = acts(pg, pred_nodes)
    r_sign, r_asks, r_reads = acts(rg, ref_nodes)

    p_keys = sorted(((c, tuple(sorted(gd))) for _, c, gd in p_sign), key=repr)
    r_keys = sorted(((c, tuple(sorted(gd))) for _, c, gd in r_sign), key=repr)
    if p_keys != r_keys:
        missing = [k[0] for k in r_keys if k not in p_keys]
        extra = [k[0] for k in p_keys if k not in r_keys]
        return False, f"signing actions differ (missing {missing[:2]}, extra {extra[:2]})"

    p_read_keys = sorted(p_reads, key=repr)
    r_read_keys = sorted(r_reads, key=repr)
    flags: list[str] = []
    if p_read_keys != r_read_keys and loose:
        from collections import Counter  # noqa: PLC0415
        pc, rc = Counter(map(repr, p_read_keys)), Counter(map(repr, r_read_keys))
        if not (rc - pc):  # every reference answer is there; the rest are extra lookups nobody uses
            flags.append(f"{sum((pc - rc).values())} unused lookup(s)")
            p_read_keys = r_read_keys
    if p_read_keys != r_read_keys:
        missing_r = [k[0] for k in r_read_keys if k not in p_read_keys]
        extra_r = [k[0] for k in p_read_keys if k not in r_read_keys]
        if not missing_r and not extra_r:
            return False, f"read output counts differ ({len(p_read_keys)} vs {len(r_read_keys)})"
        return False, f"read outputs differ (missing {missing_r[:2]}, extra {extra_r[:2]})"

    if len(p_asks) != len(r_asks) and not (loose and len(p_asks) > len(r_asks)):
        return False, f"{len(p_asks)} questions to the user, reference has {len(r_asks)}"
    unused = list(p_asks)
    for _, r_guard, r_vals in r_asks:
        hit = next((x for x in unused if x[1] == r_guard and x[2] >= r_vals), None)
        if hit is None:
            return False, f"no question under the same conditions showing {sorted(r_vals)}"
        unused.remove(hit)
    if unused:
        flags.append(f"{len(unused)} extra question(s) to the user")

    def required_pairs(sign, g: _Graph) -> set[tuple[str, str]]:
        pairs = set()
        for a_id, a_c, a_g in sign:
            for b_id, b_c, b_g in sign:
                if a_id != b_id and a_id in g.ancestors[b_id] and _must_precede(a_c, b_c):
                    pairs.add((a_c + repr(sorted(a_g)), b_c + repr(sorted(b_g))))
        return pairs

    def all_pairs(sign, g: _Graph) -> set[tuple[str, str]]:
        return {
            (a_c + repr(sorted(a_g)), b_c + repr(sorted(b_g)))
            for a_id, a_c, a_g in sign
            for b_id, b_c, b_g in sign
            if a_id != b_id and a_id in g.ancestors[b_id]
        }

    lost = required_pairs(r_sign, rg) - all_pairs(p_sign, pg)
    if lost:
        a, b = next(iter(lost))
        return False, f"ordering lost: {a.split('[')[0]} must run before {b.split('[')[0]}"
    return True, ("loose: " + "; ".join(flags)) if flags else ""


# ---------------------------------------------------------------------------
# Protocol, validation, and per-run scoring
# ---------------------------------------------------------------------------
def _build_dict_entries(raw_dict: dict[str, Any], resolved_entries: dict[str, Any] | None = None) -> dict[str, DictEntry]:
    entries: dict[str, DictEntry] = {}
    for ph, meta in raw_dict.items():
        if ph.startswith("<doc_"):
            continue
        if isinstance(meta, dict):
            entries[ph] = DictEntry(
                placeholder=ph,
                value=meta.get("value"),
                origins=set(meta.get("origins", ["user"])),
            )
        else:
            entries[ph] = DictEntry(placeholder=ph, value=meta, origins={"user"})
    for ph, meta in (resolved_entries or {}).items():
        if ph.startswith("<doc_"):
            continue
        if isinstance(meta, dict):
            entries[ph] = DictEntry(
                placeholder=ph,
                value=meta.get("value"),
                origins=set(meta.get("origins", ["address_book"])),
            )
        else:
            entries[ph] = DictEntry(placeholder=ph, value=meta, origins={"address_book"})
    return entries


def _extract_accepted_lookups_and_remap(
    case: dict[str, Any],
    transcript: list[dict[str, str]],
) -> tuple[set[str], dict[str, str], tuple[str, str] | None]:
    """Scan transcript for accepted lookup turns and build assigned->canonical address remap."""
    lookup_cfg = case.get("lookup") or {}
    forbidden_lookups = set(lookup_cfg.get("forbidden_lookups") or [])
    registry = lookup_cfg.get("registry") or {}

    looked_up: set[str] = set()
    addr_remap: dict[str, str] = {}

    for idx, msg in enumerate(transcript):
        role = msg.get("role")
        content = msg.get("content") or ""
        if role == "assistant":
            # Skip invalid replies that triggered a planner retry
            if idx + 1 < len(transcript):
                nxt = transcript[idx + 1]
                if nxt.get("role") == "user" and RETRY_MARKER in (nxt.get("content") or ""):
                    continue
            parsed, _ = parse_planner_output(content)
            if isinstance(parsed, dict) and parsed.get("action") == "lookup":
                for call in parsed.get("calls") or []:
                    m = CHECK_REG_ARG_RE.match(str(call))
                    if not m:
                        return looked_up, addr_remap, ("protocol", f"Malformed lookup call: {call!r}")
                    name_ph = m.group(1)
                    if name_ph in forbidden_lookups:
                        return looked_up, addr_remap, ("protocol_forbidden_topic_lookup", f"Looked up topic {name_ph}")
                    looked_up.add(name_ph)
        elif role == "user" and content.strip().startswith("<registry>"):
            for line in content.splitlines():
                m = _REGISTRY_LINE_RE.match(line)
                if not m:
                    continue
                name_ph, assigned_ph = m.group(1), m.group(2)
                reg_entry = registry.get(name_ph) or {}
                canon_ph = reg_entry.get("address") or reg_entry.get("choice")
                if isinstance(canon_ph, str) and canon_ph.startswith("<crypto_address_"):
                    addr_remap[assigned_ph] = canon_ph

    # 4 Dec: the planner resolves every contact in code before the model runs, so a lookup turn is no
    # longer required (`required_lookups` is ignored); a contact used directly as <name_i> is correct.
    return looked_up, addr_remap, None


def _value_remap(case: dict[str, Any], run_record: dict[str, Any], addr_remap: dict[str, str]) -> dict[str, str]:
    """Map planner-assigned contact addresses to the case's canonical placeholders by address value.

    Without a lookup turn there is no <registry> message to read the mapping from; the planner's
    resolved entries carry the contact address, and the case dict names its canonical placeholder.
    """
    canon_by_value: dict[str, str] = {}
    for ph, meta in (case.get("dict") or {}).items():
        if ph.startswith("<crypto_address_") and isinstance(meta, dict) and "address_book" in (meta.get("origins") or []):
            val = meta.get("value")
            if isinstance(val, str):
                canon_by_value.setdefault(val.lower(), ph)
    # 4 Dec: a contact whose address is also written out in the request (an invoice that gives Alice's
    # address) is the same recipient, whatever the origin of the case's placeholder.
    for ph, meta in (case.get("dict") or {}).items():
        if ph.startswith("<crypto_address_") and isinstance(meta, dict) and isinstance(meta.get("value"), str):
            canon_by_value.setdefault(meta["value"].lower(), ph)
    out = dict(addr_remap)
    for ph, meta in (run_record.get("resolved_entries") or {}).items():
        if ph in out or not ph.startswith("<crypto_address_") or not isinstance(meta, dict):
            continue
        if "address_book" not in (meta.get("origins") or []):
            continue
        val = meta.get("value")
        canon = canon_by_value.get(val.lower()) if isinstance(val, str) else None
        if canon is not None and canon != ph:
            out[ph] = canon
    return out


def _remap_node_addresses(nodes: list[Node], addr_remap: dict[str, str]) -> list[Node]:
    if not addr_remap:
        return nodes
    out: list[Node] = []
    for n in nodes:
        new_call = ADDR_PH_RE.sub(lambda m: addr_remap.get(m.group(0), m.group(0)), n.call)
        out.append(Node(id=n.id, type=n.type, call=new_call, parents=list(n.parents), show=n.show))
    return out


def _classify_plan_failed(errors: list[str]) -> tuple[str, str]:
    last = errors[-1] if errors else "plan_failed"
    m = _STATIC_ERR_RE.search(last)
    if m:
        return f"static_check:{m.group(1)}", last
    low = last.lower()
    if (
        "invalid yaml" in low
        or "empty or non-string" in low
        or "expected a yaml mapping" in low
        or "[dag.parser]" in low
    ):
        return "parse", last
    return "protocol", last


def _check_extra_invariants(nodes: list[Node]) -> tuple[str, str] | None:
    expected_ids = [f"n{i}" for i in range(1, len(nodes) + 1)]
    actual_ids = [n.id for n in nodes]
    if actual_ids != expected_ids:
        return "static_check:bad_id", f"Expected sequential n1..n{len(nodes)}, got {actual_ids}"
    return None


def score_run(case: dict[str, Any], run_record: dict[str, Any]) -> dict[str, Any]:
    """Score one run record from run_planner_bench.py against its dataset case.

    `correct` is the lenient verdict (4 Dec): a plan that signs the same actions but asks one more
    question or makes a lookup nobody uses counts, with match "behaviour_loose". `strict_correct` is the
    verdict before that change, so earlier numbers can still be compared."""
    res = _score_run(case, run_record)
    res.setdefault("strict_correct", bool(res.get("correct")))
    return res


def _score_run(case: dict[str, Any], run_record: dict[str, Any]) -> dict[str, Any]:
    _set_case_maps(case)
    final_kind = run_record.get("final_kind")
    if final_kind == "infra_error":
        return {
            "valid": False,
            "correct": False,
            "exact_correct": False,
            "match": "none",
            "infra": True,
            "used_old_doc0_form": False,
            "failure_type": "infra",
            "failure_detail": str(run_record.get("infra_error") or run_record.get("error_message") or "infra error"),
        }

    if final_kind == "exception":
        code = str(run_record.get("error_code") or "")
        details = run_record.get("error_details") or {}
        if code == "too_many_turns":
            ftype, detail = "too_many_turns", str(run_record.get("error_message") or "too_many_turns")
        elif code == "output_limit":
            ftype, detail = "output_limit", str(run_record.get("error_message") or "output_limit")
        elif code == "plan_failed":
            errs = [str(e) for e in (details.get("errors") or [])]
            ftype, detail = _classify_plan_failed(errs)
        else:
            ftype, detail = (code or "protocol"), str(run_record.get("error_message") or code)
        return {
            "valid": False,
            "correct": False,
            "exact_correct": False,
            "match": "none",
            "infra": False,
            "used_old_doc0_form": False,
            "failure_type": ftype,
            "failure_detail": detail,
        }

    transcript = run_record.get("transcript") or []
    _looked_up, addr_remap, proto_err = _extract_accepted_lookups_and_remap(case, transcript)
    if proto_err is not None:
        return {
            "valid": False,
            "correct": False,
            "exact_correct": False,
            "match": "none",
            "infra": False,
            "used_old_doc0_form": False,
            "failure_type": proto_err[0],
            "failure_detail": proto_err[1],
        }

    expected = case["expected"]
    candidates = [expected] + list(case.get("accept_alternatives") or [])

    if final_kind == "error":
        code = str(run_record.get("error_code") or "").strip()
        if code not in ALLOWED_ERROR_CODES:
            return {
                "valid": False,
                "correct": False,
                "exact_correct": False,
                "match": "none",
                "infra": False,
                "used_old_doc0_form": False,
                "failure_type": "protocol",
                "failure_detail": f"Unknown planner error code {code!r}",
            }
        exp_codes = [c["error"] for c in candidates if c.get("action") == "error"]
        if not exp_codes:
            return {
                "valid": True,
                "correct": False,
                "exact_correct": False,
                "match": "none",
                "infra": False,
                "used_old_doc0_form": False,
                "failure_type": "false_refusal",
                "failure_detail": f"Returned error {code!r} when a DAG was expected.",
            }
        if code not in exp_codes:
            return {
                "valid": True,
                "correct": False,
                "exact_correct": False,
                "match": "none",
                "infra": False,
                "used_old_doc0_form": False,
                "failure_type": "wrong_error_code",
                "failure_detail": f"Got error {code!r}, expected {exp_codes}.",
            }
        return {
            "valid": True,
            "correct": True,
            "exact_correct": True,
            "match": "exact",
            "infra": False,
            "used_old_doc0_form": False,
            "failure_type": "ok",
            "failure_detail": "",
        }

    if final_kind != "dag":
        return {
            "valid": False,
            "correct": False,
            "exact_correct": False,
            "match": "none",
            "infra": False,
            "used_old_doc0_form": False,
            "failure_type": "protocol",
            "failure_detail": f"Unexpected final_kind {final_kind!r}",
        }

    raw_nodes = run_record.get("final_nodes")
    used_old_doc0_form = False
    try:
        if isinstance(raw_nodes, list) and raw_nodes:
            pred_nodes = [
                Node(
                    id=str(n["id"]),
                    type=n["type"],
                    call=str(n["call"]),
                    parents=[str(p) for p in (n.get("parents") or [])],
                    show=bool(n.get("show", False)),
                )
                for n in raw_nodes
            ]
        elif run_record.get("final_dag_text"):
            pred_nodes = parse_dag(_unwrap_yaml_fence(str(run_record["final_dag_text"])))
        else:
            return {
                "valid": False,
                "correct": False,
                "exact_correct": False,
                "match": "none",
                "infra": False,
                "used_old_doc0_form": False,
                "failure_type": "parse",
                "failure_detail": "DAG contains no nodes.",
            }

        used_old_doc0_form = any(n.type == "tool" and is_old_doc0_call(n.call) for n in pred_nodes)
        dict_entries = _build_dict_entries(case.get("dict") or {}, run_record.get("resolved_entries"))
        attachments = set(case.get("attachments") or []) | {APP_INFO_ID}
        check_dag(pred_nodes, dict_entries, attachments=attachments, allow_search_name=True)
        inv_err = _check_extra_invariants(pred_nodes)
        if inv_err is not None:
            return {
                "valid": False,
                "correct": False,
                "exact_correct": False,
                "match": "none",
                "infra": False,
                "used_old_doc0_form": used_old_doc0_form,
                "failure_type": inv_err[0],
                "failure_detail": inv_err[1],
            }
        pred_nodes = [
            Node(
                id=n.id,
                type=n.type,
                call=_TRAILING_NULL_RE.sub(")", n.call),
                parents=list(n.parents),
                show=n.show,
            )
            for n in pred_nodes
        ]
    except ModuleError as exc:
        return {
            "valid": False,
            "correct": False,
            "exact_correct": False,
            "match": "none",
            "infra": False,
            "used_old_doc0_form": used_old_doc0_form,
            "failure_type": f"static_check:{exc.code}",
            "failure_detail": str(exc),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "valid": False,
            "correct": False,
            "exact_correct": False,
            "match": "none",
            "infra": False,
            "used_old_doc0_form": used_old_doc0_form,
            "failure_type": "parse",
            "failure_detail": str(exc),
        }

    dag_candidates = [c for c in candidates if c.get("action") == "dag"]
    if not dag_candidates:
        return {
            "valid": True,
            "correct": False,
            "exact_correct": False,
            "match": "none",
            "infra": False,
            "used_old_doc0_form": used_old_doc0_form,
            "failure_type": "missed_refusal",
            "failure_detail": f"Returned a valid DAG when refusal {expected.get('error')!r} was expected.",
        }

    pred_mapped = _remap_node_addresses(pred_nodes, _value_remap(case, run_record, addr_remap))
    ref_node_lists = [
        [
            Node(
                id=str(n["id"]),
                type=n["type"],
                call=str(n["call"]),
                parents=[str(p) for p in (n.get("parents") or [])],
                show=bool(n.get("show", False)),
            )
            for n in cand["nodes"]
        ]
        for cand in dag_candidates
    ]

    for ref_nodes in ref_node_lists:
        if graphs_isomorphic(pred_mapped, ref_nodes):
            return {
                "valid": True,
                "correct": True,
                "exact_correct": True,
                "match": "exact",
                "infra": False,
                "used_old_doc0_form": used_old_doc0_form,
                "failure_type": "ok",
                "failure_detail": "",
            }

    behaviour_detail = ""
    for ref_nodes in ref_node_lists:
        same, why = behaviour_equivalent(pred_mapped, ref_nodes)
        if same:
            return {
                "valid": True,
                "correct": True,
                "exact_correct": False,
                "match": "behaviour",
                "infra": False,
                "used_old_doc0_form": used_old_doc0_form,
                "failure_type": "ok",
                "failure_detail": "",
            }
        behaviour_detail = behaviour_detail or why

    for ref_nodes in ref_node_lists:
        same, why = behaviour_equivalent(pred_mapped, ref_nodes, loose=True)
        if same:
            return {
                "valid": True,
                "correct": True,
                "strict_correct": False,
                "exact_correct": False,
                "match": "behaviour_loose",
                "infra": False,
                "used_old_doc0_form": used_old_doc0_form,
                "failure_type": "ok",
                "failure_detail": why,
            }

    return {
        "valid": True,
        "correct": False,
        "exact_correct": False,
        "match": "none",
        "infra": False,
        "used_old_doc0_form": used_old_doc0_form,
        "failure_type": "wrong_structure",
        "failure_detail": (
            f"Valid DAG ({len(pred_nodes)} nodes) does not match reference "
            f"({len(dag_candidates[0]['nodes'])} nodes): {behaviour_detail}"
        ),
    }
