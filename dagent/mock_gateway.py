"""Deterministic, offline Gateway — the honest stand-in for a live model.

Enabled by default (``DAGENT_MOCK`` unset or ``=1``) so the whole agent runs and
produces real logs with no API key. It is a *mock of the model only*: the graphs
it plans, the JSON its `llm` skills return, and the Python its `coder` skill
emits are hand-authored — but everything downstream is real. The SandboxExecutor
runs the emitted Python for real, the Critic recomputes for real, and the
Executor's concurrency and wall-clock are measured for real. Every record the
Executor writes is tagged ``source: "mock"`` (via :attr:`MockGateway.source`),
so the mock is transparent, never deceptive.

A per-model-call latency (``sim_latency_s``, overridable per topic) is the only
thing invented purely for demonstration: it gives the parallel-fan-out proof
real wall-clock to measure. It is documented as such.
"""
from __future__ import annotations

import time

from .schemas import CriticVerdict, Graph, GraphNode, NodeResult
from .skills import Catalogue, SkillSpec

# ── canned destination facts (the `facts` skill's "knowledge") ──────────────
_FACTS: dict[str, dict] = {
    "tokyo": {
        "topic": "Tokyo", "currency": "JPY",
        "summary": "Dense, ultra-efficient transit and world-class food.",
        "climate": "Humid subtropical; hot, wet summers.",
        "est_daily_cost_usd": 180,
    },
    "lisbon": {
        "topic": "Lisbon", "currency": "EUR",
        "summary": "Walkable, sunny, affordable Atlantic capital.",
        "climate": "Mediterranean; mild and dry.",
        "est_daily_cost_usd": 110,
    },
    "reykjavik": {
        "topic": "Reykjavik", "currency": "ISK",
        "summary": "Compact Nordic capital; gateway to volcanic nature.",
        "climate": "Subpolar oceanic; cool and windy.",
        "est_daily_cost_usd": 160,
    },
}

# Distinct simulated latencies make the parallel proof unambiguous: the layer's
# wall-clock should equal the MAX of these (0.6s), not their SUM (1.2s).
_TOPIC_LATENCY = {"tokyo": 0.2, "lisbon": 0.4, "reykjavik": 0.6}

# Canned French translations for the Part-5 translator demo.
_FR = {
    "Where is the train station?": "Où est la gare ?",
    "Thank you": "Merci",
    "One coffee, please": "Un café, s'il vous plaît",
}


def _parse_budget(query: str) -> int:
    """Pull the first '$<number>' out of the query (the Planner extracting a
    constraint). Simple char scan — no regex."""
    i = query.find("$")
    if i == -1:
        return 0
    j = i + 1
    digits = []
    while j < len(query) and (query[j].isdigit() or query[j] == ","):
        if query[j].isdigit():
            digits.append(query[j])
        j += 1
    return int("".join(digits)) if digits else 0


