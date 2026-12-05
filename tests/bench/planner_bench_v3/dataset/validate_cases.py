#!/usr/bin/env python3
"""Validate dataset JSONL cases, grammar acceptance, and prompt-variant DAG examples."""

from __future__ import annotations

import argparse
import json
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
from access_layer.dag import DictEntry, Node, check_dag, parse_call, parse_dag  # noqa: E402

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
}
VALID_ORIGINS = {"user", "paste", "address_book"}
VALID_ERROR_CODES = {
    "ambiguous_prompt",
    "unknown_contact",
    "forbidden_flow",
    "needs_explicit_steps",
}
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
    "transferfrom",
}
PH_RE = re.compile(
    r"<(name|crypto_address|ens|amount|number|currency|url|doc)_([1-9][0-9]*)>"
)
DOC_ATT_RE = re.compile(r"<doc_[1-9][0-9]*>")
NODE_ID_RE = re.compile(r"^n[1-9][0-9]*$")
NAME_PH_RE = re.compile(r"^<name_[1-9][0-9]*>$")
OPTION_PH_RE = re.compile(r"^<option_[1-9][0-9]*>$")
CHECK_REGISTRY_RE = re.compile(r"^check_registry\(<name_[1-9][0-9]*>\)$")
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


def yaml_quote(text: str) -> str:
    """Escape a string as a single-line YAML double-quoted scalar matching dag.gbnf."""
    escaped = (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "")
    )
    return f'"{escaped}"'


def serialize_action_to_yaml(action_obj: dict[str, Any]) -> str:
    """Serialize a normalized action dict to canonical YAML matching grammar/dag.gbnf."""
    act = action_obj.get("action")
    if act == "lookup":
        lines = ["action: lookup", "calls:"]
        for call in action_obj["calls"]:
            lines.append(f"  - {yaml_quote(call)}")
        return "\n".join(lines)
    if act == "ask_user":
        lines = ["action: ask_user", "questions:"]
        for q in action_obj["questions"]:
            opts = ", ".join(q["options"])
            lines.append(f"  - question: {yaml_quote(q['question'])}")
            lines.append(f"    options: [{opts}]")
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
            "nodes:",
        ]
        for n in action_obj["nodes"]:
            parents = ", ".join(n.get("parents", []))
            lines.append(
                f"  - {{id: {n['id']}, type: {n['type']}, call: {yaml_quote(n['call'])}, parents: [{parents}]}}"
            )
        return "\n".join(lines)
    raise ValueError(f"Unknown action: {act!r}")


def validate_against_json_schema(obj: Any) -> list[str]:
    """Validate an action object against the exact rules of grammar/dag.schema.json."""
    errors: list[str] = []
    if not isinstance(obj, dict):
        return ["Top-level response must be a JSON/YAML object."]
    act = obj.get("action")
    if act == "lookup":
        if set(obj.keys()) != {"action", "calls"}:
            errors.append(f"lookup keys mismatch: {sorted(obj.keys())}")
        calls = obj.get("calls")
        if not isinstance(calls, list) or not calls:
            errors.append("lookup.calls must be a non-empty list.")
        else:
            for c in calls:
                if not isinstance(c, str) or not CHECK_REGISTRY_RE.match(c):
                    errors.append(f"Invalid lookup call: {c!r}")
    elif act == "ask_user":
        if set(obj.keys()) != {"action", "questions"}:
            errors.append(f"ask_user keys mismatch: {sorted(obj.keys())}")
        qs = obj.get("questions")
        if not isinstance(qs, list) or not qs:
            errors.append("ask_user.questions must be a non-empty list.")
        else:
            for q in qs:
                if not isinstance(q, dict) or set(q.keys()) != {"question", "options"}:
                    errors.append(f"ask_user question malformed: {q!r}")
                    continue
                if not isinstance(q["question"], str) or not q["question"]:
                    errors.append("ask_user question string must be non-empty.")
                opts = q["options"]
                if not isinstance(opts, list) or not opts or any(
                    not isinstance(o, str) or not OPTION_PH_RE.match(o) for o in opts
                ):
                    errors.append(f"ask_user options invalid: {opts!r}")
    elif act == "error":
        if set(obj.keys()) != {"action", "error", "missing"}:
            errors.append(f"error keys mismatch: {sorted(obj.keys())}")
        if obj.get("error") not in VALID_ERROR_CODES:
            errors.append(f"Invalid error code: {obj.get('error')!r}")
        missing = obj.get("missing")
        if not isinstance(missing, str) or not missing:
            errors.append("error.missing must be a non-empty string.")
    elif act == "dag":
        if set(obj.keys()) != {"action", "thought", "nodes"}:
            errors.append(f"dag keys mismatch: {sorted(obj.keys())}")
        thought = obj.get("thought")
        if not isinstance(thought, str) or not (1 <= len(thought) <= 450):
            tlen = len(thought) if isinstance(thought, str) else None
            errors.append(f"dag.thought must be 1..450 chars (got {tlen}).")
        nodes = obj.get("nodes")
        if not isinstance(nodes, list) or not (1 <= len(nodes) <= 40):
            errors.append("dag.nodes must contain 1..40 nodes.")
        else:
            for n in nodes:
                if not isinstance(n, dict) or set(n.keys()) != {"id", "type", "call", "parents"}:
                    errors.append(f"dag node keys invalid: {n!r}")
                    continue
                if not isinstance(n["id"], str) or not NODE_ID_RE.match(n["id"]):
                    errors.append(f"Invalid node id: {n['id']!r}")
                if n["type"] not in {"tool", "math", "cond"}:
                    errors.append(f"Invalid node type: {n['type']!r}")
                if not isinstance(n["call"], str) or not n["call"]:
                    errors.append(f"Invalid node call: {n['call']!r}")
                parents = n["parents"]
                if not isinstance(parents, list) or any(
                    not isinstance(p, str) or not NODE_ID_RE.match(p) for p in parents
                ):
                    errors.append(f"Invalid node parents: {parents!r}")
    else:
        errors.append(f"Invalid action: {act!r}")
    return errors


