"""Strict DAG / call parser (addendum 6.1, 6.4). No eval, no string replace.

Purpose:
    Parse YAML DAG definitions into Node objects and parse tool/math call strings
    into ParsedCall structures with typed Arg tokens.

Inputs / Outputs:
    - parse_call(call: str) -> ParsedCall
    - parse_dag(yaml_text: str) -> list[Node]

Failure codes:
    - ModuleError("dag.parser", "bad_call" | "bad_token" | "bad_math" | "bad_args", ...): invalid call syntax.
    - ModuleError("dag.parser", "bad_yaml" | "no_nodes" | "bad_node", ...): invalid YAML DAG document.
"""
from __future__ import annotations
import re
from typing import Any

import yaml
from pydantic import ValidationError

from ..core import ModuleError
from .models import Arg, Node, ParsedCall

MOD = "dag.parser"
MATH_OPS = {"+", "-", "*", "/", "^"}  # ^ is power; "**" is read as ^
COND_OPS = {">", ">=", "<", "<=", "==", "!="}

_CALL = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\((.*)\)\s*$", re.DOTALL)
_TOKEN = re.compile(
    r"(?P<ws>\s+)"
    r"|(?P<ph><(?P<pt>[a-z][a-z_]*)_(?P<pi>\d+)>)"
    r"|(?P<str>'(?P<s1>[^'\\]*)'|\"(?P<s2>[^\"\\]*)\")"
    r"|(?P<num>\d+(?:\.\d+)?)"
    r"|(?P<null>[Nn][Uu][Ll][Ll](?![A-Za-z0-9_]))"
    r"|(?P<op>>=|<=|==|!=|\*\*|[+\-*/<>^])"
    r"|(?P<comma>,)"
)


def _err(code: str, msg: str, **details: Any) -> ModuleError:
    return ModuleError(MOD, code, msg, details)


def _tokenize(text: str, call: str) -> list[tuple[str, Any, int, int]]:
    out: list[tuple[str, Any, int, int]] = []
    pos = 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m:
            raise _err("bad_token", f"unexpected text at {text[pos:pos + 10]!r}", call=call, position=pos)
        start, end = m.start(), m.end()
        pos = end
        if m.group("ws"):
            continue
        if m.group("ph"):
            ptype, idx = m.group("pt"), int(m.group("pi"))
            kind = "output" if ptype == "output" else "placeholder"
            out.append(("arg", Arg(kind=kind, raw=m.group("ph"), ptype=ptype, index=idx), start, end))
        elif m.group("str") is not None:
            s = m.group("s1") if m.group("s1") is not None else m.group("s2")
            out.append(("arg", Arg(kind="string", raw=s), start, end))
        elif m.group("num"):
            out.append(("arg", Arg(kind="literal", raw=m.group("num")), start, end))
        elif m.group("null"):
            out.append(("null", m.group("null"), start, end))
        elif m.group("op"):
            op = "^" if m.group("op") == "**" else m.group("op")
            out.append(("op", op, start, end))
        else:
            out.append(("comma", ",", start, end))
    return out


def _canonical_tool_name(name: str) -> str:
    """4 Dec: tool names match in any case (get_exchange_rate -> get_exchange_Rate)."""
    from ..tools import TOOLS  # lazy: tools import the dag models

    if name in TOOLS.names():
        return name
    by_lower = {t.lower(): t for t in TOOLS.names()}
    return by_lower.get(name.lower(), name)


