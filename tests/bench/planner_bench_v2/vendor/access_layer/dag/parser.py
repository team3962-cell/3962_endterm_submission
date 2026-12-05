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
MATH_OPS = {"+", "-", "*", "/"}
COND_OPS = {">", ">=", "<", "<=", "==", "!="}

_CALL = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\((.*)\)\s*$", re.DOTALL)
_TOKEN = re.compile(
    r"(?P<ws>\s+)"
    r"|(?P<ph><(?P<pt>[a-z][a-z_]*)_(?P<pi>\d+)>)"
    r"|(?P<str>'(?P<s1>[^'\\]*)'|\"(?P<s2>[^\"\\]*)\")"
    r"|(?P<num>\d+(?:\.\d+)?)"
    r"|(?P<op>>=|<=|==|!=|[+\-*/<>])"
    r"|(?P<comma>,)"
)


def _err(code: str, msg: str, **details: Any) -> ModuleError:
    return ModuleError(MOD, code, msg, details)


def _tokenize(text: str, call: str) -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    pos = 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m:
            raise _err("bad_token", f"unexpected text at {text[pos:pos + 10]!r}", call=call, position=pos)
        pos = m.end()
        if m.group("ws"):
            continue
        if m.group("ph"):
            ptype, idx = m.group("pt"), int(m.group("pi"))
            kind = "output" if ptype == "output" else "placeholder"
            out.append(("arg", Arg(kind=kind, raw=m.group("ph"), ptype=ptype, index=idx)))
        elif m.group("str") is not None:
            s = m.group("s1") if m.group("s1") is not None else m.group("s2")
            out.append(("arg", Arg(kind="string", raw=s)))
        elif m.group("num"):
            out.append(("arg", Arg(kind="literal", raw=m.group("num"))))
        elif m.group("op"):
            out.append(("op", m.group("op")))
        else:
            out.append(("comma", ","))
    return out


def parse_call(call: str) -> ParsedCall:
    if not isinstance(call, str):
        raise _err("bad_call", "call must be a string", call=repr(call))
    m = _CALL.match(call)
    if not m:
        raise _err("bad_call", "call is not of the form name(args)", call=call)
    name, inside = m.group(1), m.group(2)
    toks = _tokenize(inside, call)
    if name == "math":
        if any(t[0] == "comma" for t in toks):
            raise _err("bad_math", "math takes one expression, not a list", call=call)
        kinds = [t[0] for t in toks]
        if kinds == ["arg"]:
            left = toks[0][1]
            if left.kind == "string":
                left = Arg(kind="literal", raw=left.raw)
            return ParsedCall(tool="math", args=[left], op=None)
        if kinds == ["arg", "op", "arg"]:
            args = []
            for a in (toks[0][1], toks[2][1]):
                # quoted operand in math is a literal ('yes' / 'no'), checked by static check 8
                args.append(Arg(kind="literal", raw=a.raw) if a.kind == "string" else a)
            return ParsedCall(tool="math", args=args, op=toks[1][1])
        raise _err("bad_math", "math expression must be `operand [op operand]`", call=call)
    # ordinary tool: arg (, arg)* or empty
    if not toks:
        return ParsedCall(tool=name, args=[])
    args: list[Arg] = []
    expect_arg = True
    for kind, val in toks:
        if expect_arg:
            if kind != "arg":
                raise _err("bad_args", "expected an argument", call=call)
            args.append(val)
        elif kind != "comma":
            raise _err("bad_args", "expected a comma between arguments", call=call)
        expect_arg = not expect_arg
    if expect_arg:
        raise _err("bad_args", "trailing comma", call=call)
    return ParsedCall(tool=name, args=args)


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
            nodes.append(Node(**raw))
        except (ValidationError, TypeError) as e:
            raise _err("bad_node", str(e), index=i, node_id=raw.get("id"))
    return nodes