def validate_gbnf_yaml_roundtrip(obj: dict[str, Any]) -> list[str]:
    """Serialize to canonical GBNF YAML and re-parse with yaml.safe_load."""
    errors: list[str] = []
    try:
        yaml_text = serialize_action_to_yaml(obj)
    except Exception as exc:
        return [f"Cannot serialize to GBNF YAML: {exc}"]

    if obj.get("action") == "dag":
        thought_line = yaml_text.splitlines()[1]
        inner = thought_line.removeprefix("thought: ")
        # Approximate GBNF token budget check inside outer quotes
        if not (inner.startswith('"') and inner.endswith('"')):
            errors.append("GBNF thought line missing outer quotes.")
        if "\r" in inner or "\n" in inner:
            errors.append("GBNF thought contains raw newline.")

    loaded = yaml.safe_load(yaml_text)
    if loaded != obj:
        errors.append("YAML round-trip mismatch against original object.")
    return errors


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
    """Check complementary cond pairs, monotonic ids, and get_bal -> signing rule."""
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
            if pc.tool == "doc_search" and n.parents:
                errors.append(f"doc_search node {n.id} must have parents: [], got {n.parents}")
            if pc.tool in SIGNING_TOOLS and pc.tool not in {"send", "swap", "swap_and_send"}:
                for m in OUTPUT_RE.finditer(n.call):
                    src = f"n{m.group(1)}"
                    src_node = node_by_id.get(src)
                    if src_node and src_node.type == "tool" and parse_call(src_node.call).tool == "get_bal":
                        errors.append(f"{n.id} ({pc.tool}) reads {src} (get_bal) directly without math().")
    return errors


def build_dict_entries(raw_dict: dict[str, Any]) -> dict[str, DictEntry]:
    entries: dict[str, DictEntry] = {}
    for ph, meta in raw_dict.items():
        if isinstance(meta, dict):
            origins = set(meta.get("origins", ["user"]))
            value = meta.get("value")
        else:
            origins = {"user"}
            value = meta
        entries[ph] = DictEntry(placeholder=ph, value=value, origins=origins)
    return entries


def validate_case(case: dict[str, Any], check_grammar: bool) -> list[str]:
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

    for ph, meta in case["dict"].items():
        if not PH_RE.fullmatch(ph):
            errs.append(f"[{cid}] Invalid placeholder key in dict: {ph!r}")
        if not isinstance(meta, dict) or not set(meta.get("origins", [])).issubset(VALID_ORIGINS) or not meta.get("origins"):
            errs.append(f"[{cid}] Invalid origins for {ph!r}: {meta!r}")

    for m in PH_RE.finditer(case["planner_input"]):
        ph = m.group(0)
        if ph not in case["dict"]:
            errs.append(f"[{cid}] Placeholder {ph} in planner_input missing from dict.")

    atts = case["attachments"]
    if not isinstance(atts, list):
        errs.append(f"[{cid}] attachments must be a list.")
        atts = []
    input_docs = set(DOC_ATT_RE.findall(case["planner_input"]))
    if set(atts) != input_docs:
        errs.append(f"[{cid}] attachments {atts} != docs in planner_input {sorted(input_docs)}")

    dict_entries = build_dict_entries(case["dict"])
    variants_to_check = [("expected", case["expected"])] + [
        (f"accept_alternatives[{idx}]", alt) for idx, alt in enumerate(case["accept_alternatives"])
    ]

    for label, action_obj in variants_to_check:
        if check_grammar:
            for gerr in validate_against_json_schema(action_obj):
                errs.append(f"[{cid}:{label}] JSON schema error: {gerr}")
            for yerr in validate_gbnf_yaml_roundtrip(action_obj):
                errs.append(f"[{cid}:{label}] GBNF YAML error: {yerr}")

        if action_obj.get("action") == "dag":
            try:
                nodes = [
                    Node(id=n["id"], type=n["type"], call=n["call"], parents=list(n.get("parents", [])))
                    for n in action_obj["nodes"]
                ]
                check_dag(nodes, dict_entries, attachments=set(atts))
            except (ModuleError, Exception) as exc:
                errs.append(f"[{cid}:{label}] check_dag failed: {exc}")
                nodes = []
            if nodes:
                for inv in check_extra_dag_invariants(nodes):
                    errs.append(f"[{cid}:{label}] {inv}")
        elif action_obj.get("action") == "error":
            if action_obj.get("error") not in VALID_ERROR_CODES:
                errs.append(f"[{cid}:{label}] Invalid error code {action_obj.get('error')!r}")
        else:
            errs.append(f"[{cid}:{label}] Final expected/alt action must be 'dag' or 'error', got {action_obj.get('action')!r}")

    return errs


