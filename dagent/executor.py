"""The Executor — runs the graph the Planner emits.

Contract with the rest of the system, and the invariants that make this engine
*generic* (so a new skill never needs to touch it):

  * It schedules by **dependencies only**. Each wave is the set of not-yet-run
    nodes whose dependencies are all satisfied; a wave runs **concurrently** in a
    thread pool, so a layer's wall-clock is the MAX of its branches, not the sum.
  * It dispatches a node by its skill's **kind**, never by skill name. The four
    kinds map to the four generic mechanisms below (`_MECHANISMS`). Adding a
    skill of an existing kind requires zero changes here.
  * The **Critic** is spliced by the engine: when a flagged producer finishes,
    the engine verifies it *before* any successor may consume it. That is the one
    generic "verification + recovery" mechanism the Executor is allowed to own.
  * On a Critic failure it consults the recovery classifier and, for REPLAN,
    asks the Planner for a corrective subgraph, splices it in, rewires the failed
    producer's consumers onto the new producer, and continues — bounded by
    `max_recoveries`.

Touching this file to support a *specific new skill* would be a bug. Touching it
to add a genuinely new *mechanism* (a new kind) is the only legitimate reason.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Optional

from pydantic import BaseModel, Field

from . import critic as critic_mod
from . import planner as planner_mod
from . import recovery as recovery_mod
from .gateway import Gateway
from .sandbox import SandboxExecutor
from .schemas import (
    CriticVerdict,
    Graph,
    GraphNode,
    NodeResult,
    NodeStatus,
    RecoveryAction,
)
from .skills import Catalogue


# ── reports ──────────────────────────────────────────────────────────────────
class WaveRecord(BaseModel):
    index: int
    node_ids: list[str]
    wall_ms: float
    node_walls: dict[str, float]

    @property
    def parallel(self) -> bool:
        return len(self.node_ids) > 1

    @property
    def max_node_ms(self) -> float:
        return round(max(self.node_walls.values()), 2) if self.node_walls else 0.0

    @property
    def sum_node_ms(self) -> float:
        return round(sum(self.node_walls.values()), 2)


class CriticRecord(BaseModel):
    producer_id: str
    verdict: CriticVerdict


class RecoveryRecord(BaseModel):
    failed_producer: str
    verdict_kind: str
    action: str
    reason: str
    new_nodes: list[str] = Field(default_factory=list)
    new_producer: Optional[str] = None


class ExecutionReport(BaseModel):
    query: str
    status: str
    final_answer: Optional[str] = None
    iterations: int = 0
    total_ms: float = 0.0
    source: str = "mock"
    node_results: list[NodeResult] = Field(default_factory=list)
    waves: list[WaveRecord] = Field(default_factory=list)
    critics: list[CriticRecord] = Field(default_factory=list)
    recoveries: list[RecoveryRecord] = Field(default_factory=list)


# ── reference resolution ───────────────────────────────────────────────────
def _as_ref(s: str) -> Optional[tuple[str, list[str]]]:
    if not (isinstance(s, str) and s.startswith("${") and s.endswith("}")):
        return None
    if s.count("${") != 1:
        return None
    parts = s[2:-1].split(".")
    return parts[0], parts[1:]


def _resolve(value: Any, results: dict[str, NodeResult]) -> Any:
    ref = _as_ref(value) if isinstance(value, str) else None
    if ref is not None:
        nid, path = ref
        out = results[nid].output
        for key in path:
            out = out[key]
        return out
    if isinstance(value, list):
        return [_resolve(v, results) for v in value]
    if isinstance(value, dict):
        return {k: _resolve(v, results) for k, v in value.items()}
    return value


def _rewrite_refs(value: Any, old_id: str, new_id: str) -> Any:
    ref = _as_ref(value) if isinstance(value, str) else None
    if ref is not None and ref[0] == old_id:
        tail = ("." + ".".join(ref[1])) if ref[1] else ""
        return "${" + new_id + tail + "}"
    if isinstance(value, list):
        return [_rewrite_refs(v, old_id, new_id) for v in value]
    if isinstance(value, dict):
        return {k: _rewrite_refs(v, old_id, new_id) for k, v in value.items()}
    return value


class Executor:
    def __init__(
        self,
        graph: Graph,
        catalogue: Catalogue,
        gateway: Gateway,
        sandbox: SandboxExecutor | None = None,
    ):
        self.query = graph.query
        self.catalogue = catalogue
        self.gateway = gateway
        self.sandbox = sandbox or SandboxExecutor()
        self.nodes: dict[str, GraphNode] = {n.id: n for n in graph.nodes}

        self.results: dict[str, NodeResult] = {}
        self.satisfied: set[str] = set()
        self.superseded: set[str] = set()
        self.retries: dict[str, int] = {}

        self.report = ExecutionReport(
            query=self.query, status="running",
            source=getattr(gateway, "source", "mock"),
        )
        self._t0 = 0.0

    # ── public ──────────────────────────────────────────────────────────────
    def run(self) -> ExecutionReport:
        limits = self.catalogue.limits
        self._t0 = time.perf_counter()
        fatal: Optional[str] = None
        recoveries = 0
        hard_cap = limits.max_nodes * (limits.max_recoveries + 2)

        while fatal is None:
            pending = [
                nid for nid in self.nodes
                if nid not in self.results
                and nid not in self.superseded
            ]
            if not pending:
                break
            if len(self.report.node_results) > hard_cap:
                fatal = f"iteration cap exceeded ({hard_cap})"
                break

            ready = [
                nid for nid in pending
                if all(d in self.satisfied for d in self.nodes[nid].depends_on)
            ]
            if not ready:
                fatal = f"deadlock: no runnable node among {pending}"
                break

            self._run_wave(ready)

            # Post-wave: critic-splice + satisfaction, in deterministic order.
            for nid in ready:
                nr = self.results[nid]
                if nr.status != NodeStatus.OK:
                    fatal = f"node {nid} failed: {nr.error}"
                    break
                node = self.nodes[nid]
                if not node.critic:
                    self.satisfied.add(nid)
                    continue
                fatal, replanned = self._critic_and_recovery(
                    node, nr, recoveries_done=recoveries,
                    max_recoveries=limits.max_recoveries,
                )
                if replanned:
                    recoveries += 1
                if fatal:
                    break

        self.report.total_ms = round((time.perf_counter() - self._t0) * 1000, 2)

        if fatal:
            self.report.status = "aborted"
            self.report.final_answer = None
            now = round((time.perf_counter() - self._t0) * 1000, 2)
            self.report.node_results.append(NodeResult(
                node_id="__abort__", skill="-", status=NodeStatus.FAILED,
                started_ms=now, ended_ms=now, error=fatal,
            ))
        else:
            self.report.status = "ok"
            self.report.final_answer = self._final_answer()

        self.report.node_results.sort(key=lambda r: r.started_ms)
        self.report.iterations = len(self.report.node_results)
        return self.report

    # ── waves ─────────────────────────────────────────────────────────────────
    def _run_wave(self, ready: list[str]) -> None:
        wave_t0 = time.perf_counter()
        produced: dict[str, NodeResult] = {}
        with ThreadPoolExecutor(max_workers=len(ready)) as pool:
            futs = {pool.submit(self._run_node, self.nodes[nid]): nid
                    for nid in ready}
            for fut in as_completed(futs):
                nr = fut.result()
                produced[nr.node_id] = nr
        wave_wall = round((time.perf_counter() - wave_t0) * 1000, 2)
        for nid, nr in produced.items():
            self.results[nid] = nr
            self.report.node_results.append(nr)
        self.report.waves.append(WaveRecord(
            index=len(self.report.waves),
            node_ids=list(ready),
            wall_ms=wave_wall,
            node_walls={nid: produced[nid].wall_ms for nid in ready},
        ))

    def _run_node(self, node: GraphNode) -> NodeResult:
        started = round((time.perf_counter() - self._t0) * 1000, 2)
        kind = self.catalogue.kind_of(node.skill)
        spec = self.catalogue.get(node.skill)
        try:
            resolved = _resolve(node.inputs, self.results)
        except (KeyError, TypeError) as exc:
            ended = round((time.perf_counter() - self._t0) * 1000, 2)
            return NodeResult(node_id=node.id, skill=node.skill,
                              status=NodeStatus.FAILED, started_ms=started,
                              ended_ms=ended, error=f"input resolution: {exc}")

        mechanism = _MECHANISMS.get(kind)
        if mechanism is None:
            ended = round((time.perf_counter() - self._t0) * 1000, 2)
            return NodeResult(node_id=node.id, skill=node.skill,
                              status=NodeStatus.FAILED, started_ms=started,
                              ended_ms=ended,
                              error=f"no mechanism for kind {kind!r}")
        try:
            output, aux = mechanism(self, spec, resolved)
            status, error = NodeStatus.OK, None
        except Exception as exc:  # noqa: BLE001 — surface any node error cleanly
            output, aux, status, error = None, {}, NodeStatus.FAILED, str(exc)
        ended = round((time.perf_counter() - self._t0) * 1000, 2)
        return NodeResult(node_id=node.id, skill=node.skill, status=status,
                          output=output, started_ms=started, ended_ms=ended,
                          error=error, aux=aux)

    # ── generic mechanisms (dispatched by kind, never by skill name) ─────────
    def _mech_llm(self, spec, inputs):
        return self.gateway.run_llm(spec, inputs, self.query), {}

    def _mech_coder(self, spec, inputs):
        code = self.gateway.run_code(spec, inputs, self.query)
        res = self.sandbox.run(code, inputs)
        if not res.ok:
            raise RuntimeError(f"sandbox: {res.error}")
        return res.value, {"code": code, "stdout": res.stdout.strip(),
                           "sandbox_wall_ms": res.wall_ms}

    # ── critic + recovery ─────────────────────────────────────────────────────
    def _critic_and_recovery(self, node: GraphNode, nr: NodeResult, *,
                             recoveries_done: int,
                             max_recoveries: int) -> tuple[Optional[str], bool]:
        """Verify a flagged producer; on failure drive recovery.

        Returns ``(fatal_message_or_None, replanned)``.
        """
        verdict = critic_mod.verify(node.critic, nr.output, self.sandbox)
        # The critic runs as its own audited step "between" producer and successor.
        c_now = round((time.perf_counter() - self._t0) * 1000, 2)
        self.report.node_results.append(NodeResult(
            node_id=f"{node.id}__critic", skill="critic",
            status=NodeStatus.OK if verdict.passed else NodeStatus.FAILED,
            output=verdict.model_dump(), started_ms=c_now, ended_ms=c_now,
            aux={"property": node.critic},
        ))
        self.report.critics.append(CriticRecord(producer_id=node.id, verdict=verdict))

        if verdict.passed:
            self.satisfied.add(node.id)
            return None, False

        decision = recovery_mod.classify(verdict)
        if decision.action == RecoveryAction.ACCEPT:
            self.satisfied.add(node.id)
            return None, False
        if decision.action == RecoveryAction.RETRY:
            n = self.retries.get(node.id, 0)
            if n >= 1:
                return f"retry budget exhausted for {node.id}", False
            self.retries[node.id] = n + 1
            del self.results[node.id]  # re-run next wave
            self.report.recoveries.append(RecoveryRecord(
                failed_producer=node.id, verdict_kind=verdict.kind,
                action="retry", reason=decision.reason))
            return None, False
        if decision.action == RecoveryAction.REPLAN:
            if recoveries_done >= max_recoveries:
                self.report.recoveries.append(RecoveryRecord(
                    failed_producer=node.id, verdict_kind=verdict.kind,
                    action="abort",
                    reason=f"recovery budget exhausted (max={max_recoveries})"))
                return (f"recovery budget exhausted (max_recoveries="
                        f"{max_recoveries})"), False
            fatal = self._replan(node, nr, verdict, decision)
            return fatal, (fatal is None)
        # ABORT
        self.report.recoveries.append(RecoveryRecord(
            failed_producer=node.id, verdict_kind=verdict.kind,
            action="abort", reason=decision.reason))
        return f"critic failed ({verdict.kind}); recovery=abort: {verdict.detail}", False

    def _replan(self, node, nr, verdict, decision) -> Optional[str]:
        subgraph = planner_mod.recover(
            self.query, self.gateway, self.catalogue, nr, verdict,
            existing_ids=set(self.nodes),
        )
        if not subgraph.nodes:
            return f"no corrective subgraph for kind {verdict.kind!r}"
        new_producer = subgraph.terminal_ids()[0]
        # splice the subgraph in
        for sn in subgraph.nodes:
            self.nodes[sn.id] = sn
        # rewire every consumer of the failed producer onto the new producer
        for m in self.nodes.values():
            if node.id in m.depends_on:
                m.depends_on = [new_producer if d == node.id else d
                                for d in m.depends_on]
                m.inputs = _rewrite_refs(m.inputs, node.id, new_producer)
        self.superseded.add(node.id)
        self.report.recoveries.append(RecoveryRecord(
            failed_producer=node.id, verdict_kind=verdict.kind,
            action="replan", reason=decision.reason,
            new_nodes=[sn.id for sn in subgraph.nodes], new_producer=new_producer,
        ))
        return None

    # ── final answer ──────────────────────────────────────────────────────────
    def _final_answer(self) -> Optional[str]:
        depended = {d for n in self.nodes.values() for d in n.depends_on}
        for nid, n in self.nodes.items():
            if nid in depended or nid in self.superseded:
                continue
            r = self.results.get(nid)
            if r and isinstance(r.output, dict) and "answer" in r.output:
                return r.output["answer"]
        # fall back to any satisfied node carrying an answer
        for r in self.results.values():
            if isinstance(r.output, dict) and "answer" in r.output:
                return r.output["answer"]
        return None


_MECHANISMS = {
    "llm": Executor._mech_llm,
    "coder": Executor._mech_coder,
}