def _parse_call_with_drop(call: str) -> tuple[ParsedCall, str]:
    if not isinstance(call, str):
        raise _err("bad_call", "call must be a string", call=repr(call))
    m = _CALL.match(call)
    if not m:
        raise _err("bad_call", "call is not of the form name(args)", call=call)
    name, inside = m.group(1), m.group(2)
    name = _canonical_tool_name(name)
    toks = _tokenize(inside, call)
    if name == "math":
        for kind, _val, start, _end in toks:
            if kind == "null":
                raise _err("bad_token", "unexpected null in math", call=call, position=start)
        if any(t[0] == "comma" for t in toks):
            raise _err("bad_math", "math takes one expression, not a list", call=call)
        kinds = [t[0] for t in toks]
        if kinds == ["arg"]:
            left = toks[0][1]
            if left.kind == "string":
                left = Arg(kind="literal", raw=left.raw)
            return ParsedCall(tool="math", args=[left], op=None), call
        if kinds == ["arg", "op", "arg"]:
            args = []
            for a in (toks[0][1], toks[2][1]):
                # quoted operand in math is a literal ('yes' / 'no'), checked by static check 8
                args.append(Arg(kind="literal", raw=a.raw) if a.kind == "string" else a)
            return ParsedCall(tool="math", args=args, op=toks[1][1]), call
        raise _err("bad_math", "math expression must be `operand [op operand]`", call=call)
    # ordinary tool: arg (, arg)* or empty
    if not toks:
        return ParsedCall(tool=name, args=[]), call
    raw_items: list[tuple[str, Any, int, int]] = []
    expect_arg = True
    for kind, val, start, end in toks:
        if expect_arg:
            if kind not in ("arg", "null"):
                raise _err("bad_args", "expected an argument", call=call)
            raw_items.append((kind, val, start, end))
        elif kind != "comma":
            raise _err("bad_args", "expected a comma between arguments", call=call)
        expect_arg = not expect_arg
    if expect_arg:
        raise _err("bad_args", "trailing comma", call=call)

    if not any(kind == "null" for kind, _, _, _ in raw_items):
        return ParsedCall(tool=name, args=[val for _, val, _, _ in raw_items]), call

    keep = len(raw_items)
    while keep > 0 and raw_items[keep - 1][0] == "null":
        keep -= 1

    for idx in range(keep):
        if raw_items[idx][0] == "null":
            raise _err(
                "bad_token",
                f"unexpected null at position {idx}",
                call=call,
                position=raw_items[idx][2],
            )

    from ..tools import TOOLS

    try:
        spec = TOOLS.get(name).spec
    except ModuleError:
        spec = None
    if spec is None:
        raise _err(
            "bad_token",
            f"unexpected null in call to {name!r}",
            call=call,
            position=raw_items[keep][2],
        )
    for idx in range(keep, len(raw_items)):
        if idx >= len(spec.args) or not spec.args[idx].optional:
            raise _err(
                "bad_token",
                f"unexpected null for required or extra argument at position {idx}",
                call=call,
                position=raw_items[idx][2],
            )

    kept_items = raw_items[:keep]
    args = [val for _, val, _, _ in kept_items]
    norm_inside = inside[kept_items[0][2]:kept_items[-1][3]] if kept_items else ""
    return ParsedCall(tool=name, args=args), f"{name}({norm_inside})"


def parse_call(call: str) -> ParsedCall:
    return _parse_call_with_drop(call)[0]


def parse_dag(yaml_text: str) -> list[Node]:
    if not isinstance(yaml_text, str):
        raise _err("bad_yaml", f"yaml_text must be a string, got {type(yaml_text).__name__}")
    try:
        data = yaml.safe_load(yaml_text)
    except yaml.YAMLError as e:
        raise _err("bad_yaml", str(e))
    if isinstance(data, dict):
        data = data.get("nodes")
    if not isinstance(data, list) or not data:
        raise _err("no_nodes", "document has no non-empty `nodes` list")
    nodes: list[Node] = []
    for i, raw in enumerate(data):
        if not isinstance(raw, dict):
            raise _err("bad_node", "node is not a mapping", index=i)
        try:
            raw = dict(raw)
            raw["parents"] = raw.get("parents") or []
            if raw.get("type") == "tool" and isinstance(raw.get("call"), str):
                try:
                    _, raw["call"] = _parse_call_with_drop(raw["call"])
                except ModuleError:
                    pass
            nodes.append(Node(**raw))
        except (ValidationError, TypeError) as e:
            raise _err("bad_node", str(e), index=i, node_id=raw.get("id"))
    return nodes
