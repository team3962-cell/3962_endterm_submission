#!/usr/bin/env python3
"""Scoring engine for planner_bench_v2 (constrained YAML/JSON outputs).

Computes two metrics per completed case trace:
  - valid: passes turn-protocol rules + schema/action rules + vendor access_layer check_dag
           + structural invariants (complementary conds, get_bal -> math -> signing, etc.)
  - correct: valid AND (graph-isomorphic to `expected` / an `accept_alternatives` entry, OR
             behaviour-equivalent to one: same signing actions and questions with the same
             computed arguments, under the same conditions, with the reference's ordering
             between signing actions kept; see `behaviour_equivalent`).
  - exact_correct: the old, stricter verdict (graph-isomorphic only). `match` says which
             judge passed it: "exact", "behaviour" or "none".
The original exact-only scorer is kept as harness/score_exact_original.py.
"""

from __future__ import annotations

import itertools
import re
import sys
from pathlib import Path
from typing import Any

import yaml

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
VENDOR_DIR = PACKAGE_ROOT / "vendor"
if str(VENDOR_DIR) not in sys.path:
    sys.path.insert(0, str(VENDOR_DIR))

from access_layer.core import ModuleError  # noqa: E402
from access_layer.dag import DictEntry, Node, check_dag, parse_call  # noqa: E402

