"""Pre-flight DAG contact resolution before node execution.

Purpose:
    Resolve every check_registry node up front before any DAG node runs, prompting via
    choose(name, candidates) when a name has zero or multiple prefix matches.

Inputs / Outputs:
    - preflight(nodes, dict_entries, ctx, tools=None, choose=None) -> dict[str, Value]

Failure codes:
    - ModuleError("dag.preflight", "registry_has_parents", ...): check_registry node has parents.
    - ModuleError("dag.preflight", "tool_disabled", ...): check_registry is disabled by policy.enabled_tools.
    - ModuleError("dag.preflight", "unresolved_contact", ...): no unique match and choose is missing/None/invalid.
    - ModuleError("dag.preflight", "duplicate_contact", ...): case-colliding keys in address_book.
    - ModuleError("dag.preflight", "unknown_placeholder" | "bad_arg" | "bad_name", ...): malformed node input.
"""
from __future__ import annotations

from typing import Any, Callable, Iterable, Optional

from ..core import ModuleError, ToolContext
from ..policy import Value, from_dict_entry, from_tool_result
from .models import Node
from .parser import parse_call
from .static_checks import default_tools, dict_map

MOD = "dag.preflight"


def _normalized_book(address_book: dict[str, str]) -> list[tuple[str, str, str]]:
    seen: dict[str, str] = {}
    entries: list[tuple[str, str, str]] = []
    for raw_k, addr in address_book.items():
        if not isinstance(raw_k, str) or not raw_k.strip():
            raise ModuleError(MOD, "bad_name", f"address_book key must be a non-empty string, got {raw_k!r}")
        label = raw_k.strip()
        low = label.lower()
        if low in seen:
            raise ModuleError(
                MOD,
                "duplicate_contact",
                f"duplicate case-insensitive address_book entry {label!r}",
                {"name": label},
            )
        seen[low] = label
        entries.append((low, label, addr))
    return entries


def match_contact_prefix(
    query_name: str,
    book_entries: Iterable[tuple[str, str, str]],
) -> list[tuple[str, str]]:
    """Return all `(label, address)` entries whose normalized label starts with `query_name`."""
    q = query_name.strip().lower()
    if not q:
        return []
    return [(label, addr) for low, label, addr in book_entries if low.startswith(q)]


def _pick_contact(
    query_name: str,
    book_entries: list[tuple[str, str, str]],
    choose: Optional[Callable[[str, list[tuple[str, str]]], Optional[str]]],
    node_id: str,
) -> str:
    candidates = match_contact_prefix(query_name, book_entries)
    if len(candidates) == 1:
        return candidates[0][0]
    if choose is None:
        raise ModuleError(
            MOD,
            "unresolved_contact",
            f"contact {query_name!r} has {len(candidates)} matches and no choose callback",
            {"node_id": node_id, "name": query_name, "candidate_count": len(candidates)},
        )
    try:
        picked = choose(query_name, candidates)
    except ModuleError:
        raise
    except Exception as exc:
        raise ModuleError(
            MOD,
            "unresolved_contact",
            f"choose callback failed for {query_name!r}: {exc}",
            {"node_id": node_id, "name": query_name},
        ) from exc
    if not isinstance(picked, str) or not picked.strip():
        raise ModuleError(
            MOD,
            "unresolved_contact",
            f"contact {query_name!r} was not resolved",
            {"node_id": node_id, "name": query_name},
        )
    picked_norm = picked.strip().lower()
    pool = candidates if candidates else [(label, addr) for _, label, addr in book_entries]
    for label, addr in pool:
        if picked_norm == label.strip().lower() or (
            isinstance(addr, str) and picked_norm == addr.strip().lower()
        ):
            return label
    raise ModuleError(
        MOD,
        "unresolved_contact",
        f"selected contact {picked!r} is not a valid candidate for {query_name!r}",
        {"node_id": node_id, "name": query_name, "picked": picked},
    )


def preflight(
    nodes: list[Node],
    dict_entries: Any,
    ctx: ToolContext,
    tools: Any = None,
    choose: Optional[Callable[[str, list[tuple[str, str]]], Optional[str]]] = None,
) -> dict[str, Value]:
    """Resolve every check_registry node before execution and return node_id -> Value."""
    tools = tools if tools is not None else default_tools()
    d = dict_map(dict_entries, default_origins={"doc"})
    outputs: dict[str, Value] = {}
    book_entries: Optional[list[tuple[str, str, str]]] = None

    for n in nodes:
        pc = parse_call(n.call)
        if n.type != "tool" or pc.tool != "check_registry":
            continue
        if ctx.policy.enabled_tools is not None and "check_registry" not in ctx.policy.enabled_tools:
            raise ModuleError(
                MOD,
                "tool_disabled",
                "tool 'check_registry' is disabled by policy.enabled_tools",
                {"node_id": n.id, "tool": "check_registry"},
            )
        if n.parents:
            raise ModuleError(
                MOD,
                "registry_has_parents",
                f"check_registry node {n.id} must have no parents",
                {"node_id": n.id, "parents": list(n.parents)},
            )
        if len(pc.args) != 1 or pc.args[0].kind != "placeholder":
            raise ModuleError(
                MOD,
                "bad_arg",
                f"check_registry expects one placeholder argument, got {n.call!r}",
                {"node_id": n.id},
            )
        ph = pc.args[0].raw
        if ph not in d:
            raise ModuleError(MOD, "unknown_placeholder", f"{ph} not in Dict", {"node_id": n.id, "arg": ph})
        input_val = from_dict_entry(d[ph])
        raw_name = input_val.value
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise ModuleError(
                MOD,
                "bad_name",
                f"name must be a non-empty string, got {raw_name!r}",
                {"node_id": n.id},
            )
        if book_entries is None:
            book_entries = _normalized_book(ctx.address_book)
        matched_label = _pick_contact(raw_name, book_entries, choose, n.id)
        check_tool = tools.get("check_registry")
        res = check_tool.run({"name": matched_label}, ctx)
        outputs[n.id] = from_tool_result(res, check_tool.spec, [input_val])

    return outputs
