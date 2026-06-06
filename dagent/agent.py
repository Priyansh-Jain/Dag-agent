"""The orchestrator — query in, answer out, with a full audit trail.

It does only the wiring the architecture demands and nothing the layers should
own themselves:

    query -> Planner.plan -> Executor.run -> answer

Everything interesting (parallel scheduling, the Critic, recovery) lives in the
Executor. This module also renders the two artifacts a grader reads: a
machine-readable JSONL trace and a human-readable transcript.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from . import planner as planner_mod
from .executor import Executor, ExecutionReport
from .gateway import Gateway, get_gateway
from .sandbox import SandboxExecutor
from .schemas import Graph
from .skills import Catalogue, default_config_path, load_catalogue


def run_query(
    query: str,
    *,
    catalogue: Optional[Catalogue] = None,
    gateway: Optional[Gateway] = None,
) -> tuple[dict, ExecutionReport]:
    """Run one query. Returns (plan_snapshot, execution_report).

    The snapshot is taken *before* execution because recovery mutates the graph
    in place; the snapshot preserves what the Planner originally emitted.
    """
    catalogue = catalogue or load_catalogue(default_config_path())
    gateway = gateway or get_gateway(catalogue.limits.sim_latency_s)

    graph: Graph = planner_mod.plan(query, gateway, catalogue)
    snapshot = graph.model_dump()

    report = Executor(graph, catalogue, gateway, SandboxExecutor()).run()
    return snapshot, report


# ── layering (for display + the parallel proof) ─────────────────────────────
def _layers(nodes: list[dict]) -> list[list[str]]:
    by_id = {n["id"]: n for n in nodes}
    placed: dict[str, int] = {}

    def depth(nid: str, seen: frozenset = frozenset()) -> int:
        if nid in placed:
            return placed[nid]
        deps = by_id[nid]["depends_on"]
        d = 0 if not deps else 1 + max(depth(x, seen | {nid}) for x in deps)
        placed[nid] = d
        return d

    for nid in by_id:
        depth(nid)
    out: list[list[str]] = []
    for nid, d in sorted(placed.items(), key=lambda kv: (kv[1], kv[0])):
        while len(out) <= d:
            out.append([])
        out[d].append(nid)
    return out


# ── trace (JSONL) ───────────────────────────────────────────────────────────
def write_trace(snapshot: dict, report: ExecutionReport, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        fh.write(json.dumps({"event": "plan", "source": report.source,
                             "graph": snapshot}) + "\n")
        for nr in report.node_results:
            fh.write(json.dumps({
                "event": "node", "source": report.source,
                "node_id": nr.node_id, "skill": nr.skill,
                "status": nr.status.value, "wall_ms": nr.wall_ms,
                "output": nr.output, "aux": nr.aux, "error": nr.error,
            }, default=str) + "\n")
        for c in report.critics:
            fh.write(json.dumps({"event": "critic", "source": report.source,
                                 "producer": c.producer_id,
                                 "verdict": c.verdict.model_dump()}) + "\n")
        for r in report.recoveries:
            fh.write(json.dumps({"event": "recovery", **r.model_dump()}) + "\n")
        fh.write(json.dumps({
            "event": "done", "status": report.status,
            "iterations": report.iterations, "total_ms": report.total_ms,
            "final_answer": report.final_answer,
        }, default=str) + "\n")


# ── transcript (human-readable) ─────────────────────────────────────────────
def render_transcript(snapshot: dict, report: ExecutionReport,
                      bound: Optional[dict] = None) -> str:
    L = []
    bar = "=" * 78
    L.append(bar)
    L.append(f"QUERY: {snapshot['query']}")
    L.append(bar)

    nodes = snapshot["nodes"]
    L.append(f"\nPLAN — graph emitted by the Planner ({len(nodes)} nodes):")
    for n in nodes:
        deps = ",".join(n["depends_on"]) or "-"
        crit = n["critic"] or "-"
        L.append(f"  {n['id']:<14} {n['skill']:<11} deps=[{deps}]  critic={crit}")
    layers = _layers(nodes)
    L.append("  topological layers: "
             + "  ->  ".join("{" + ", ".join(lyr) + "}" for lyr in layers))

    L.append(f"\nEXECUTION (gateway source: {report.source}):")
    for w in report.waves:
        tag = (f"[parallel x{len(w.node_ids)}]" if w.parallel else "[single]")
        line = f"  wave {w.index}  {tag:<14} wall={w.wall_ms}ms"
        if w.parallel:
            verdict = "max<sum ✓" if w.wall_ms < 0.7 * w.sum_node_ms else "NOT parallel ✗"
            line += (f"   (max branch={w.max_node_ms}ms, "
                     f"sum={w.sum_node_ms}ms)  {verdict}")
        L.append(line)
        for nid in w.node_ids:
            L.append(f"       - {nid:<12} wall={w.node_walls[nid]}ms")

    if report.critics:
        L.append("\nCRITIC (spliced between flagged producer and successor):")
        for c in report.critics:
            v = c.verdict
            L.append(f"  {c.producer_id:<12} property={v.property}  "
                     f"{'PASS ✓' if v.passed else 'FAIL ✗ (' + v.kind + ')'}")
            L.append(f"       {v.detail}")
            if v.evidence:
                L.append(f"       evidence: {json.dumps(v.evidence)}")

    if report.recoveries:
        L.append("\nRECOVERY:")
        for r in report.recoveries:
            extra = ""
            if r.new_nodes:
                extra = (f" -> spliced {r.new_nodes}; new producer "
                         f"'{r.new_producer}'")
            L.append(f"  {r.failed_producer} ({r.verdict_kind}) -> "
                     f"{r.action.upper()}: {r.reason}{extra}")
    else:
        L.append("\nRECOVERY: none")

    coders = [nr for nr in report.node_results if nr.aux.get("code")]
    if coders:
        L.append("\nCODER PROGRAMS (emitted Python, run in the SandboxExecutor):")
        for nr in coders:
            L.append(f"  [{nr.node_id}]")
            for ln in nr.aux["code"].rstrip().splitlines():
                L.append(f"    | {ln}")
            L.append(f"    stdout: {nr.aux.get('stdout')}")

    L.append("\nNODE OUTPUTS:")
    for nr in report.node_results:
        if nr.node_id == "__abort__":
            L.append(f"  ABORT: {nr.error}")
            continue
        out = json.dumps(nr.output, default=str)
        if len(out) > 240:
            out = out[:240] + "…"
        L.append(f"  {nr.node_id:<16} [{nr.status.value}] {out}")

    L.append("\nFINAL ANSWER:")
    L.append(report.final_answer or "(none — aborted)")

    L.append("")
    summary = (f"BOUNDS: iterations={report.iterations}  "
               f"wall={report.total_ms}ms  status={report.status}")
    if bound:
        it_ok = report.iterations <= bound["iterations_max"]
        wall_ok = report.total_ms <= bound["wall_ms_max"]
        st_ok = report.status == bound.get("expect_status", "ok")
        summary = (f"BOUNDS: iterations={report.iterations} "
                   f"(<= {bound['iterations_max']} {'✓' if it_ok else '✗'})   "
                   f"wall={report.total_ms}ms "
                   f"(<= {bound['wall_ms_max']} {'✓' if wall_ok else '✗'})   "
                   f"status={report.status} "
                   f"(== {bound.get('expect_status','ok')} {'✓' if st_ok else '✗'})")
    L.append(summary)
    return "\n".join(L)


def write_logs(label: str, snapshot: dict, report: ExecutionReport,
               log_dir: Path, bound: Optional[dict] = None) -> tuple[Path, Path]:
    log_dir = Path(log_dir)
    transcript_path = log_dir / f"transcript_{label}.txt"
    trace_path = log_dir / f"trace_{label}.jsonl"
    log_dir.mkdir(parents=True, exist_ok=True)
    transcript_path.write_text(render_transcript(snapshot, report, bound),
                               encoding="utf-8")
    write_trace(snapshot, report, trace_path)
    return transcript_path, trace_path