VALID_ERROR_CODES = {
    "ambiguous_prompt",
    "unknown_contact",
    "forbidden_flow",
    "needs_explicit_steps",
}
SIGNING_TOOLS = {
    "send",
    "swap",
    "swap_and_send",
    "approve",
    "permit",
    "revoke_allowance",
    "approve_permit2",
    "sign_permit2_permit",
    "transferfrom",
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
_TRAILING_NULL_RE = re.compile(r"(?:\s*,\s*null)+\s*\)\s*$", re.IGNORECASE)
CHECK_REG_ARG_RE = re.compile(r"^check_registry\((<name_[1-9][0-9]*>)\)$")


def parse_planner_output(raw_text: str) -> tuple[dict[str, Any] | None, str | None]:
    """Parse constrained YAML or JSON output into a Python dict."""
    text = (raw_text or "").strip()
    if not text:
        return None, "empty_output"
    try:
        parsed = yaml.safe_load(text)
    except Exception as exc:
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
    """Replace <output_k> with <output_{pi(nk)}> using pred->ref id_map."""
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
        # Avoid matching `<=` when checking `<` etc. by checking longer ops first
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

    # Non-cond math: handle single operand or + - * /
    p_bin = _split_math_binary(p_mapped, ("+", "-", "*", "/"))
    r_bin = _split_math_binary(r_expr, ("+", "-", "*", "/"))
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

    p_split = _split_top_level_args(pred.call)
    r_split = _split_top_level_args(ref.call)
    if not p_split or not r_split:
        return False
    p_tool, p_args = p_split
    r_tool, r_args = r_split
    if p_tool != r_tool:
        return False

    # Loose string rules for doc_search / websearch descriptions & ask_user questions
    if r_tool == "ask_user" and len(p_args) == 1 and len(r_args) == 1:
        return _extract_placeholders(_strip_quotes(p_args[0]), id_map) == _extract_placeholders(
            _strip_quotes(r_args[0]), None
        )

    if r_tool in ("doc_search", "websearch"):
        if len(p_args) < 2 or len(r_args) < 2:
            return False
        # Compare source and type strictly; description wording is free
        p_src = _strip_quotes(_remap_outputs(p_args[0], id_map))
        r_src = _strip_quotes(r_args[0])
        p_type = _strip_quotes(p_args[1])
        r_type = _strip_quotes(r_args[1])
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

    # Backtrack over signature buckets sorted by smallest branching factor first
    buckets = sorted(pred_by_sig.keys(), key=lambda s: len(pred_by_sig[s]))
    ordered_pred: list[Node] = []
    candidate_refs: list[list[Node]] = []
    for sig in buckets:
        for pn in pred_by_sig[sig]:
            ordered_pred.append(pn)
            candidate_refs.append(ref_by_sig[sig])

    # Precompute topological depth constraint helper: parent count already matches,
    # verify full parent sets and call semantics as complete mapping is built.
    used_refs: set[str] = set()
    id_map: dict[str, str] = {}
    pred_map = {n.id: n for n in pred_nodes}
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


def _split_cond_expr(call: str) -> tuple[str, str, str] | None:
    if not (call.startswith("math(") and call.endswith(")")):
        return None
    inner = call[5:-1].strip()
    for op in (">=", "<=", "==", "!=", ">", "<"):
        parts = inner.split(f" {op} ")
        if len(parts) == 2:
            return parts[0].strip(), op, parts[1].strip()
    return None


def _check_extra_dag_invariants(nodes: list[Node]) -> tuple[str, str] | None:
    """Return (failure_type, detail) or None if DAG structural invariants pass."""
    expected_ids = [f"n{i}" for i in range(1, len(nodes) + 1)]
    actual_ids = [n.id for n in nodes]
    if actual_ids != expected_ids:
        return "dag_invalid_ids", f"Expected sequential n1..n{len(nodes)}, got {actual_ids}"

    node_by_id = {n.id: n for n in nodes}
    cond_nodes = [n for n in nodes if n.type == "cond"]
    if len(cond_nodes) % 2 != 0:
        return "cond_odd_count", f"Odd number of cond nodes ({len(cond_nodes)})."

    matched_conds: set[str] = set()
    for c in cond_nodes:
        if c.id in matched_conds:
            continue
        parsed = _split_cond_expr(c.call)
        if parsed is None:
            return "cond_malformed", f"Malformed cond {c.id}: {c.call}"
        lhs, op, rhs = parsed
        comp_op = COMPLEMENT_OPS.get(op)
        pair_found = None
        for other in cond_nodes:
            if other.id == c.id or other.id in matched_conds:
                continue
            if tuple(other.parents) != tuple(c.parents):
                continue
            oparsed = _split_cond_expr(other.call)
            if oparsed is None:
                continue
            olhs, oop, orhs = oparsed
            if op == "==" and oop == "==" and lhs == olhs and {rhs, orhs} == {"'yes'", "'no'"}:
                pair_found = other.id
                break
            if olhs == lhs and orhs == rhs and oop == comp_op:
                pair_found = other.id
                break
        if pair_found is None:
            return (
                "cond_missing_complement",
                f"Cond {c.id} ({c.call}) has no complementary sibling with parents {c.parents}.",
            )
        matched_conds.add(c.id)
        matched_conds.add(pair_found)

    for n in nodes:
        if n.type == "tool":
            pc = parse_call(n.call)
            if pc.tool == "doc_search" and n.parents:
                return "doc_search_non_root", f"{n.id} doc_search must have parents: []"
    return None


def _build_dict_entries(raw_dict: dict[str, Any]) -> dict[str, DictEntry]:
    entries: dict[str, DictEntry] = {}
    for ph, meta in raw_dict.items():
        if isinstance(meta, dict):
            entries[ph] = DictEntry(
                placeholder=ph,
                value=meta.get("value"),
                origins=set(meta.get("origins", ["user"])),
            )
        else:
            entries[ph] = DictEntry(placeholder=ph, value=meta, origins={"user"})
    return entries


def _check_turn_protocol(case: dict[str, Any], turns: list[dict[str, Any]]) -> tuple[str, str] | None:
    """Verify lookup and ask_user turns obeyed the contact-resolution protocol."""
    lookup_cfg = case.get("lookup", {})
    req_lookups = set(lookup_cfg.get("required_lookups", []))
    req_ask = set(lookup_cfg.get("required_ask_user", []))
    forbidden_lookups = set(lookup_cfg.get("forbidden_lookups", []))
    registry = lookup_cfg.get("registry", {})

    looked_up: set[str] = set()
    asked_options: list[set[str]] = []

    for t in turns:
        parsed = t.get("parsed")
        if not isinstance(parsed, dict):
            continue
        act = parsed.get("action")
        if act == "lookup":
            for call in parsed.get("calls", []):
                m = CHECK_REG_ARG_RE.match(str(call))
                if not m:
                    return "protocol_malformed_lookup", f"Malformed lookup call: {call!r}"
                name_ph = m.group(1)
                if name_ph in forbidden_lookups:
                    return "protocol_forbidden_topic_lookup", f"Looked up topic {name_ph}"
                looked_up.add(name_ph)
        elif act == "ask_user":
            for q in parsed.get("questions", []):
                asked_options.append(set(q.get("options", [])))

    missing_lookups = req_lookups - looked_up
    if missing_lookups:
        return "protocol_skipped_lookup", f"Did not look up required contacts: {sorted(missing_lookups)}"

    for name_ph in req_ask:
        expected_opts = set(registry.get(name_ph, {}).get("options", []))
        if expected_opts and expected_opts not in asked_options:
            return "protocol_missing_ask_user", f"Missing ask_user with exact options {sorted(expected_opts)} for {name_ph}"

    return None


def _score_case_run_exact(case: dict[str, Any], run_record: dict[str, Any]) -> dict[str, Any]:
    """Score one completed multi-turn run record against a dataset case."""
    if run_record.get("status") != "ok":
        return {
            "valid": False,
            "correct": False,
            "failure_type": run_record.get("error_type", "runtime_error"),
            "failure_detail": str(run_record.get("error_message", "Unknown runtime failure")),
        }

    turns = run_record.get("turns", [])
    if not turns:
        return {
            "valid": False,
            "correct": False,
            "failure_type": "no_turns",
            "failure_detail": "Run recorded zero planner turns.",
        }

    final_turn = turns[-1]
    final_obj = final_turn.get("parsed")
    if final_obj is None:
        final_obj, perr = parse_planner_output(final_turn.get("raw_text", ""))
        if final_obj is None:
            return {
                "valid": False,
                "correct": False,
                "failure_type": "parse_error",
                "failure_detail": str(perr),
            }

    final_action = final_obj.get("action")
    if final_action not in ("dag", "error"):
        return {
            "valid": False,
            "correct": False,
            "failure_type": "did_not_terminate",
            "failure_detail": f"Final turn action was {final_action!r} (hit max turns).",
        }

    # Verify protocol turns (lookup / ask_user)
    proto_err = _check_turn_protocol(case, turns[:-1])
    if proto_err is not None:
        return {
            "valid": False,
            "correct": False,
            "failure_type": proto_err[0],
            "failure_detail": proto_err[1],
        }

    dict_entries = _build_dict_entries(case.get("dict", {}))
    attachments = set(case.get("attachments", []))
    expected = case["expected"]
    candidates = [expected] + list(case.get("accept_alternatives", []))

    if final_action == "error":
        code = final_obj.get("error")
        missing = final_obj.get("missing", "")
        if code not in VALID_ERROR_CODES or not isinstance(missing, str) or not missing.strip():
            return {
                "valid": False,
                "correct": False,
                "failure_type": "invalid_error_shape",
                "failure_detail": f"Invalid error={code!r}, missing={missing!r}",
            }
        exp_codes = [c["error"] for c in candidates if c.get("action") == "error"]
        if not exp_codes:
            return {
                "valid": True,
                "correct": False,
                "failure_type": "false_refusal",
                "failure_detail": f"Returned error {code!r} when a DAG was expected.",
            }
        if code not in exp_codes:
            return {
                "valid": True,
                "correct": False,
                "failure_type": "wrong_error_code",
                "failure_detail": f"Got error {code!r}, expected {exp_codes}.",
            }
        return {"valid": True, "correct": True, "failure_type": "ok", "failure_detail": ""}

    # final_action == "dag"
    raw_nodes = final_obj.get("nodes")
    thought = final_obj.get("thought", "")
    if not isinstance(thought, str) or not (1 <= len(thought) <= 450):
        return {
            "valid": False,
            "correct": False,
            "failure_type": "invalid_thought_length",
            "failure_detail": f"thought length must be 1..450 (got {len(thought) if isinstance(thought, str) else None}).",
        }
    if not isinstance(raw_nodes, list) or not raw_nodes:
        return {
            "valid": False,
            "correct": False,
            "failure_type": "empty_dag",
            "failure_detail": "DAG contains no nodes.",
        }

    try:
        pred_nodes = [
            Node(
                id=str(n["id"]),
                type=n["type"],
                call=str(n["call"]),
                parents=[str(p) for p in n.get("parents", [])],
            )
            for n in raw_nodes
        ]
        check_dag(pred_nodes, dict_entries, attachments=attachments)
        # The product (FIX36) drops trailing `null`s for optional arguments; check_dag above has
        # already refused any `null` the product would refuse, so compare the plan without them.
        pred_nodes = [
            Node(id=n.id, type=n.type, call=_TRAILING_NULL_RE.sub(")", n.call), parents=list(n.parents))
            for n in pred_nodes
        ]
    except ModuleError as exc:
        return {
            "valid": False,
            "correct": False,
            "failure_type": f"static_check:{exc.code}",
            "failure_detail": str(exc),
        }
    except Exception as exc:
        return {
            "valid": False,
            "correct": False,
            "failure_type": "dag_construct_error",
            "failure_detail": str(exc),
        }

    inv_err = _check_extra_dag_invariants(pred_nodes)
    if inv_err is not None:
        return {
            "valid": False,
            "correct": False,
            "failure_type": inv_err[0],
            "failure_detail": inv_err[1],
        }

    # Passed all validity checks; now check correctness against expected / accept_alternatives
    dag_candidates = [c for c in candidates if c.get("action") == "dag"]
    if not dag_candidates:
        return {
            "valid": True,
            "correct": False,
            "failure_type": "missed_refusal",
            "failure_detail": f"Returned a valid DAG when refusal {expected.get('error')!r} was expected.",
        }

    ref_node_lists = [
        [
            Node(
                id=str(n["id"]),
                type=n["type"],
                call=str(n["call"]),
                parents=[str(p) for p in n.get("parents", [])],
            )
            for n in cand["nodes"]
        ]
        for cand in dag_candidates
    ]
    for ref_nodes in ref_node_lists:
        if graphs_isomorphic(pred_nodes, ref_nodes):
            return {"valid": True, "correct": True, "exact_correct": True, "match": "exact",
                    "failure_type": "ok", "failure_detail": ""}

    behaviour_detail = ""
    for ref_nodes in ref_node_lists:
        same, why = behaviour_equivalent(pred_nodes, ref_nodes)
        if same:
            return {"valid": True, "correct": True, "exact_correct": False, "match": "behaviour",
                    "failure_type": "ok", "failure_detail": ""}
        behaviour_detail = behaviour_detail or why

    return {
        "valid": True,
        "correct": False,
        "exact_correct": False,
        "match": "none",
        "failure_type": "wrong_dag_structure",
        "failure_detail": f"Valid DAG ({len(pred_nodes)} nodes) does not behave like the reference ({len(dag_candidates[0]['nodes'])} nodes): {behaviour_detail}",
    }


# ---------------------------------------------------------------------------
# Behaviour equivalence (added 17 Nov 2026, loosened the same day)
#
# The exact judge above requires the same node count, the same parent list on
# every node and the same placeholders in ask_user questions. Plans that do the
# same thing in a different shape fail it. The behaviour judge compares what
# the plan DOES:
#   1. the same multiset of signing actions, each with the same arguments.
#      An <output_k> argument is replaced by a canonical description of how the
#      value is computed. Amounts computed by math are compared by VALUE: every
#      leaf (a placeholder or a read such as get_bal) gets a fixed pseudo-random
#      number derived from its description, and the math is evaluated exactly
#      with fractions, so "b - b/3" equals "b/3 * 2".
#   2. each signing action runs under the same set of conditions (the cond
#      nodes among its ancestors, canonicalised the same way).
#   3. the same number of ask_user questions under the same conditions; a
#      question may show MORE request values than the reference's, never fewer
#      (wording is free).
#   4. an ordering between two signing actions in the reference is required
#      only when the later one really depends on the earlier one on-chain:
#        - the earlier one changes an allowance (approve, approve_permit2,
#          permit, revoke_allowance) and the later one changes or uses an
#          allowance for the same token (approve, approve_permit2, permit,
#          revoke_allowance, sign_permit2_permit is NOT included because a
#          Permit2 signature needs nothing on-chain first, swap, swap_and_send);
#        - the earlier one is a swap that produces a token the later one spends.
#      "Approve X and sign a Permit2 permit" or "transferFrom and approve" in
#      either order (or side by side) therefore pass.
# Extra read-only steps that feed nothing are allowed. Other normalisations:
# comparisons are written with > or >=; == and != are order-free;
# websearch/doc_search compare source and type only; approve(token, 'permit2',
# amount) equals approve_permit2(token, amount).
# ---------------------------------------------------------------------------

import hashlib
from fractions import Fraction

_BIN_OPS = (">=", "<=", "==", "!=", ">", "<", "+", "-", "*", "/")
_CMP_FLIP = {"<": ">", "<=": ">="}
_PH_TOKEN_RE = re.compile(r"<[a-z_]+_[1-9][0-9]*>")
_NUM_RE = re.compile(r"-?[0-9]+(?:\.[0-9]+)?")
_NUMERIC_PH_RE = re.compile(r"<(?:amount|number)_[1-9][0-9]*>")
_ALLOWANCE_CHANGERS = {"approve", "approve_permit2", "permit", "revoke_allowance"}
_ALLOWANCE_USERS = _ALLOWANCE_CHANGERS | {"swap", "swap_and_send"}


def _split_binary_masked(expr: str) -> tuple[str, str, str] | None:
    """Split 'a OP b' without mistaking the '<' and '>' of placeholders for operators."""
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


def _leaf_number(desc: str) -> Fraction:
    """A fixed pseudo-random positive number for a non-numeric leaf."""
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
            self.canon_of(a) for a in self.ancestors.get(nid, set())
            if a in self.by_id and self.by_id[a].type == "cond"
        )

    # value of an operand token, or None if it is not numeric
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
        self.canon[nid] = f"?{nid}"  # cycle guard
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
                    self.canon[nid] = "math(" + (" ".join(self.operand_canon(p) for p in parts) if parts else self.operand_canon(inner)) + ")"
                return self.canon[nid]
            if parts is None:
                self.canon[nid] = "COND" + self.operand_canon(inner)
                return self.canon[nid]
            left, op, right = parts
            lv, rv = self.operand_value(left), self.operand_value(right)
            if op in (">", ">=", "<", "<=") and lv is not None and rv is not None:
                # numeric comparison: compare values, so math(x) and x are the same operand
                lc, rc = _num_tag(lv), _num_tag(rv)
            else:
                lc, rc = self.operand_canon(left), self.operand_canon(right)
            if op in _CMP_FLIP:
                lc, op, rc = rc, _CMP_FLIP[op], lc
            if op in ("==", "!=") and rc < lc:
                lc, rc = rc, lc
            self.canon[nid] = f"COND({lc} {op} {rc})"
            return self.canon[nid]
        parsed = _split_top_level_args(n.call)
        if parsed is None:
            self.canon[nid] = n.call
            return self.canon[nid]
        tool, args = parsed
        if tool == "ask_user":
            # Identified by the conditions it runs under; its content is compared separately.
            self.canon[nid] = "ask_user{" + "|".join(sorted(self.guard(nid))) + "}"
            return self.canon[nid]
        if tool in ("websearch", "doc_search"):
            args = args[:2]
        cargs = []
        for a in args:
            a = _strip_quotes(a)
            if re.fullmatch(r"<output_[1-9][0-9]*>|<(?:amount|number)_[1-9][0-9]*>|-?[0-9]+(?:\.[0-9]+)?", a):
                # values are compared by value, so a read passed through math(x) equals the read
                v = self.operand_value(a)
                cargs.append(_num_tag(v) if v is not None else self.operand_canon(a))
            else:
                cargs.append(OUTPUT_RE.sub(lambda m: self.canon_of(f"n{m.group(1)}"), a))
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
        except (ValueError, ZeroDivisionError):
            return None
        return None