class MockGateway:
    source = "mock"

    def __init__(self, sim_latency_s: float = 0.25):
        self.sim_latency_s = sim_latency_s

    # ── Planner ─────────────────────────────────────────────────────────────
    def plan(self, query: str, catalogue: Catalogue) -> Graph:
        q = query.lower()

        # hello — smallest path: a single formatter node, no dependencies.
        if q.strip() in {"hello", "hello!", "hi", "hey"} or q.startswith("hello"):
            return Graph(query=query, nodes=[
                GraphNode(id="reply", skill="formatter",
                          inputs={"kind": "greeting", "query": query}),
            ])

        # coder demo (Part 4) — JFK→LHR distance + flight time.
        if "jfk" in q and "lhr" in q and "distance" in q:
            return Graph(query=query, nodes=[
                GraphNode(id="calc", skill="coder", inputs={
                    "task": "distance", "origin": "JFK", "dest": "LHR",
                    "lat1": 40.6413, "lon1": -73.7781,
                    "lat2": 51.4700, "lon2": -0.4543,
                    "cruise_kmh": 900, "taxi_min": 30,
                }),
                GraphNode(id="reply", skill="formatter", depends_on=["calc"],
                          inputs={"kind": "distance", "result": "${calc}"}),
            ])

        # translator (Part 5).
        if "translate" in q and "french" in q:
            phrases = ["Where is the train station?", "Thank you", "One coffee, please"]
            return Graph(query=query, nodes=[
                GraphNode(id="tr", skill="translator", inputs={
                    "phrases": phrases, "target_language": "French",
                }),
                GraphNode(id="reply", skill="formatter", depends_on=["tr"],
                          inputs={"kind": "translate", "result": "${tr}"}),
            ])

        # 3-stop budget trip (Part 3 critic query — pass or fail by budget).
        if "3-stop" in q or ("budget" in q and "reykjavik" in q):
            budget = _parse_budget(query) or 2000
            return Graph(query=query, nodes=[
                GraphNode(id="ft", skill="facts", inputs={"topic": "Tokyo"}),
                GraphNode(id="fl", skill="facts", inputs={"topic": "Lisbon"}),
                GraphNode(id="fr", skill="facts", inputs={"topic": "Reykjavik"}),
                GraphNode(id="budget", skill="coder",
                          depends_on=["ft", "fl", "fr"], critic="budget_fit",
                          inputs={
                              "task": "budget", "budget": budget, "currency": "USD",
                              "items": [
                                  {"label": "Tokyo (4n)",
                                   "daily": "${ft.est_daily_cost_usd}", "nights": 4},
                                  {"label": "Lisbon (3n)",
                                   "daily": "${fl.est_daily_cost_usd}", "nights": 3},
                                  {"label": "Reykjavik (3n)",
                                   "daily": "${fr.est_daily_cost_usd}", "nights": 3},
                              ],
                          }),
                GraphNode(id="reply", skill="formatter", depends_on=["budget"],
                          inputs={"kind": "budget", "result": "${budget}"}),
            ])

        # parallel fan-out (Part 2) — compare three destinations.
        if "compare" in q and "reykjavik" in q:
            return Graph(query=query, nodes=[
                GraphNode(id="ft", skill="facts", inputs={"topic": "Tokyo"}),
                GraphNode(id="fl", skill="facts", inputs={"topic": "Lisbon"}),
                GraphNode(id="fr", skill="facts", inputs={"topic": "Reykjavik"}),
                GraphNode(id="reply", skill="formatter",
                          depends_on=["ft", "fl", "fr"],
                          inputs={"kind": "compare",
                                  "places": ["${ft}", "${fl}", "${fr}"]}),
            ])

        # J — two independent facts (small fan-out), one-line take on each.
        if "one-line take" in q and "tokyo" in q and "lisbon" in q:
            return Graph(query=query, nodes=[
                GraphNode(id="ft", skill="facts", inputs={"topic": "Tokyo"}),
                GraphNode(id="fl", skill="facts", inputs={"topic": "Lisbon"}),
                GraphNode(id="reply", skill="formatter", depends_on=["ft", "fl"],
                          inputs={"kind": "compare", "places": ["${ft}", "${fl}"]}),
            ])

        # K — single-city budget with a Critic on the happy path (passes).
        if "confirm" in q and "tokyo" in q and "$" in query:
            budget = _parse_budget(query) or 1000
            return Graph(query=query, nodes=[
                GraphNode(id="ft", skill="facts", inputs={"topic": "Tokyo"}),
                GraphNode(id="budget", skill="coder", depends_on=["ft"],
                          critic="budget_fit", inputs={
                              "task": "budget", "budget": budget, "currency": "USD",
                              "items": [{"label": "Tokyo lodging+food (4n)",
                                         "daily": "${ft.est_daily_cost_usd}",
                                         "nights": 4}],
                          }),
                GraphNode(id="reply", skill="formatter", depends_on=["budget"],
                          inputs={"kind": "budget", "result": "${budget}"}),
            ])

        # I — facts → coder(multiply) → formatter (linear, exact compute).
        if "tokyo" in q and "nights" in q and ("total" in q or "spend" in q):
            return Graph(query=query, nodes=[
                GraphNode(id="ft", skill="facts", inputs={"topic": "Tokyo"}),
                GraphNode(id="calc", skill="coder", depends_on=["ft"], inputs={
                    "task": "multiply", "nights": 4,
                    "daily_cost": "${ft.est_daily_cost_usd}",
                    "currency": "${ft.currency}",
                }),
                GraphNode(id="reply", skill="formatter", depends_on=["calc"],
                          inputs={"kind": "fact_compute", "topic": "Tokyo",
                                  "result": "${calc}"}),
            ])

        # A — single factual lookup (currency in Lisbon).
        if "currency" in q and "lisbon" in q:
            return Graph(query=query, nodes=[
                GraphNode(id="fl", skill="facts", inputs={"topic": "Lisbon"}),
                GraphNode(id="reply", skill="formatter", depends_on=["fl"],
                          inputs={"kind": "fact_single", "topic": "Lisbon",
                                  "field": "currency", "facts": "${fl}"}),
            ])

        # fallback — a plain formatter echo.
        return Graph(query=query, nodes=[
            GraphNode(id="reply", skill="formatter",
                      inputs={"kind": "fallback", "query": query}),
        ])

    # ── Planner recovery (corrective subgraph) ───────────────────────────────
    def recover(self, query: str, catalogue: Catalogue,
                failed: NodeResult, verdict: CriticVerdict) -> Graph:
        out = failed.output or {}
        if verdict.kind == "budget_exceeded":
            # Trim the most expensive stops until the trip fits the budget; the
            # new producer is re-flagged so the Critic re-verifies it.
            return Graph(query=query, nodes=[
                GraphNode(id="recovery_trim", skill="coder", critic="budget_fit",
                          inputs={
                              "task": "trim",
                              "line_items": out.get("line_items", []),
                              "budget": out.get("budget", 0),
                              "currency": out.get("currency", "USD"),
                          }),
            ])
        # No corrective subgraph for other kinds — Executor will fall through.
        return Graph(query=query, nodes=[])

    # ── generic per-node mechanisms ──────────────────────────────────────────
    def run_llm(self, skill: SkillSpec, inputs: dict, query: str) -> dict:
        self._sleep_for(skill, inputs)
        if skill.name == "facts":
            return self._facts(inputs)
        if skill.name == "translator":
            return self._translate(inputs)
        if skill.name == "formatter":
            return {"answer": self._format(inputs)}
        # A generic llm skill we don't special-case: echo its inputs.
        return {"skill": skill.name, "inputs": inputs}

    def run_code(self, skill: SkillSpec, inputs: dict, query: str) -> str:
        self._sleep_for(skill, inputs)
        return _CODE_TEMPLATES[inputs["task"]]

    # ── helpers ───────────────────────────────────────────────────────────────
    def _sleep_for(self, skill: SkillSpec, inputs: dict) -> None:
        topic = str(inputs.get("topic", "")).lower()
        time.sleep(_TOPIC_LATENCY.get(topic, self.sim_latency_s))

    def _facts(self, inputs: dict) -> dict:
        topic = str(inputs.get("topic", "")).strip()
        rec = _FACTS.get(topic.lower())
        if rec is None:
            return {"topic": topic, "summary": "(no canned facts for this topic)"}
        return dict(rec)

    def _translate(self, inputs: dict) -> dict:
        phrases = inputs.get("phrases", [])
        lang = inputs.get("target_language", "French")
        return {
            "target_language": lang,
            "translations": [
                {"source": p, "translation": _FR.get(p, f"[{lang}] {p}")}
                for p in phrases
            ],
        }

    def _format(self, inputs: dict) -> str:
        kind = inputs.get("kind")
        if kind == "greeting":
            return ("Hello! I'm a DAG-based travel agent. Ask me to compare "
                    "destinations, budget a multi-stop trip, translate travel "
                    "phrases, or compute a flight's distance and time.")
        if kind == "fallback":
            return f"I received: {inputs.get('query')!r}, but had no plan for it."
        if kind == "fact_single":
            facts = inputs.get("facts", {})
            field = inputs.get("field")
            topic = inputs.get("topic")
            val = facts.get(field) if isinstance(facts, dict) else None
            if field == "currency":
                return f"{topic}'s local currency is the {val}."
            return f"{topic} — {field}: {val}."
        if kind == "fact_compute":
            r = inputs.get("result", {})
            return (f"At {inputs.get('topic')}'s typical ~${r.get('daily_cost')}/night, "
                    f"{r.get('nights')} nights comes to "
                    f"${r.get('total')} {r.get('currency','USD')} "
                    f"(lodging + food estimate).")
        if kind == "compare":
            places = inputs.get("places", [])
            lines = []
            for p in places:
                if isinstance(p, dict):
                    lines.append(f"• {p.get('topic')}: {p.get('summary')} "
                                 f"({p.get('currency')}, ~${p.get('est_daily_cost_usd')}/day)")
            return "Here's a one-line take on each:\n" + "\n".join(lines)
        if kind == "distance":
            r = inputs.get("result", {})
            return (f"{r.get('origin')}→{r.get('dest')} is about "
                    f"{r.get('distance_km')} km (great-circle). At "
                    f"{r.get('cruise_kmh')} km/h cruise plus {r.get('taxi_min')} min "
                    f"taxi/climb, the flight runs roughly {r.get('flight_time_hm')} "
                    f"({r.get('flight_time_min')} min).")
        if kind == "translate":
            r = inputs.get("result", {})
            lines = [f"• {t['source']} → {t['translation']}"
                     for t in r.get("translations", [])]
            return (f"Here are your phrases in {r.get('target_language')}:\n"
                    + "\n".join(lines))
        if kind == "budget":
            r = inputs.get("result", {})
            items = r.get("line_items", [])
            total = r.get("total")
            budget = r.get("budget")
            lines = [f"• {it['label']}: ${it['cost']}" for it in items]
            head = "Here's the cost breakdown:\n" + "\n".join(lines)
            verdict = (f"\nTotal ${total} vs budget ${budget} — "
                       f"{'fits ✓' if total <= budget else 'OVER by $' + str(round(total-budget,2))}.")
            dropped = r.get("dropped")
            if dropped:
                head = ("After trimming to fit your budget (dropped: "
                        + ", ".join(dropped) + "):\n" + "\n".join(lines))
            return head + verdict
        return str(inputs)


