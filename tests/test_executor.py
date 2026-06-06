"""Unit tests for the Executor's generic guarantees.

These pin the architectural properties the assignment cares about:
  * a parallel layer's wall-clock is the MAX of its branches, not the SUM;
  * dependencies impose ordering (a consumer runs after its producer);
  * ``${node.field}`` references are resolved from upstream output;
  * a cyclic graph is rejected (it isn't a DAG);
  * a brand-new skill of an existing kind runs with NO Executor change.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dagent.executor import Executor, _MECHANISMS  # noqa: E402
from dagent.planner import PlanError, _assert_acyclic  # noqa: E402
from dagent.schemas import Graph, GraphNode  # noqa: E402
from dagent.skills import KNOWN_KINDS, Catalogue, Limits, SkillSpec  # noqa: E402


class StubGateway:
    source = "stub"

    def run_llm(self, skill, inputs, query):
        ms = inputs.get("sleep_ms", 0)
        if ms:
            time.sleep(ms / 1000.0)
        return {"skill": skill.name, "inputs": inputs,
                "answer": inputs.get("say", f"{skill.name} ran")}

    def run_code(self, skill, inputs, query):
        return "import json\nprint(json.dumps({'echo': INPUTS}))\n"

    def plan(self, query, catalogue):  # unused here
        raise NotImplementedError

    def recover(self, query, catalogue, failed, verdict):  # unused here
        raise NotImplementedError


def _catalogue(*skill_names: str, kind: str = "llm") -> Catalogue:
    skills = {
        name: SkillSpec(name=name, kind=kind, description="(test)",
                        prompt="(test)", prompt_text="")
        for name in skill_names
    }
    return Catalogue(skills=skills, limits=Limits(sim_latency_s=0.0))


def test_parallel_layer_walltime_is_max_not_sum():
    cat = _catalogue("sleeper")
    g = Graph(query="q", nodes=[
        GraphNode(id="a", skill="sleeper", inputs={"sleep_ms": 200}),
        GraphNode(id="b", skill="sleeper", inputs={"sleep_ms": 300}),
        GraphNode(id="c", skill="sleeper", inputs={"sleep_ms": 400}),
    ])
    report = Executor(g, cat, StubGateway()).run()
    assert report.status == "ok"
    wave = next(w for w in report.waves if len(w.node_ids) == 3)
    assert wave.wall_ms < 0.7 * wave.sum_node_ms, (wave.wall_ms, wave.sum_node_ms)
    assert wave.wall_ms <= 1.5 * wave.max_node_ms, (wave.wall_ms, wave.max_node_ms)


def test_dependency_imposes_ordering():
    cat = _catalogue("sleeper")
    g = Graph(query="q", nodes=[
        GraphNode(id="p", skill="sleeper", inputs={"sleep_ms": 150}),
        GraphNode(id="c", skill="sleeper", depends_on=["p"], inputs={"sleep_ms": 10}),
    ])
    report = Executor(g, cat, StubGateway()).run()
    res = {nr.node_id: nr for nr in report.node_results}
    assert res["c"].started_ms >= res["p"].ended_ms - 1.0


def test_reference_resolution():
    cat = _catalogue("worker")
    g = Graph(query="q", nodes=[
        GraphNode(id="p", skill="worker", inputs={"say": "hello"}),
        GraphNode(id="c", skill="worker", depends_on=["p"],
                  inputs={"got": "${p.answer}"}),
    ])
    report = Executor(g, cat, StubGateway()).run()
    res = {nr.node_id: nr for nr in report.node_results}
    assert res["c"].output["inputs"]["got"] == "hello"


def test_cycle_is_rejected():
    g = Graph(query="q", nodes=[
        GraphNode(id="a", skill="x", depends_on=["b"]),
        GraphNode(id="b", skill="x", depends_on=["a"]),
    ])
    try:
        _assert_acyclic(g)
    except PlanError:
        return
    raise AssertionError("cycle was not rejected")


def test_new_skill_runs_without_executor_change():
    # 'haiku' is a skill the Executor has never seen — but it is kind=llm, an
    # existing mechanism, so the Executor runs it with zero code change.
    cat = _catalogue("haiku")
    g = Graph(query="q", nodes=[
        GraphNode(id="n", skill="haiku", inputs={"say": "five-seven-five"}),
    ])
    report = Executor(g, cat, StubGateway()).run()
    assert report.status == "ok"
    assert report.node_results[0].output["answer"] == "five-seven-five"


def test_executor_dispatches_only_by_known_kinds():
    # The Executor's mechanism table is keyed by generic kinds, never skill
    # names. A new *kind* would be the only legitimate reason to touch it.
    assert set(_MECHANISMS).issubset(KNOWN_KINDS)
    assert "llm" in _MECHANISMS and "coder" in _MECHANISMS


if __name__ == "__main__":
    from _runner import main
    main(globals())