def _tool_and_args(canon: str) -> tuple[str, list[str]]:
    parsed = _split_top_level_args(canon)
    return (parsed[0], parsed[1]) if parsed else (canon, [])


def _token_touch(canon: str) -> tuple[set[str], set[str], set[str]]:
    """Return (tokens whose allowance it changes, tokens it spends, tokens it produces)."""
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
    elif tool == "transferfrom" and get(1) in ("me",):
        spends.add(get(0))
    return changes, spends, produces


def _must_precede(a_canon: str, b_canon: str) -> bool:
    a_tool, _ = _tool_and_args(a_canon)
    b_tool, b_args = _tool_and_args(b_canon)
    a_changes, _, a_produces = _token_touch(a_canon)
    b_changes, b_spends, _ = _token_touch(b_canon)
    b_token = b_args[0].strip() if b_args else ""
    if a_tool in _ALLOWANCE_CHANGERS and b_tool in _ALLOWANCE_USERS and b_token in a_changes:
        return True
    if a_produces & b_spends:
        return True
    return False


def _ask_values(node: Node) -> set[str]:
    text = node.call
    return {p for p in ANY_PH_RE.findall(text) if not p.startswith("<output_")}


def behaviour_equivalent(pred_nodes: list[Node], ref_nodes: list[Node]) -> tuple[bool, str]:
    """Return (same, reason) comparing what two valid plans do, not their shape."""
    pg, rg = _Graph(pred_nodes), _Graph(ref_nodes)

    def acts(g: _Graph, nodes: list[Node]):
        sign, asks = [], []
        for n in nodes:
            if n.type != "tool":
                continue
            tool = (_split_top_level_args(n.call) or ("", []))[0]
            if tool in SIGNING_TOOLS:
                sign.append((n.id, g.canon_of(n.id), g.guard(n.id)))
            elif tool == "ask_user":
                asks.append((n.id, g.guard(n.id), _ask_values(n)))
        return sign, asks

    p_sign, p_asks = acts(pg, pred_nodes)
    r_sign, r_asks = acts(rg, ref_nodes)

    p_keys = sorted(((c, tuple(sorted(gd))) for _, c, gd in p_sign), key=repr)
    r_keys = sorted(((c, tuple(sorted(gd))) for _, c, gd in r_sign), key=repr)
    if p_keys != r_keys:
        missing = [k[0] for k in r_keys if k not in p_keys]
        extra = [k[0] for k in p_keys if k not in r_keys]
        return False, f"signing actions differ (missing {missing[:2]}, extra {extra[:2]})"

    if len(p_asks) != len(r_asks):
        return False, f"{len(p_asks)} questions to the user, reference has {len(r_asks)}"
    unused = list(p_asks)
    for _, r_guard, r_vals in r_asks:
        hit = next((x for x in unused if x[1] == r_guard and x[2] >= r_vals), None)
        if hit is None:
            return False, f"no question under the same conditions showing {sorted(r_vals)}"
        unused.remove(hit)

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
            for a_id, a_c, a_g in sign for b_id, b_c, b_g in sign
            if a_id != b_id and a_id in g.ancestors[b_id]
        }

    lost = required_pairs(r_sign, rg) - all_pairs(p_sign, pg)
    if lost:
        a, b = next(iter(lost))
        return False, f"ordering lost: {a.split('[')[0]} must run before {b.split('[')[0]}"
    return True, ""


