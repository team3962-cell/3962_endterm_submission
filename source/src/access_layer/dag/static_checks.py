"""Static checks on the model's DAG (addendum 6.7). Each failure has its own code.

Purpose:
    Validate DAG node IDs, call grammar, tool permissions, placeholder/attachment/output
    references, literal bounds, argument and math/cond operand kinds, display-only
    websearch/doc_search outputs, description strings, spender names, trusted
    transferfrom / permit2_transferfrom sources, condition pairing, branch merges, and wallet-to-web isolation.

Inputs / Outputs:
    - dict_map(dict_entries, default_origins=None) -> dict[str, DictEntry]
    - check_dag(nodes, dict_entries, tools=None, max_nodes=40, known_spenders=None,
                enabled_tools=None, attachments=None, search_name_consent=None,
                allow_search_name=False) -> None

Failure codes (ModuleError with module="dag.static_checks"):
    - bad_dict, too_many_nodes, bad_id, duplicate_parent, bad_parent, grammar,
      type_mismatch, cond_operator, math_operator, unknown_tool, tool_disabled,
      output_not_parent, unknown_placeholder, unknown_attachment, attachment_position,
      literal_position, literal_bound, arg_count, arg_type, string_placeholder,
      bad_websearch_type, bad_doc_search_type, bad_description, description_too_long,
      untrusted_in_description, unknown_spender, bad_string_argument,
      text_output_used, cond_pairing, branch_merge, wallet_to_web,
      wallet_data_in_query, name_in_search_query, untrusted_in_query, doc_search_has_parents, bad_display,
      planner_only_amount.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Optional

from ..core import ModuleError
from .models import Arg, DictEntry, Node, ParsedCall, node_num
from .parser import COND_OPS, MATH_OPS, parse_call

MOD = "dag.static_checks"
COMPLEMENT = {">": "<=", "<=": ">", ">=": "<", "<": ">=", "==": "!=", "!=": "=="}
WEBSEARCH_TYPES = frozenset({"address", "amount", "yes_no", "text"})
DOC_SEARCH_TYPES = frozenset({"address", "amount", "currency", "yes_no", "text"})
WEBSEARCH_SOURCE_PLACEHOLDERS = frozenset({"number", "url", "currency"})
_NAME_IN_SEARCH_MSG = (
    "websearch source must not contain a name placeholder (<name_k>); search without the name or use a URL"
)
MAX_DESCRIPTION = 80
YES_NO_OUTPUT_KINDS = frozenset({"output:ask_user", "output:websearch:yes_no", "output:doc_search:yes_no"})
# Reads of the user's own wallet data (and the app's record of their approvals): never fed to a web search.
WALLET_READ_TOOLS = frozenset(
    {"get_bal", "allowance", "get_permit2_allowance", "get_permit2_expiry_time", "list_approvals"}
)
SPENDER_STRING_TOOLS = frozenset({
    "approve",
    "permit",
    "sign_permit2_permit",
    "set_permit2_allowance",
    "revoke_allowance",
    "allowance",
    "get_permit2_allowance",
    "get_permit2_expiry_time",
})
_ID = re.compile(r"^n([1-9]\d*)$")
_INNER_PH = re.compile(r"<([a-z][a-z_]*)_(\d+)>")
_ADDR_RE = re.compile(r"0[xX][0-9a-fA-F]{40}")
_DOC_NAME_ARG0_RE = re.compile(r"^\s*doc_search\(\s*(document[1-9][0-9]*(?:\.[A-Za-z0-9]+)?)\s*(?:,|\))")


def _err(code: str, msg: str, node_id: Optional[str] = None, **details: Any) -> ModuleError:
    if node_id is not None:
        details["node_id"] = node_id
    return ModuleError(MOD, code, msg, details)


def default_tools() -> Any:
    from ..tools import TOOLS

    return TOOLS


def default_spenders() -> set[str]:
    from ..tools.base import DEFAULT_SPENDERS

    return set(DEFAULT_SPENDERS)


def dict_map(dict_entries: Any, default_origins: Optional[set[str]] = None) -> dict[str, DictEntry]:
    """Normalize dict or iterable of DictEntry into placeholder -> DictEntry."""
    if dict_entries is None:
        return {}
    if isinstance(dict_entries, dict):
        origins = set(default_origins) if default_origins is not None else {"user"}
        return {
            k: (v if isinstance(v, DictEntry) else DictEntry(placeholder=k, value=v, origins=set(origins)))
            for k, v in dict_entries.items()
        }
    if isinstance(dict_entries, (str, bytes)) or not isinstance(dict_entries, Iterable):
        raise _err("bad_dict", f"dict_entries must be a dict or iterable of DictEntry, got {type(dict_entries).__name__}")
    out: dict[str, DictEntry] = {}
    for entry in dict_entries:
        if not isinstance(entry, DictEntry):
            raise _err("bad_dict", f"expected DictEntry, got {type(entry).__name__}")
        out[entry.placeholder] = entry
    return out


# A planner-written number: non-negative, plain ASCII digits, at most 30 before the point (no leading zeros)
# and at most 18 after it (0.5 for "half" is fine). No sign, exponent or bare ".5".
_PLAIN_NUMBER = re.compile(r"(?:0|[1-9][0-9]{0,29})(?:\.[0-9]{1,18})?")


def literal_ok(raw: str) -> bool:
    """'yes', 'no', or a non-negative plain decimal number (max 30 whole digits, max 18 decimals)."""
    return raw in ("yes", "no") or _PLAIN_NUMBER.fullmatch(raw) is not None


def _ancestors(nodes: list[Node]) -> dict[str, set[str]]:
    anc: dict[str, set[str]] = {}
    for n in nodes:  # ids are ordered, parents lower
        s: set[str] = set()
        for p in n.parents:
            s.add(p)
            s |= anc[p]
        anc[n.id] = s
    return anc


def _refs(a: Arg) -> Iterable[tuple[str, int, str]]:
    if a.kind in ("placeholder", "output"):
        yield a.ptype or "", a.index or 0, a.raw
    elif a.kind == "string":
        for m in _INNER_PH.finditer(a.raw):
            yield m.group(1), int(m.group(2)), m.group(0)


def _is_yn_literal(a: Arg) -> bool:
    return a.kind == "literal" and a.raw in ("yes", "no")


def _is_yn_output(kind: str) -> bool:
    return kind in YES_NO_OUTPUT_KINDS


def bind_tool_args(spec: Any, pc_args: list[Arg]) -> list[tuple[int, Arg, Any]]:
    """Pair parsed call args with ToolSpec.args, allowing optional trailing `exchange` when the prior optional arg is omitted."""
    specs = spec.args
    if (
        len(specs) >= 2
        and len(pc_args) == len(specs) - 1
        and specs[-1].name == "exchange"
        and specs[-1].optional
        and specs[-2].optional
        and pc_args[-1].kind == "string"
        and pc_args[-1].raw.strip().lower() != "null"
        and "string" not in specs[-2].accepted
    ):
        bound = [(i, pc_args[i], specs[i]) for i in range(len(pc_args) - 1)]
        bound.append((len(pc_args) - 1, pc_args[-1], specs[-1]))
        return bound
    return [(i, a, s) for i, (a, s) in enumerate(zip(pc_args, specs))]


def check_dag(
    nodes: list[Node],
    dict_entries: Any,
    tools: Any = None,
    max_nodes: int = 40,
    known_spenders: Optional[set[str]] = None,
    enabled_tools: Optional[set[str]] = None,
    attachments: Optional[set[str]] = None,
    search_name_consent: Optional[Iterable[str]] = None,
    allow_search_name: bool = False,
    origin_rules: bool = True,
) -> None:
    """Run all static safety checks on a DAG; raises ModuleError on the first failure."""
    tools = tools if tools is not None else default_tools()
    d = dict_map(dict_entries)
    spenders = known_spenders if known_spenders is not None else default_spenders()
    spenders_lower = {s.strip().lower() for s in spenders if isinstance(s, str) and s.strip()}
    att_ids: set[str] = set(attachments) if attachments is not None else set()
    consent_ids: frozenset[str] = frozenset(search_name_consent or ())

    # 9. size limit (signing-node cap removed)
    if len(nodes) > max_nodes:
        raise _err("too_many_nodes", f"{len(nodes)} nodes > {max_nodes}", count=len(nodes))

    # 1. ids sequential, parents lower
    by_id: dict[str, Node] = {}
    for i, n in enumerate(nodes, start=1):
        if n.id != f"n{i}" or not _ID.match(n.id):
            raise _err("bad_id", f"expected id n{i}, got {n.id!r}", n.id, expected=f"n{i}")
        if len(set(n.parents)) != len(n.parents):
            raise _err("duplicate_parent", "parent listed twice", n.id)
        for p in n.parents:
            if not _ID.match(p) or node_num(p) >= i:
                raise _err("bad_parent", f"parent {p!r} is not a lower id", n.id, parent=p)
        by_id[n.id] = n

    # 2. grammar, tool registration, and enabled_tools permission
    parsed: dict[str, ParsedCall] = {}
    for n in nodes:
        try:
            pc = parse_call(n.call)
        except ModuleError as e:
            if n.type == "tool":
                m_doc_name = _DOC_NAME_ARG0_RE.match(n.call)
                if m_doc_name:
                    raise _err(
                        "unknown_attachment",
                        f"{m_doc_name.group(1)} is not a valid attachment id",
                        n.id,
                        arg=m_doc_name.group(1),
                    )
            raise _err("grammar", e.message, n.id, parser_code=e.code)
        if n.type == "tool" and pc.tool == "math":
            raise _err("type_mismatch", "math call must be type math or cond", n.id)
        if n.type in ("math", "cond") and pc.tool != "math":
            raise _err("type_mismatch", f"type {n.type} must call math", n.id)
        if n.type == "cond" and pc.op not in COND_OPS:
            raise _err("cond_operator", "cond node needs a comparison operator", n.id, op=pc.op)
        if n.type == "math" and pc.op is not None and pc.op not in MATH_OPS:
            raise _err("math_operator", "math node needs + - * / or no operator", n.id, op=pc.op)
        if n.type == "tool" and pc.tool not in tools:
            raise _err("unknown_tool", f"no tool {pc.tool!r}", n.id, tool=pc.tool)
        if n.type in ("math", "cond") and "math" not in tools:
            raise _err("unknown_tool", "no tool 'math'", n.id, tool="math")
        if enabled_tools is not None and pc.tool not in enabled_tools:
            raise _err("tool_disabled", f"tool {pc.tool!r} is disabled", n.id, tool=pc.tool)
        parsed[n.id] = pc

    # 3. placeholders exist, outputs from parents, attachment ids in doc_search[0] only
    for n in nodes:
        pc = parsed[n.id]
        for pos, a in enumerate(pc.args):
            if n.type == "tool" and (
                (pc.tool in ("doc_search", "websearch") and pos == 2)
                or (pc.tool == "product_info" and pos == 0)
            ):
                for ptype, _idx, raw in _refs(a):
                    raise _err(
                        "placeholder_in_description",
                        f"placeholder {raw} is not allowed in {pc.tool} "
                        f"{'question' if pc.tool == 'product_info' else 'description'}; use plain words",
                        n.id,
                        arg=raw,
                        ptype=ptype,
                    )
                continue
            for ptype, idx, raw in _refs(a):
                if ptype == "doc":
                    if not (n.type == "tool" and pc.tool == "doc_search" and pos == 0 and a.kind == "placeholder"):
                        raise _err(
                            "attachment_position",
                            f"attachment {raw} may only be the first argument of doc_search",
                            n.id,
                            arg=raw,
                        )
                    if raw not in att_ids:
                        raise _err("unknown_attachment", f"{raw} not in attachments", n.id, arg=raw)
                    if raw == "<doc_0>":
                        qtype = pc.args[1].raw if len(pc.args) > 1 else None
                        if qtype != "text":
                            raise _err(
                                "app_info_text_only",
                                'the app info document <doc_0> can only be read as text; use product_info("...")',
                                n.id,
                                arg=raw,
                            )
                elif ptype == "output":
                    if f"n{idx}" not in n.parents:
                        raise _err("output_not_parent", f"{raw} is not from a parent", n.id, arg=raw)
                elif raw not in d:
                    raise _err("unknown_placeholder", f"{raw} not in Dict", n.id, arg=raw)
            if n.type == "tool" and pc.tool == "doc_search" and pos == 0 and a.kind == "string":
                raise _err("unknown_attachment", f"{a.raw!r} is not a valid attachment id", n.id, arg=a.raw)

    # 8. literals only in math, bounded
    for n in nodes:
        pc = parsed[n.id]
        for a in pc.args:
            if a.kind == "literal":
                if pc.tool != "math":
                    raise _err("literal_position", "literal outside math", n.id, arg=a.raw)
                if not literal_ok(a.raw):
                    raise _err(
                        "literal_bound",
                        "literal must be 'yes', 'no' or a plain number (at most 30 digits before the point, "
                        "18 after it, no leading zeros)",
                        n.id,
                        arg=a.raw,
                    )

    # 4. accepted types per position (tools, text isolation, descriptions, spenders, math/cond)
    def kind_of(a: Arg) -> str:
        if a.kind == "placeholder":
            return a.ptype or ""
        if a.kind == "output":
            src = by_id[f"n{a.index}"]
            if src.type in ("math", "cond"):
                return f"output:{src.type}"
            src_pc = parsed[src.id]
            if src_pc.tool in ("websearch", "doc_search") and len(src_pc.args) >= 2 and src_pc.args[1].kind == "string":
                return f"output:{src_pc.tool}:{src_pc.args[1].raw}"
            if src_pc.tool == "get_permit2_expiry_time" and len(src_pc.args) >= 4:
                if src_pc.args[3].kind == "string" and src_pc.args[3].raw == "yes":
                    return f"output:{src_pc.tool}:display"
            return f"output:{src_pc.tool}"
        return a.kind  # string | literal

    extract_type_rules = {
        "websearch": (WEBSEARCH_TYPES, "bad_websearch_type"),
        "doc_search": (DOC_SEARCH_TYPES, "bad_doc_search_type"),
    }
    text_output_ids: set[str] = set()
    for n in nodes:
        if n.type != "tool":
            continue
        pc = parsed[n.id]
        spec = tools.get(pc.tool).spec
        req_count = sum(1 for aspec in spec.args if not aspec.optional)
        if not (req_count <= len(pc.args) <= len(spec.args)):
            raise _err(
                "arg_count",
                f"{pc.tool} takes {req_count}..{len(spec.args)} args, got {len(pc.args)}",
                n.id,
            )
        if pc.tool == "product_info":
            text_output_ids.add(n.id)
        if pc.tool in extract_type_rules and len(spec.args) >= 2:
            valid_types, bad_code = extract_type_rules[pc.tool]
            type_arg = pc.args[1]
            type_spec = spec.args[1]
            type_kind = kind_of(type_arg)
            if type_kind not in type_spec.accepted:
                raise _err(
                    "arg_type",
                    f"{type_kind} not accepted for {pc.tool}.{type_spec.name}",
                    n.id,
                    position=1,
                    arg=type_arg.raw,
                    got=type_kind,
                    accepted=type_spec.accepted,
                )
            if type_arg.raw not in valid_types:
                raise _err(
                    bad_code,
                    f"{pc.tool} type must be one of {sorted(valid_types)}, got {type_arg.raw!r}",
                    n.id,
                    type=type_arg.raw,
                )
            if type_arg.raw == "text":
                text_output_ids.add(n.id)

    if text_output_ids:
        for n in nodes:
            for p in n.parents:
                if p in text_output_ids:
                    raise _err(
                        "text_output_used",
                        f"display-only node {p} cannot have children",
                        n.id,
                        source=p,
                    )
            for a in parsed[n.id].args:
                for ptype, idx, raw in _refs(a):
                    if ptype == "output" and f"n{idx}" in text_output_ids:
                        raise _err(
                            "text_output_used",
                            f"display-only output {raw} cannot be used",
                            n.id,
                            arg=raw,
                        )

    for n in nodes:
        if n.type != "tool":
            continue
        pc = parsed[n.id]
        spec = tools.get(pc.tool).spec
        def _math_leaf_kinds(arg: Arg) -> list[tuple[Arg, str]]:
            leaves: list[tuple[Arg, str]] = []
            visited: set[str] = set()

            def _walk(cur: Arg) -> None:
                if cur.kind != "output":
                    leaves.append((cur, kind_of(cur)))
                    return
                src = by_id[f"n{cur.index}"]
                if src.type != "math":
                    leaves.append((cur, kind_of(cur)))
                    return
                if src.id in visited:
                    return
                visited.add(src.id)
                for operand in parsed[src.id].args:
                    _walk(operand)

            _walk(arg)
            return leaves

        for pos, a, aspec in bind_tool_args(spec, pc.args):
            k = kind_of(a)
            if k not in aspec.accepted:
                raise _err(
                    "arg_type",
                    f"{k} not accepted for {pc.tool}.{aspec.name}",
                    n.id,
                    position=pos,
                    arg=a.raw,
                    got=k,
                    accepted=aspec.accepted,
                )
            if k == "output:math":
                leaves = _math_leaf_kinds(a)
                if spec.exec_class == "sign" and aspec.name == "amount" and leaves and all(lk == "literal" for _, lk in leaves):
                    raise _err(
                        "planner_only_amount",
                        f"{pc.tool}.amount is made only of numbers the planner wrote; use the user's amount",
                        n.id,
                        position=pos,
                        arg=a.raw,
                    )
                for leaf_arg, lk in leaves:
                    if (
                        lk.startswith(("output:doc_search:", "output:websearch:"))
                        or lk in ("output:allowance", "output:get_permit2_allowance", "output:get_permit2_expiry_time")
                    ) and lk not in aspec.accepted:
                        raise _err(
                            "arg_type",
                            f"math leaf {lk} not accepted for {pc.tool}.{aspec.name}",
                            n.id,
                            position=pos,
                            arg=a.raw,
                            got=k,
                            leaf=lk,
                            source=f"n{leaf_arg.index}",
                            accepted=aspec.accepted,
                        )
            if k == "string":
                if _INNER_PH.search(a.raw):
                    allowed_pos = (
                        (pc.tool == "websearch" and aspec.name == "source")
                        or (pc.tool == "ask_user" and aspec.name == "question")
                    )
                    if not allowed_pos:
                        raise _err(
                            "string_placeholder",
                            "placeholders inside strings only in websearch source or ask_user question",
                            n.id,
                            arg=a.raw,
                        )
                if (pc.tool in ("doc_search", "websearch") and aspec.name == "description") or (
                    pc.tool == "product_info" and aspec.name == "question"
                ):
                    desc = a.raw.strip()
                    if not desc:
                        raise _err("bad_description", "description must not be empty", n.id)
                    if len(desc) > MAX_DESCRIPTION:
                        raise _err(
                            "description_too_long",
                            f"description length {len(desc)} exceeds {MAX_DESCRIPTION}",
                            n.id,
                            length=len(desc),
                        )
                if pc.tool == "get_permit2_expiry_time" and aspec.name == "display" and a.raw not in ("no", "yes"):
                    raise _err(
                        "bad_display",
                        f"get_permit2_expiry_time display must be 'no' or 'yes', got {a.raw!r}",
                        n.id,
                        arg=a.raw,
                    )
                if pc.tool in SPENDER_STRING_TOOLS and aspec.name == "spender":
                    norm_sp = a.raw.strip().lower()
                    if pc.tool == "allowance" and norm_sp == "me":
                        pass
                    elif not norm_sp or norm_sp not in spenders_lower:
                        raise _err("unknown_spender", f"unknown spender {a.raw!r}", n.id, spender=a.raw)
                if aspec.name in ("owner", "to", "to_address"):
                    if a.raw.strip().lower() != "me":
                        raise _err(
                            "bad_string_argument",
                            f"{pc.tool}.{aspec.name} only accepts 'me' as a string, got {a.raw!r}",
                            n.id,
                            arg=a.raw,
                        )
            # Every address, amount and token may come from a document, a web page or ENS, like a send's
            # recipient: shown as UNTRUSTED on the card, always needing the user's click, and capped.

    if any(n.type in ("math", "cond") for n in nodes):
        math_spec = tools.get("math").spec
        if not math_spec.args:
            raise _err("unknown_tool", "math tool spec is missing expression argument")
        math_accepted = set(math_spec.args[0].accepted)
        for n in nodes:
            if n.type not in ("math", "cond"):
                continue
            pc = parsed[n.id]
            kinds = [kind_of(a) for a in pc.args]
            for pos, (a, k) in enumerate(zip(pc.args, kinds)):
                if k not in math_accepted:
                    raise _err(
                        "arg_type",
                        f"{k} not accepted for {n.type} operand",
                        n.id,
                        position=pos,
                        arg=a.raw,
                        got=k,
                        accepted=math_spec.args[0].accepted,
                    )
            if pc.op is None or pc.op in MATH_OPS or pc.op in (">", ">=", "<", "<="):
                for pos, (a, k) in enumerate(zip(pc.args, kinds)):
                    if _is_yn_output(k) or _is_yn_literal(a):
                        raise _err(
                            "arg_type",
                            f"yes/no value {a.raw!r} not allowed with operator {pc.op or 'identity'!r}",
                            n.id,
                            position=pos,
                            arg=a.raw,
                            got=k,
                        )
            elif pc.op in ("==", "!="):
                a0, a1 = pc.args[0], pc.args[1]
                k0, k1 = kinds[0], kinds[1]
                yn0 = _is_yn_output(k0) or _is_yn_literal(a0)
                yn1 = _is_yn_output(k1) or _is_yn_literal(a1)
                if not yn0 and not yn1:
                    continue
                if (_is_yn_output(k0) and _is_yn_literal(a1)) or (_is_yn_output(k1) and _is_yn_literal(a0)):
                    continue
                raise _err(
                    "arg_type",
                    f"incompatible operands {k0} and {k1} for {pc.op!r}",
                    n.id,
                    op=pc.op,
                    left=k0,
                    right=k1,
                )

    # 5. cond pairing
    conds = [n for n in nodes if n.type == "cond"]

    def operands(pc: ParsedCall) -> list[str]:
        return [a.raw for a in pc.args]

    def is_complement(a: Node, b: Node) -> bool:
        pa, pb = parsed[a.id], parsed[b.id]
        if sorted(a.parents) != sorted(b.parents):
            return False
        oa, ob = operands(pa), operands(pb)
        if len(oa) != 2 or len(ob) != 2:
            return False
        if COMPLEMENT.get(pa.op) == pb.op and oa == ob:
            return True
        # yes/no: == 'yes' pairs with == 'no'
        if (
            pa.op == pb.op == "=="
            and oa[0] == ob[0]
            and {oa[1], ob[1]} == {"yes", "no"}
            and pa.args[1].kind == pb.args[1].kind == "literal"
        ):
            return True
        return False

    pairs: list[tuple[str, str]] = []
    for c in conds:
        partners = [o for o in conds if o.id != c.id and is_complement(c, o)]
        if len(partners) != 1:
            raise _err(
                "cond_pairing",
                f"cond node has {len(partners)} complementary partners, need 1",
                c.id,
                partners=[p.id for p in partners],
            )
        if node_num(c.id) < node_num(partners[0].id):
            pairs.append((c.id, partners[0].id))

    # 6. merge check
    anc = _ancestors(nodes)
    for n in nodes:
        for a, b in pairs:
            if a in anc[n.id] and b in anc[n.id]:
                raise _err("branch_merge", f"node descends from both {a} and {b}", n.id, pair=[a, b])

    # 7. no path wallet-read -> websearch, query/description output isolation, and parentless doc_search
    for n in nodes:
        if n.type != "tool":
            continue
        pc = parsed[n.id]
        if pc.tool == "websearch":
            for a in anc[n.id]:
                if by_id[a].type == "tool" and parsed[a].tool in WALLET_READ_TOOLS:
                    raise _err(
                        "wallet_to_web",
                        f"websearch downstream of {parsed[a].tool}",
                        n.id,
                        source=a,
                        source_tool=parsed[a].tool,
                    )
            src_arg = pc.args[0]
            if src_arg.kind == "string":
                if _ADDR_RE.search(src_arg.raw):
                    raise _err(
                        "wallet_data_in_query",
                        "literal address not allowed in websearch source",
                        n.id,
                        arg=src_arg.raw,
                    )
                for m in _INNER_PH.finditer(src_arg.raw):
                    ptype, ph_raw = m.group(1), m.group(0)
                    if ptype == "name":
                        if not allow_search_name and n.id not in consent_ids:
                            raise _err(
                                "name_in_search_query",
                                _NAME_IN_SEARCH_MSG,
                                n.id,
                                arg=ph_raw,
                                ptype=ptype,
                            )
                    elif ptype not in WEBSEARCH_SOURCE_PLACEHOLDERS:
                        raise _err(
                            "wallet_data_in_query",
                            f"placeholder {ph_raw} not allowed in websearch source",
                            n.id,
                            arg=ph_raw,
                            ptype=ptype,
                        )
                    entry = d.get(ph_raw)
                    if entry is None or not (entry.origins & {"user", "paste"}):
                        raise _err(
                            "untrusted_in_query",
                            f"placeholder {ph_raw} in websearch source must originate from user or paste",
                            n.id,
                            arg=ph_raw,
                            ptype=ptype,
                        )
            elif src_arg.kind == "placeholder":
                if src_arg.ptype not in WEBSEARCH_SOURCE_PLACEHOLDERS:
                    raise _err(
                        "wallet_data_in_query",
                        f"placeholder {src_arg.raw} not allowed in websearch source",
                        n.id,
                        arg=src_arg.raw,
                        ptype=src_arg.ptype,
                    )
                entry = d.get(src_arg.raw)
                if entry is None or not (entry.origins & {"user", "paste"}):
                    raise _err(
                        "untrusted_in_query",
                        f"placeholder {src_arg.raw} in websearch source must originate from user or paste",
                        n.id,
                        arg=src_arg.raw,
                        ptype=src_arg.ptype,
                    )
            if len(pc.args) >= 3 and pc.args[2].kind == "string":
                if _ADDR_RE.search(pc.args[2].raw):
                    raise _err(
                        "wallet_data_in_query",
                        "literal address not allowed in websearch description",
                        n.id,
                        arg=pc.args[2].raw,
                    )
        elif pc.tool in ("doc_search", "product_info"):
            field_label = "question" if pc.tool == "product_info" else "description"
            for a in pc.args:
                if a.kind == "string" and _ADDR_RE.search(a.raw):
                    raise _err(
                        "wallet_data_in_query",
                        f"literal address not allowed in {pc.tool} {field_label}",
                        n.id,
                        arg=a.raw,
                    )
            if n.parents:
                raise _err(
                    "doc_search_has_parents",
                    f"{pc.tool} node {n.id} must have no parents",
                    n.id,
                    parents=list(n.parents),
                )
