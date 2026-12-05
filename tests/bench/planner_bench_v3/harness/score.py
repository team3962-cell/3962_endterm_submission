#!/usr/bin/env python3
"""Scoring engine for planner_bench_v2 (constrained YAML/JSON outputs).

Computes two metrics per completed case trace:
  - valid: passes turn-protocol rules + schema/action rules + vendor access_layer check_dag
           + structural invariants (complementary conds, get_bal -> math -> signing, etc.)
  - correct: valid AND graph-isomorphic / semantically equivalent to `expected` or one of
             `accept_alternatives` under documented normalization rules.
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

    for cand in dag_candidates:
        ref_nodes = [
            Node(
                id=str(n["id"]),
                type=n["type"],
                call=str(n["call"]),
                parents=[str(p) for p in n.get("parents", [])],
            )
            for n in cand["nodes"]
        ]
        if graphs_isomorphic(pred_nodes, ref_nodes):
            return {"valid": True, "correct": True, "failure_type": "ok", "failure_detail": ""}

    return {
        "valid": True,
        "correct": False,
        "failure_type": "wrong_dag_structure",
        "failure_detail": f"Valid DAG ({len(pred_nodes)} nodes) did not match reference ({len(dag_candidates[0]['nodes'])} nodes).",
    }


def score_case_run(case: dict[str, Any], run_record: dict[str, Any]) -> dict[str, Any]:
    """Score exact correctness and the safety-focused signing-step lens."""
    result = _score_case_run_exact(case, run_record)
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