def extract_prompt_dag_blocks(prompt_path: Path) -> list[tuple[int, str]]:
    """Extract embedded `action: dag` YAML blocks from a prompt file."""
    lines = prompt_path.read_text(encoding="utf-8").splitlines()
    blocks: list[tuple[int, str]] = []
    i = 0
    while i < len(lines):
        if lines[i].strip() == "action: dag":
            start = i
            base_indent = len(lines[i]) - len(lines[i].lstrip())
            collected = [lines[i]]
            saw_nodes = False
            i += 1
            while i < len(lines):
                line = lines[i]
                stripped = line.strip()
                if not stripped or line.startswith(("===", "#", "Turn ", "Example ", "User:", "Out:")):
                    break
                indent = len(line) - len(line.lstrip())
                if indent < base_indent:
                    break
                if indent == base_indent:
                    if saw_nodes:
                        if not (stripped.startswith("- ") or stripped.startswith("thought:")):
                            break
                    elif not stripped.startswith(("thought:", "nodes:")):
                        break
                if stripped == "nodes:" or stripped.startswith("nodes:"):
                    saw_nodes = True
                collected.append(line)
                i += 1
            block_text = "\n".join(collected)
            # Skip template placeholders like `call: "..."`
            if 'call: "..."' not in block_text:
                blocks.append((start + 1, block_text))
        else:
            i += 1
    return blocks


def validate_prompt_examples(prompts_dir: Path, check_grammar: bool) -> list[str]:
    errs: list[str] = []
    for path in sorted(prompts_dir.glob("*.txt")):
        blocks = extract_prompt_dag_blocks(path)
        for lineno, yaml_text in blocks:
            try:
                obj = yaml.safe_load(yaml_text)
            except Exception as exc:
                errs.append(f"[{path.name}:L{lineno}] YAML parse failed: {exc}")
                continue
            if not isinstance(obj, dict) or "nodes" not in obj:
                continue
            if check_grammar:
                for gerr in validate_against_json_schema(obj):
                    errs.append(f"[{path.name}:L{lineno}] Schema error: {gerr}")
            # Build permissive synthetic DictEntries for placeholders present in the example
            placeholders = {m.group(0) for m in PH_RE.finditer(yaml_text)}
            dict_entries: dict[str, DictEntry] = {}
            attachments: set[str] = set()
            for ph in placeholders:
                if ph.startswith("<doc_"):
                    attachments.add(ph)
                origins = {"user", "address_book"} if ph.startswith("<crypto_address_") else {"user"}
                dict_entries[ph] = DictEntry(placeholder=ph, value="mock", origins=origins)
            try:
                nodes = parse_dag(yaml_text)
                check_dag(nodes, dict_entries, attachments=attachments)
                for inv in check_extra_dag_invariants(nodes):
                    errs.append(f"[{path.name}:L{lineno}] {inv}")
            except (ModuleError, Exception) as exc:
                errs.append(f"[{path.name}:L{lineno}] check_dag failed: {exc}")
    return errs


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate planner_bench_v2 cases and prompt examples.")
    parser.add_argument(
        "--cases",
        type=Path,
        default=PACKAGE_ROOT / "dataset" / "seed_cases.jsonl",
        help="Path to JSONL cases file.",
    )
    parser.add_argument(
        "--check-grammar",
        action="store_true",
        help="Also verify every expected/alternative answer conforms to dag.schema.json and dag.gbnf.",
    )
    parser.add_argument(
        "--skip-prompts",
        action="store_true",
        help="Skip validating embedded DAG examples inside prompts/*.txt.",
    )
    args = parser.parse_args()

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
        all_errors.extend(validate_case(case, check_grammar=args.check_grammar))

    if not args.skip_prompts:
        all_errors.extend(validate_prompt_examples(PACKAGE_ROOT / "prompts", check_grammar=args.check_grammar))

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
