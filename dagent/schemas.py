"""Typed contracts for every cross-layer boundary.

These Pydantic v2 models are the *only* shapes that move between the Planner,
the Executor, the skills, the Critic and the recovery classifier. If a payload
does not validate against one of these, it never reaches the next layer.

The central object is :class:`Graph` — the DAG the Planner emits and the
Executor runs. A node names a *skill* (resolved from the YAML catalogue), lists
the node ids it ``depends_on``, and supplies ``inputs``. An input value of the
form ``"${node_id}"`` or ``"${node_id.field}"`` is a reference the Executor
resolves from an upstream node's output before the node runs.
"""
from __future__ import annotations

from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field, field_validator


class NodeStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    OK = "ok"
    FAILED = "failed"
    SKIPPED = "skipped"


class GraphNode(BaseModel):
    """One vertex of the DAG: a single skill invocation."""

    id: str = Field(..., description="Unique node id within the graph.")
    skill: str = Field(..., description="Name of a skill in the catalogue.")
    depends_on: list[str] = Field(
        default_factory=list,
        description="Node ids whose outputs must exist before this node runs.",
    )
    inputs: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Static inputs for the skill. A string value '${id}' or "
            "'${id.field}' is resolved from an upstream node's output."
        ),
    )
    # If set, the Executor splices a Critic between this node and its
    # successors. The string names the *property* the Critic must verify.
    critic: Optional[str] = Field(
        default=None,
        description="Property to verify on this node's output, or None.",
    )

    @field_validator("id", "skill")
    @classmethod
    def _non_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("must be a non-empty string")
        return v


class Graph(BaseModel):
    """The DAG emitted by the Planner."""

    query: str
    nodes: list[GraphNode]

    @field_validator("nodes")
    @classmethod
    def _unique_ids_and_valid_deps(cls, nodes: list[GraphNode]) -> list[GraphNode]:
        ids = [n.id for n in nodes]
        if len(ids) != len(set(ids)):
            raise ValueError(f"duplicate node ids in graph: {ids}")
        idset = set(ids)
        for n in nodes:
            for dep in n.depends_on:
                if dep not in idset:
                    raise ValueError(
                        f"node {n.id!r} depends on unknown node {dep!r}"
                    )
                if dep == n.id:
                    raise ValueError(f"node {n.id!r} depends on itself")
        return nodes

    def by_id(self, node_id: str) -> GraphNode:
        for n in self.nodes:
            if n.id == node_id:
                return n
        raise KeyError(node_id)

    def terminal_ids(self) -> list[str]:
        """Nodes that nothing depends on (graph outputs)."""
        depended = {d for n in self.nodes for d in n.depends_on}
        return [n.id for n in self.nodes if n.id not in depended]


class NodeResult(BaseModel):
    """What the Executor records for every node it runs."""

    node_id: str
    skill: str
    status: NodeStatus
    output: Any = None
    layer: int = -1
    started_ms: float = 0.0
    ended_ms: float = 0.0
    error: Optional[str] = None
    # Free-form evidence for the audit log (e.g. a coder node's emitted source
    # and the sandbox stdout). Never consumed by another layer.
    aux: dict[str, Any] = Field(default_factory=dict)

    @property
    def wall_ms(self) -> float:
        return round(self.ended_ms - self.started_ms, 2)


class CriticVerdict(BaseModel):
    """The Critic's structured judgement on a producer's output."""

    passed: bool
    property: str = Field(..., description="Which property was checked.")
    # A short machine token used by the recovery classifier (e.g.
    # 'budget_exceeded'); 'ok' when passed.
    kind: str = "ok"
    detail: str = ""
    # Evidence the Critic computed itself (e.g. the recomputed sum).
    evidence: dict[str, Any] = Field(default_factory=dict)


class RecoveryAction(str, Enum):
    """What to do when a Critic fails — produced by the recovery classifier."""

    REPLAN = "replan"   # ask the Planner for a corrective subgraph
    RETRY = "retry"     # re-run the failed producer unchanged
    ABORT = "abort"     # give up; surface the failure
    ACCEPT = "accept"   # tolerate the failure and continue (soft property)


class RecoveryDecision(BaseModel):
    action: RecoveryAction
    reason: str