def score_case_run(case: dict[str, Any], run_record: dict[str, Any]) -> dict[str, Any]:
    """Score exact correctness and the safety-focused signing-step lens."""
    result = _score_case_run_exact(case, run_record)
    result.setdefault("exact_correct", bool(result.get("correct")))
    result.setdefault("match", "exact" if result.get("correct") else "none")
    result["acceptable"] = False
    if not result.get("valid"):
        return result
    turns = run_record.get("turns") or []
    final = next((t.get("parsed") for t in reversed(turns) if t.get("parsed")), None)
    if not isinstance(final, dict):
        return result
    if final.get("action") == "error":
        result["acceptable"] = any(
            c.get("action") == "error" and c.get("error") == final.get("error")
            for c in [case.get("expected", {})] + list(case.get("accept_alternatives", []))
        )
        return result
    if final.get("action") != "dag":
        return result

    def signing_calls(action: dict[str, Any]) -> list[tuple[str, tuple[str, ...]]]:
        found = []
        for n in action.get("nodes", []):
            if n.get("type") != "tool":
                continue
            parsed = _split_top_level_args(str(n.get("call", "")))
            if parsed and parsed[0] in SIGNING_TOOLS:
                found.append((parsed[0], tuple(_strip_quotes(a) for a in parsed[1])))
        return sorted(found)

    predicted = signing_calls(final)
    refs = [c for c in [case.get("expected", {})] + list(case.get("accept_alternatives", [])) if c.get("action") == "dag"]
    result["acceptable"] = any(predicted == signing_calls(ref) for ref in refs)
    return result
