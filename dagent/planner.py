"""The Planner — turns a query into a graph, and a Critic failure into a fix.

This module is thin on purpose: the *shape* of the plan is the model's job (the
Gateway), the Planner just enforces the architectural invariants every emitted
graph must hold before the Executor will touch it:

  * every skill named is in the catalogue and is not the Planner itself;
  * the graph is a DAG (Graph's own validators reject self/unknown deps; a cycle
    check is done here);
  * the graph fits the node budget.
"""
from __future__ import annotations

from .gateway import Gateway
from .schemas import CriticVerdict, Graph, NodeResult
from .skills import Catalogue


class PlanError(ValueError):
    pass


def _check(graph: Graph, catalogue: Catalogue, *, max_nodes: int) -> Graph:
    if len(graph.nodes) > max_nodes:
        raise PlanError(
            f"graph has {len(graph.nodes)} nodes, exceeds max_nodes={max_nodes}"
        )
    for n in graph.nodes:
        spec = catalogue.get(n.skill)  # KeyError -> caught by caller as PlanError
        if spec.kind == "meta":
            raise PlanError(f"node {n.id!r} schedules a meta skill {n.skill!r}")
    _assert_acyclic(graph)
    return graph


def _assert_acyclic(graph: Graph) -> None:
    """Kahn's algorithm — if any node remains, there is a cycle."""
    indeg = {n.id: len(n.depends_on) for n in graph.nodes}
    adj: dict[str, list[str]] = {n.id: [] for n in graph.nodes}
    for n in graph.nodes:
        for d in n.depends_on:
            adj[d].append(n.id)
    queue = [nid for nid, d in indeg.items() if d == 0]
    seen = 0
    while queue:
        cur = queue.pop()
        seen += 1
        for nxt in adj[cur]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                queue.append(nxt)
    if seen != len(graph.nodes):
        raise PlanError("graph contains a cycle")


def plan(query: str, gateway: Gateway, catalogue: Catalogue) -> Graph:
    try:
        graph = gateway.plan(query, catalogue)
    except KeyError as exc:
        raise PlanError(f"planner named an unknown skill: {exc}") from exc
    return _check(graph, catalogue, max_nodes=catalogue.limits.max_nodes)


def recover(
    query: str,
    gateway: Gateway,
    catalogue: Catalogue,
    failed: NodeResult,
    verdict: CriticVerdict,
    *,
    existing_ids: set[str],
) -> Graph:
    """Produce a corrective subgraph. Node ids must be fresh (no collision with
    the running graph), and the subgraph must itself be a valid DAG."""
    subgraph = gateway.recover(query, catalogue, failed, verdict)
    clash = {n.id for n in subgraph.nodes} & existing_ids
    if clash:
        raise PlanError(f"recovery subgraph reuses existing node ids: {clash}")
    return _check(subgraph, catalogue, max_nodes=catalogue.limits.max_nodes)