# ── REAL Python the SandboxExecutor runs (returned verbatim by run_code) ─────
# Each program reads its data from the injected `INPUTS` dict and prints exactly
# one JSON object. These are genuine programs, not strings the mock parses.
_CODE_TEMPLATES: dict[str, str] = {
    "multiply": '''import json
daily = INPUTS["daily_cost"]
nights = INPUTS["nights"]
total = round(daily * nights, 2)
result = {"daily_cost": daily, "nights": nights, "total": total,
          "currency": INPUTS.get("currency", "USD")}
print(json.dumps(result))
''',
    "budget": '''import json
items = INPUTS["items"]
budget = INPUTS["budget"]
line_items = [{"label": it["label"], "cost": round(it["daily"] * it["nights"], 2)}
              for it in items]
total = round(sum(li["cost"] for li in line_items), 2)
result = {"line_items": line_items, "total": total, "budget": budget,
          "currency": INPUTS.get("currency", "USD")}
print(json.dumps(result))
''',
    "distance": '''import json, math
R = 6371.0
lat1, lon1 = math.radians(INPUTS["lat1"]), math.radians(INPUTS["lon1"])
lat2, lon2 = math.radians(INPUTS["lat2"]), math.radians(INPUTS["lon2"])
dlat, dlon = lat2 - lat1, lon2 - lon1
a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
c = 2 * math.asin(math.sqrt(a))
distance_km = round(R * c, 1)
flight_min = round(distance_km / INPUTS["cruise_kmh"] * 60 + INPUTS["taxi_min"])
result = {"origin": INPUTS.get("origin"), "dest": INPUTS.get("dest"),
          "distance_km": distance_km, "cruise_kmh": INPUTS["cruise_kmh"],
          "taxi_min": INPUTS["taxi_min"], "flight_time_min": flight_min,
          "flight_time_hm": f"{flight_min // 60}h {flight_min % 60}m"}
print(json.dumps(result))
''',
    "trim": '''import json
# Trim the itinerary to fit the budget by dropping the last (least-essential)
# stops first, keeping the headline destination.
remaining = list(INPUTS["line_items"])
budget = INPUTS["budget"]
dropped = []
total = round(sum(li["cost"] for li in remaining), 2)
while total > budget and len(remaining) > 1:
    cut = remaining.pop()
    dropped.append(cut["label"])
    total = round(sum(li["cost"] for li in remaining), 2)
result = {"line_items": remaining, "total": total, "budget": budget,
          "dropped": dropped, "currency": INPUTS.get("currency", "USD")}
print(json.dumps(result))
''',
}
