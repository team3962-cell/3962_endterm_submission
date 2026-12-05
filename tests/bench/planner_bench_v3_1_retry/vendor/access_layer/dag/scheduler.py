"""Modified Kahn's algorithm (addendum 7.1), pure and step-driven.

Purpose:
    Track DAG node readiness across branching conditions and run cancellation.

Inputs / Outputs:
    - Scheduler(nodes): ready(), finish(node_id, outcome), done(), strays().

Failure codes:
    - ModuleError("dag.scheduler", "unknown_parent", ...): node references an unknown parent id.
    - ModuleError("dag.scheduler", "bad_outcome", ...): outcome not in OUTCOMES.
    - ModuleError("dag.scheduler", "not_ready", ...): node cannot finish (not ready, already finished, or cancelled).
"""
from __future__ import annotations

from ..core import ModuleError
from .models import Node, node_num

MOD = "dag.scheduler"
OUTCOMES = {"ok", "true", "false", "failed", "cancel"}


class Scheduler:
    """Step-driven DAG scheduler supporting branch gating and whole-run cancellation."""

    def __init__(self, nodes: list[Node]) -> None:
        self.ids = [n.id for n in nodes]
        self.indegree = {n.id: len(n.parents) for n in nodes}
        self.children: dict[str, list[str]] = {n.id: [] for n in nodes}
        for n in nodes:
            for p in n.parents:
                if p not in self.children:
                    raise ModuleError(MOD, "unknown_parent", f"{p} not in graph", {"node_id": n.id})
                self.children[p].append(n.id)
        self.finished: dict[str, str] = {}
        self.cancelled: bool = False

    def ready(self) -> list[str]:
        if self.cancelled:
            return []
        return sorted((i for i in self.ids if self.indegree[i] == 0 and i not in self.finished), key=node_num)

    def finish(self, node_id: str, outcome: str) -> None:
        if outcome not in OUTCOMES:
            raise ModuleError(MOD, "bad_outcome", f"unknown outcome {outcome!r}", {"node_id": node_id})
        if self.cancelled or node_id not in self.indegree or self.indegree[node_id] != 0 or node_id in self.finished:
            raise ModuleError(MOD, "not_ready", f"{node_id} is not ready", {"node_id": node_id})
        self.finished[node_id] = outcome
        if outcome == "cancel":
            self.cancelled = True
        elif outcome in ("ok", "true"):
            for c in self.children[node_id]:
                self.indegree[c] -= 1

    def done(self) -> bool:
        return not self.ready()

    def strays(self) -> list[str]:
        return [i for i in self.ids if i not in self.finished]
