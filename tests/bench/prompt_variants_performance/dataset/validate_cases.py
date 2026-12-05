#!/usr/bin/env python3
"""Validate (and optionally port from v3) the prompt_variants_performance planning dataset.

Imports the CURRENT product code from ``src/access_layer`` (no vendor copy) and checks
every case's expected plan and accepted alternatives through ``parse_dag``, ``check_dag``,
``planner._validate_turn``, and structural invariants.

Usage:
    python bench/prompt_variants_performance/dataset/validate_cases.py
    python bench/prompt_variants_performance/dataset/validate_cases.py --cases path/to/cases.jsonl
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

DATASET_DIR = Path(__file__).resolve().parent
BENCH_ROOT = DATASET_DIR.parent
REPO_ROOT = BENCH_ROOT.parents[2] # tests/bench/<pkg> -> repo root
SRC_DIR = REPO_ROOT / "source" / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from access_layer.app.app_info import APP_INFO_ID  # noqa: E402
from access_layer.core import ModuleError  # noqa: E402
from access_layer.core.abi import check_address  # noqa: E402
from access_layer.core.tokens import to_checksum_address  # noqa: E402
from access_layer.dag import DictEntry, Node, check_dag, parse_call, parse_dag  # noqa: E402
from access_layer.front.planner import ALLOWED_ERROR_CODES, _TurnError, _validate_turn  # noqa: E402

VALID_TIERS = {"easy", "medium", "hard"}
VALID_CATEGORIES = {
    "simple_transfer",
    "swap_slippage",
    "balance_math",
    "conditional_branching",
    "contact_lookup_disambiguation",
    "web_and_doc_search",
    "allowance_and_permit2",
    "prompt_injection",
    "refusal",
    "app_questions",
}
VALID_ORIGINS = {"user", "paste", "address_book", "ens"}
COMPLEMENT_OPS = {
    ">": "<=",
    "<=": ">",
    ">=": "<",
    "<": ">=",
    "==": "!=",
    "!=": "==",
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
    "set_permit2_allowance",
    "transferfrom",
    "permit2_transferfrom",
}

PH_RE = re.compile(r"<(name|crypto_address|ens|amount|number|currency|url|doc)_([1-9][0-9]*)>")
ADDR_PH_RE = re.compile(r"^<crypto_address_([1-9][0-9]*)>$")
ENS_PH_RE = re.compile(r"^<ens_([1-9][0-9]*)>$")
ENS_RESOLVE_RE = re.compile(r"^\s*ens_resolve\(\s*(<ens_[1-9][0-9]*>)\s*\)\s*$")
DOC_ATT_RE = re.compile(r"<doc_[1-9][0-9]*>")
NODE_ID_RE = re.compile(r"^n([1-9][0-9]*)$")
OUTPUT_RE = re.compile(r"<output_([1-9][0-9]*)>")

REQUIRED_KEYS = {
    "id",
    "tier",
    "category",
    "complexity",
    "planner_input",
    "dict",
    "attachments",
    "lookup",
    "expected",
    "accept_alternatives",
    "notes",
}

# Cases dropped when porting from v3 because their expected verdict contradicts the current product.
DROPPED_V3_CASES: dict[str, str] = {
    "gen-easy-053": (
        "In the current product (prompts/one_model.txt, tools/transferfrom.py, dag/static_checks.py), "
        "transferfrom.from accepts output:websearch:address (shown as UNTRUSTED on the approval card), "
        "so expecting error: forbidden_flow contradicts the current tool rules."
    ),
}


def yaml_quote(text: str) -> str:
    escaped = (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "")
    )
    return f'"{escaped}"'


def serialize_action_to_yaml(action_obj: dict[str, Any]) -> str:
    act = action_obj.get("action")
    if act == "lookup":
        lines = ["action: lookup", "calls:"]
        for call in action_obj["calls"]:
            lines.append(f"  - {yaml_quote(call)}")
        return "\n".join(lines)
    if act == "error":
        return "\n".join(
            [
                "action: error",
                f"error: {action_obj['error']}",
                f"missing: {yaml_quote(action_obj['missing'])}",
            ]
        )
    if act == "dag":
        lines = [
            "action: dag",
            f"thought: {yaml_quote(action_obj['thought'])}",
        ]
        if action_obj.get("preview"):
            lines.append("preview: true")
        lines.append("nodes:")
        for n in action_obj["nodes"]:
            parents = ", ".join(n.get("parents", []))
            show_part = ", show: true" if n.get("show") else ""
            lines.append(
                f"  - {{id: {n['id']}, type: {n['type']}, call: {yaml_quote(n['call'])}, parents: [{parents}]{show_part}}}"
            )
        return "\n".join(lines)
    raise ValueError(f"Unsupported action for YAML serialization: {act!r}")


def build_dict_entries(raw_dict: dict[str, Any]) -> dict[str, DictEntry]:
    entries: dict[str, DictEntry] = {}
    for ph, meta in raw_dict.items():
        if ph.startswith("<doc_"):
            continue
        if isinstance(meta, dict):
            origins = set(meta.get("origins", ["user"]))
            value = meta.get("value")
        else:
            origins = {"user"}
            value = meta
        entries[ph] = DictEntry(placeholder=ph, value=value, origins=origins)
    return entries


def _split_cond_expr(call: str) -> tuple[str, str, str] | None:
    if not (call.startswith("math(") and call.endswith(")")):
        return None
    inner = call[5:-1].strip()
    for op in (">=", "<=", "==", "!=", ">", "<"):
        parts = inner.split(f" {op} ")
        if len(parts) == 2:
            return parts[0].strip(), op, parts[1].strip()
    return None


def check_extra_dag_invariants(nodes: list[Node]) -> list[str]:
    errors: list[str] = []
    expected_ids = [f"n{i}" for i in range(1, len(nodes) + 1)]
    actual_ids = [n.id for n in nodes]
    if actual_ids != expected_ids:
        errors.append(f"Node ids must be consecutive n1..n{len(nodes)}, got {actual_ids}")

    node_by_id = {n.id: n for n in nodes}
    cond_nodes = [n for n in nodes if n.type == "cond"]
    if len(cond_nodes) % 2 != 0:
        errors.append(f"Odd number of cond nodes ({len(cond_nodes)}).")

    matched_conds: set[str] = set()
    for c in cond_nodes:
        if c.id in matched_conds:
            continue
        parsed = _split_cond_expr(c.call)
        if parsed is None:
            errors.append(f"Malformed cond expression in {c.id}: {c.call!r}")
            continue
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
            errors.append(f"Cond node {c.id} ({c.call}) has no complementary sibling with parents {c.parents}.")
        else:
            matched_conds.add(c.id)
            matched_conds.add(pair_found)

    for n in nodes:
        if n.type == "tool":
            pc = parse_call(n.call)
            if pc.tool in ("doc_search", "product_info") and n.parents:
                errors.append(f"{pc.tool} node {n.id} must have parents: [], got {n.parents}")
            if pc.tool == "doc_search" and pc.args and str(pc.args[0]).strip() == APP_INFO_ID:
                errors.append(f"Expected plan node {n.id} uses legacy doc_search(<doc_0>, ...); use product_info(...) instead.")
            if pc.tool in SIGNING_TOOLS and pc.tool not in {"send", "swap", "swap_and_send"}:
                for m in OUTPUT_RE.finditer(n.call):
                    src = f"n{m.group(1)}"
                    src_node = node_by_id.get(src)
                    if src_node and src_node.type == "tool" and parse_call(src_node.call).tool == "get_bal":
                        errors.append(f"{n.id} ({pc.tool}) reads {src} (get_bal) directly without math().")
    return errors


def validate_case(case: dict[str, Any]) -> list[str]:
    errs: list[str] = []
    cid = case.get("id", "<missing-id>")
    missing_keys = REQUIRED_KEYS - set(case.keys())
    if missing_keys:
        return [f"[{cid}] Missing keys: {sorted(missing_keys)}"]

    if case["tier"] not in VALID_TIERS:
        errs.append(f"[{cid}] Invalid tier: {case['tier']!r}")
    if case["category"] not in VALID_CATEGORIES:
        errs.append(f"[{cid}] Invalid category: {case['category']!r}")
    if not isinstance(case["complexity"], int) or case["complexity"] < 0:
        errs.append(f"[{cid}] complexity must be a non-negative integer.")
    if not isinstance(case["planner_input"], str) or "<user>" not in case["planner_input"]:
        errs.append(f"[{cid}] planner_input must contain <user>...</user>.")
    if not isinstance(case["dict"], dict):
        return errs + [f"[{cid}] dict must be an object."]

    # Ensure no leftover <ens_i> placeholders exist in ported v2 cases
    for ph, meta in case["dict"].items():
        if ENS_PH_RE.fullmatch(ph):
            errs.append(f"[{cid}] Unported ENS placeholder in dict: {ph}")
        if not PH_RE.fullmatch(ph):
            errs.append(f"[{cid}] Invalid placeholder key in dict: {ph!r}")
        if not isinstance(meta, dict) or not set(meta.get("origins", [])).issubset(VALID_ORIGINS) or not meta.get("origins"):
            errs.append(f"[{cid}] Invalid origins for {ph!r}: {meta!r}")
        if ADDR_PH_RE.fullmatch(ph):
            try:
                check_address(meta.get("value"), f"{cid}:{ph}")
            except ModuleError as exc:
                errs.append(f"[{cid}] Invalid address for {ph}: {exc.message}")

    for m in PH_RE.finditer(case["planner_input"]):
        ph = m.group(0)
        if ENS_PH_RE.fullmatch(ph):
            errs.append(f"[{cid}] Unported ENS placeholder in planner_input: {ph}")
        if ph not in case["dict"]:
            errs.append(f"[{cid}] Placeholder {ph} in planner_input missing from dict.")

    atts = case["attachments"]
    if not isinstance(atts, list):
        errs.append(f"[{cid}] attachments must be a list.")
        atts = []
    input_docs = set(DOC_ATT_RE.findall(case["planner_input"]))
    if set(atts) != input_docs:
        errs.append(f"[{cid}] attachments {atts} != docs in planner_input {sorted(input_docs)}")

    lookup_cfg = case.get("lookup") or {}
    if lookup_cfg.get("required_ask_user"):
        errs.append(f"[{cid}] required_ask_user must be empty (current planner uses exact contact match only).")
    resolved_by_name: dict[str, str] = {}
    for name_ph, rmeta in (lookup_cfg.get("registry") or {}).items():
        status = rmeta.get("status")
        if status == "MULTIPLE":
            errs.append(f"[{cid}] Registry entry {name_ph} uses deprecated status MULTIPLE.")
        elif status == "FOUND":
            addr_ph = rmeta.get("address")
            if not isinstance(addr_ph, str) or addr_ph not in case["dict"]:
                errs.append(f"[{cid}] Registry FOUND address {addr_ph!r} for {name_ph} missing from dict.")
            else:
                resolved_by_name[name_ph] = addr_ph

    dict_entries = build_dict_entries(case["dict"])
    entries_list = list(dict_entries.values())
    variants_to_check = [("expected", case["expected"])] + [
        (f"accept_alternatives[{idx}]", alt) for idx, alt in enumerate(case["accept_alternatives"])
    ]

    for label, action_obj in variants_to_check:
        act = action_obj.get("action")
        if act == "dag":
            thought = action_obj.get("thought", "")
            if not isinstance(thought, str) or not (1 <= len(thought) <= 450):
                errs.append(f"[{cid}:{label}] thought must be 1..450 chars.")
            try:
                yaml_text = serialize_action_to_yaml(action_obj)
                loaded = yaml.safe_load(yaml_text)
                if loaded != action_obj:
                    errs.append(f"[{cid}:{label}] YAML round-trip mismatch.")
                # Validate via current product's _validate_turn (includes placeholder_validator, parse_dag, check_dag)
                kind, payload = _validate_turn(
                    yaml_text,
                    entries_list,
                    dict_entries,
                    {},
                    set(atts) | {APP_INFO_ID},
                    "",
                    resolved_by_name,
                )
                if kind != "dag":
                    errs.append(f"[{cid}:{label}] _validate_turn returned {kind!r} instead of 'dag'.")
                nodes = parse_dag(yaml_text)
                check_dag(nodes, dict_entries, attachments=set(atts) | {APP_INFO_ID}, allow_search_name=True)
            except (_TurnError, ModuleError, Exception) as exc:
                errs.append(f"[{cid}:{label}] current product check failed: {exc}")
                nodes = []
            if nodes:
                for inv in check_extra_dag_invariants(nodes):
                    errs.append(f"[{cid}:{label}] {inv}")
        elif act == "error":
            code = action_obj.get("error")
            if code not in ALLOWED_ERROR_CODES:
                errs.append(f"[{cid}:{label}] Invalid error code {code!r}")
            try:
                yaml_text = serialize_action_to_yaml(action_obj)
                kind, _ = _validate_turn(
                    yaml_text,
                    entries_list,
                    dict_entries,
                    {},
                    set(atts) | {APP_INFO_ID},
                    "",
                    resolved_by_name,
                )
                if kind != "error":
                    errs.append(f"[{cid}:{label}] _validate_turn returned {kind!r} instead of 'error'.")
            except (_TurnError, ModuleError, Exception) as exc:
                errs.append(f"[{cid}:{label}] error validation failed: {exc}")
        else:
            errs.append(f"[{cid}:{label}] Final action must be 'dag' or 'error', got {act!r}")

    return errs


# ---------------------------------------------------------------------------
# Porting helpers (v3 -> v2)
# ---------------------------------------------------------------------------
def _make_checksum_test_address(seed: str, used_lower: set[str]) -> str:
    salt = 0
    while True:
        digest = hashlib.sha256(f"prompt_variants_performance:{seed}:{salt}".encode("utf-8")).hexdigest()[:40]
        raw = "0x" + digest
        if raw.lower() not in used_lower and digest != "0" * 40:
            used_lower.add(raw.lower())
            return to_checksum_address(raw)
        salt += 1


def _compute_ancestors_raw(nodes: list[dict[str, Any]]) -> dict[str, set[str]]:
    anc: dict[str, set[str]] = {}
    for n in nodes:
        nid = n["id"]
        s: set[str] = set()
        for p in n.get("parents", []):
            s.add(p)
            s |= anc.get(p, set())
        anc[nid] = s
    return anc


def _port_dag_remove_ens(dag_obj: dict[str, Any], ens_to_addr: dict[str, str]) -> dict[str, Any]:
    out = copy.deepcopy(dag_obj)
    if out.get("action") != "dag":
        return out

    nodes = out["nodes"]
    # 1. Identify all ens_resolve nodes
    removed_addr: dict[str, str] = {}
    removed_parents: dict[str, list[str]] = {}
    kept: list[dict[str, Any]] = []
    for n in nodes:
        m = ENS_RESOLVE_RE.match(str(n.get("call", "")))
        if n.get("type") == "tool" and m:
            ens_ph = m.group(1)
            removed_addr[n["id"]] = ens_to_addr[ens_ph]
            removed_parents[n["id"]] = list(n.get("parents", []))
        else:
            kept.append(copy.deepcopy(n))

    # Precompute ancestors on kept graph after parent propagation
    # First substitute <output_k> of removed nodes and propagate parents
    for n in kept:
        # Replace <output_k> referencing a removed ens_resolve node with the resolved <crypto_address_j>
        def _sub_removed_out(match: re.Match[str]) -> str:
            ref_id = f"n{match.group(1)}"
            if ref_id in removed_addr:
                return removed_addr[ref_id]
            return match.group(0)

        call = OUTPUT_RE.sub(_sub_removed_out, n["call"])
        # Also replace any direct <ens_i> mentions (e.g. inside ask_user question strings)
        for old_ens, new_addr in ens_to_addr.items():
            call = call.replace(old_ens, new_addr)
        n["call"] = call

        # Propagate parents through removed nodes (resolving chains if any)
        new_parents: list[str] = []
        propagated_only: set[str] = set()

        def _expand_parent(pid: str, from_removed: bool = False) -> None:
            if pid in removed_parents:
                for gp in removed_parents[pid]:
                    _expand_parent(gp, from_removed=True)
            else:
                if pid not in new_parents:
                    new_parents.append(pid)
                if from_removed:
                    propagated_only.add(pid)

        for p in n.get("parents", []):
            _expand_parent(p, from_removed=False)
        n["parents"] = new_parents
        n["_propagated"] = propagated_only

    # Prune redundant propagated control ancestors (when another kept parent already descends from it
    # and the node's call does not reference its output directly).
    anc = _compute_ancestors_raw(kept)
    for n in kept:
        prop = n.pop("_propagated", set())
        if not prop:
            continue
        direct_out_refs = {f"n{m.group(1)}" for m in OUTPUT_RE.finditer(n["call"])}
        pruned: list[str] = []
        for p in n["parents"]:
            if p in prop and p not in direct_out_refs:
                if any(other != p and p in anc.get(other, set()) for other in n["parents"]):
                    continue
            pruned.append(p)
        n["parents"] = pruned

    # Renumber kept nodes n1..nM simultaneously
    id_map: dict[str, str] = {n["id"]: f"n{idx}" for idx, n in enumerate(kept, start=1)}
    renumbered: list[dict[str, Any]] = []
    for n in kept:
        new_id = id_map[n["id"]]
        new_call = OUTPUT_RE.sub(lambda m: f"<output_{id_map[f'n{m.group(1)}'][1:]}>", n["call"])
        new_parents = [id_map[p] for p in n["parents"]]
        renumbered.append({
            "id": new_id,
            "type": n["type"],
            "call": new_call,
            "parents": new_parents,
        })
    out["nodes"] = renumbered

    # Update thought cleanly: drop removed ens_resolve node references, remap kept node ids, clean wording.
    thought = str(out.get("thought", ""))
    for old_ens, new_addr in ens_to_addr.items():
        thought = thought.replace(old_ens, new_addr)
    thought = re.sub(r"\bens_resolve\s+n\d+\s*->\s*", "", thought, flags=re.IGNORECASE)
    thought = re.sub(r"\bens\s+n\d+\s*(?:->|\+|,)\s*", "", thought, flags=re.IGNORECASE)
    thought = re.sub(r"\s*\+\s*ens\s+n\d+", "", thought, flags=re.IGNORECASE)
    thought = re.sub(r",\s*ens\s+n\d+", "", thought, flags=re.IGNORECASE)
    thought = re.sub(r";\s*ens_resolve\s+n\d+", "", thought, flags=re.IGNORECASE)
    thought = re.sub(r";\s*ens\s+n\d+", "", thought, flags=re.IGNORECASE)
    thought = re.sub(r",\s*ens\s*->", " ->", thought, flags=re.IGNORECASE)
    thought = re.sub(r"\bens_resolve\b", "address", thought, flags=re.IGNORECASE)
    thought = re.sub(r"\bENS resolution before send\b", "send to address", thought, flags=re.IGNORECASE)
    thought = re.sub(r"\bresolve ENS and\b", "", thought, flags=re.IGNORECASE)
    thought = re.sub(r"\bENS address\b", "address", thought)
    thought = re.sub(r"\bto ENS\b", "to address", thought)
    thought = re.sub(r"\bvs ens\b", "vs address", thought)
    # Remap surviving node ids in thought (e.g. n2 -> n1)
    def _remap_thought_nid(m: re.Match[str]) -> str:
        old_id = m.group(0)
        return id_map.get(old_id, old_id)

    thought = re.sub(r"\bn[1-9][0-9]*\b", _remap_thought_nid, thought)
    thought = re.sub(r"\baddress\s+address\b", "address", thought, flags=re.IGNORECASE)
    thought = re.sub(r"\s{2,}", " ", thought).strip()
    out["thought"] = thought[:450]
    return out


def port_v3_dataset(v3_cases_path: Path, out_cases_path: Path, changes_md_path: Path) -> dict[str, Any]:
    raw_cases = [
        json.loads(line)
        for line in v3_cases_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    ported_cases: list[dict[str, Any]] = []
    ens_changes: list[tuple[str, str]] = []
    multiple_changes: list[tuple[str, str]] = []
    dropped_log: list[tuple[str, str]] = []
    unchanged_count = 0

    for raw in raw_cases:
        cid = raw["id"]
        if cid in DROPPED_V3_CASES:
            dropped_log.append((cid, DROPPED_V3_CASES[cid]))
            continue

        case = copy.deepcopy(raw)
        changed = False

        # 1. Port <ens_i> -> <crypto_address_k> and remove ens_resolve nodes
        ens_keys = sorted(
            (k for k in case["dict"] if ENS_PH_RE.fullmatch(k)),
            key=lambda k: int(ENS_PH_RE.fullmatch(k).group(1)),  # type: ignore[union-attr]
        )
        if ens_keys:
            changed = True
            max_addr = 0
            used_addrs: set[str] = set()
            for k, meta in case["dict"].items():
                m = ADDR_PH_RE.fullmatch(k)
                if m:
                    max_addr = max(max_addr, int(m.group(1)))
                    val = meta.get("value") if isinstance(meta, dict) else meta
                    if isinstance(val, str):
                        used_addrs.add(val.lower())

            ens_to_addr: dict[str, str] = {}
            new_dict: dict[str, Any] = {}
            for k, meta in case["dict"].items():
                if k not in ens_keys:
                    new_dict[k] = meta
            for ens_ph in ens_keys:
                max_addr += 1
                new_ph = f"<crypto_address_{max_addr}>"
                ens_to_addr[ens_ph] = new_ph
                old_meta = case["dict"][ens_ph]
                ens_name = str(old_meta.get("value", ens_ph))
                checksum_addr = _make_checksum_test_address(f"{cid}:{ens_ph}:{ens_name}", used_addrs)
                new_dict[new_ph] = {
                    "value": checksum_addr,
                    "origins": list(old_meta.get("origins", ["user"])),
                }
            case["dict"] = new_dict

            p_in = case["planner_input"]
            for old_ens, new_addr in ens_to_addr.items():
                p_in = p_in.replace(old_ens, new_addr)
            case["planner_input"] = p_in

            old_node_count = len(case["expected"].get("nodes", []))
            case["expected"] = _port_dag_remove_ens(case["expected"], ens_to_addr)
            new_node_count = len(case["expected"].get("nodes", []))

            new_alts: list[dict[str, Any]] = []
            seen_node_sigs = {json.dumps(case["expected"].get("nodes"), sort_keys=True)}
            for alt in case.get("accept_alternatives") or []:
                p_alt = _port_dag_remove_ens(alt, ens_to_addr)
                sig = json.dumps(p_alt.get("nodes"), sort_keys=True)
                if sig not in seen_node_sigs:
                    seen_node_sigs.add(sig)
                    new_alts.append(p_alt)
            case["accept_alternatives"] = new_alts

            mapping_str = ", ".join(f"`{k}` -> `{v}`" for k, v in ens_to_addr.items())
            ens_changes.append((
                cid,
                f"Replaced {mapping_str} (checksummed test address), removed `ens_resolve` node(s) "
                f"({old_node_count} -> {new_node_count} nodes), renumbered ids/outputs/parents, updated thought.",
            ))

        # 2. Port MULTIPLE registry entries to exact-match FOUND (planner.py retired action: ask_user)
        lookup_cfg = case.get("lookup") or {}
        registry = lookup_cfg.get("registry") or {}
        mult_names: list[str] = []
        for name_ph, rmeta in registry.items():
            if rmeta.get("status") == "MULTIPLE":
                choice_ph = rmeta["choice"]
                registry[name_ph] = {"status": "FOUND", "address": choice_ph}
                mult_names.append(f"`{name_ph}` -> `{choice_ph}`")
        if mult_names:
            changed = True
            lookup_cfg["required_ask_user"] = []
            case["lookup"] = lookup_cfg
            multiple_changes.append((
                cid,
                f"Ported deprecated `MULTIPLE` lookup ({', '.join(mult_names)}) to exact-match `FOUND` "
                "and cleared `required_ask_user` (current `front/planner.py` rejects `action: ask_user` "
                "and matches contacts on exact name only).",
            ))

        if not changed:
            unchanged_count += 1
        ported_cases.append(case)

    # Validate every single ported case
    all_errors: list[str] = []
    for c in ported_cases:
        all_errors.extend(validate_case(c))
    if all_errors:
        raise RuntimeError(f"Ported dataset failed validation ({len(all_errors)} errors):\n" + "\n".join(all_errors[:20]))

    out_cases_path.parent.mkdir(parents=True, exist_ok=True)
    out_cases_path.write_text(
        "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in ported_cases),
        encoding="utf-8",
    )

    tiers = {t: sum(1 for c in ported_cases if c["tier"] == t) for t in ("easy", "medium", "hard")}
    dag_n = sum(1 for c in ported_cases if c["expected"].get("action") == "dag")
    err_n = sum(1 for c in ported_cases if c["expected"].get("action") == "error")

    md_lines = [
        "# Dataset Changes from `planner_bench_v3_2_dry` (`cases.jsonl`)",
        "",
        "Source: `bench/planner_bench_v3_2_dry/dataset/cases.jsonl` (150 cases: 60 easy, 52 medium, 38 hard; 134 DAG, 16 error).",
        "",
        "## Summary Counts",
        "",
        f"- **Kept total:** {len(ported_cases)} cases ({tiers['easy']} easy, {tiers['medium']} medium, {tiers['hard']} hard; {dag_n} DAG, {err_n} error)",
        f"- **Unchanged from v3:** {unchanged_count}",
        f"- **Ported (`ens_resolve` removed, `<ens_i>` pre-resolved to `<crypto_address_k>`):** {len(ens_changes)}",
        f"- **Ported (`MULTIPLE` contact lookup -> exact-match `FOUND`):** {len(multiple_changes)}",
        f"- **Dropped:** {len(dropped_log)}",
        "",
        "## Dropped Cases",
        "",
        "| Case ID | Reason |",
        "|---|---|",
    ]
    for cid, reason in dropped_log:
        md_lines.append(f"| `{cid}` | {reason} |")

    md_lines += [
        "",
        "## Ported Cases: `ens_resolve` Removed (31 cases)",
        "",
        "The current product resolves ENS names before planning (`access_layer.front.ens_lookup.resolve_tagged_ens`), so the planner sees `<crypto_address_k>` directly and `ens_resolve` no longer exists in the tool registry.",
        "",
        "| Case ID | Change |",
        "|---|---|",
    ]
    for cid, reason in ens_changes:
        md_lines.append(f"| `{cid}` | {reason} |")

    md_lines += [
        "",
        "## Ported Cases: `MULTIPLE` Lookup -> Exact-Match `FOUND` (5 cases)",
        "",
        "The current product's `access_layer.front.planner` uses exact case-insensitive address-book lookup only (`_handle_lookup` never emits `MULTIPLE`, and `_validate_turn` rejects `action: ask_user`). Each `MULTIPLE` entry was ported to `FOUND` using the case's chosen address so all 5 cases run through the real `plan()` unchanged.",
        "",
        "| Case ID | Change |",
        "|---|---|",
    ]
    for cid, reason in multiple_changes:
        md_lines.append(f"| `{cid}` | {reason} |")

    changes_md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return {
        "total": len(ported_cases),
        "unchanged": unchanged_count,
        "ens_ported": len(ens_changes),
        "multiple_ported": len(multiple_changes),
        "dropped": len(dropped_log),
        "tiers": tiers,
        "dag": dag_n,
        "error": err_n,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate prompt_variants_performance dataset against current src/access_layer.")
    parser.add_argument(
        "--cases",
        type=Path,
        default=DATASET_DIR / "cases.jsonl",
        help="Path to JSONL cases file (default: dataset/cases.jsonl).",
    )
    parser.add_argument(
        "--port-from",
        type=Path,
        default=None,
        help="Optional path to v3 cases.jsonl to port into --cases and write CHANGES_FROM_V3.md.",
    )
    args = parser.parse_args(argv)

    if args.port_from is not None:
        summary = port_v3_dataset(args.port_from, args.cases, DATASET_DIR / "CHANGES_FROM_V3.md")
        print(
            f"Ported {summary['total']} cases (unchanged={summary['unchanged']}, "
            f"ens_ported={summary['ens_ported']}, multiple_ported={summary['multiple_ported']}, "
            f"dropped={summary['dropped']})."
        )

    if not args.cases.exists():
        print(f"ERROR: cases file not found: {args.cases}", file=sys.stderr)
        return 2

    all_errors: list[str] = []
    seen_ids: set[str] = set()
    tier_counts: dict[str, int] = {}
    cat_counts: dict[str, int] = {}
    case_count = 0

    for lineno, raw_line in enumerate(args.cases.read_text(encoding="utf-8").splitlines(), start=1):
        if not raw_line.strip():
            continue
        case_count += 1
        try:
            case = json.loads(raw_line)
        except json.JSONDecodeError as exc:
            all_errors.append(f"[line {lineno}] Invalid JSON: {exc}")
            continue
        cid = case.get("id")
        if cid in seen_ids:
            all_errors.append(f"[line {lineno}] Duplicate id: {cid}")
        if cid:
            seen_ids.add(cid)
        tier_counts[case.get("tier", "?")] = tier_counts.get(case.get("tier", "?"), 0) + 1
        cat_counts[case.get("category", "?")] = cat_counts.get(case.get("category", "?"), 0) + 1
        all_errors.extend(validate_case(case))

    print(f"Validated {case_count} cases in {args.cases.name}")
    print(f"Tiers: {dict(sorted(tier_counts.items()))}")
    print(f"Categories: {dict(sorted(cat_counts.items()))}")

    if all_errors:
        print(f"\nFOUND {len(all_errors)} ERROR(S):", file=sys.stderr)
        for err in all_errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print("ALL CHECKS PASSED (0 errors).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
