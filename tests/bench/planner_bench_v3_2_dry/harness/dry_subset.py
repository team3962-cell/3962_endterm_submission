"""Case selection for the DRY experiment.

focus = (a) cases where the model's saved first attempt (first_attempts/raw/<model>/<variant>/) hit the
token limit on any rep: the runaway lists DRY is meant to stop; plus (b) cases whose expected plan or
required lookups use the same tool twice: honest repetition, where DRY can push the model to a wrong token.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

_TOOL = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*\(")


def repeats_a_tool(case: dict[str, Any]) -> bool:
    calls = [n.get("call", "") for n in (case.get("expected") or {}).get("nodes", []) or []]
    calls += list((case.get("lookup") or {}).get("required_lookups", []) or [])
    names = [m.group(1) for c in calls if isinstance(c, str) and (m := _TOOL.match(c))]
    return any(v >= 2 for v in Counter(names).values())


def hit_token_cap(root: Path, model: str, variants: list[str], case_id: str, max_tokens: int) -> bool:
    for v in variants:
        for f in (root.parent / "planner_bench_v3_1_retry" / "first_attempts" / "raw" / model / v).glob(f"{case_id}__rep*.json"):
            d = json.loads(f.read_text(encoding="utf-8"))
            if any((t.get("completion_tokens") or 0) >= max_tokens for t in d.get("turns", [])):
                return True
    return False


def focus_case_ids(root: Path, model: str, variants: list[str], cases: list[dict[str, Any]],
                   max_tokens: int) -> set[str]:
    return {c["id"] for c in cases
            if repeats_a_tool(c) or hit_token_cap(root, model, variants, c["id"], max_tokens)}
