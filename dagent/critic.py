"""The Critic — verifies a checkable property of a producer's output.

The Critic never asks a model to grade itself. It verifies by **recomputation**,
using the same tool the Coder uses — the SandboxExecutor. For ``budget_fit`` it
runs a small, independent program to recompute the sum of the line items from
scratch, then checks two things in Python:

  * consistency — the recomputed sum equals the producer's claimed ``total``;
  * constraint  — ``total`` is within the stated ``budget``.

The ``kind`` token in the verdict is the contract the recovery classifier reads.
"""
from __future__ import annotations

from .sandbox import SandboxExecutor
from .schemas import CriticVerdict

# Independent recompute — deliberately NOT the producer's program.
_RECOMPUTE_SUM = (
    "import json\n"
    "s = round(sum(li['cost'] for li in INPUTS['line_items']), 2)\n"
    "print(json.dumps({'recomputed_sum': s}))\n"
)


def verify(property_name: str, output: object, sandbox: SandboxExecutor) -> CriticVerdict:
    if property_name == "budget_fit":
        return _verify_budget_fit(output, sandbox)
    return CriticVerdict(
        passed=False, property=property_name, kind="unknown_property",
        detail=f"no verifier registered for property {property_name!r}",
    )


def _verify_budget_fit(output: object, sandbox: SandboxExecutor) -> CriticVerdict:
    if not isinstance(output, dict) or "line_items" not in output \
            or "total" not in output or "budget" not in output:
        return CriticVerdict(
            passed=False, property="budget_fit", kind="schema_invalid",
            detail="producer output lacks line_items/total/budget",
        )

    line_items = output["line_items"]
    claimed_total = float(output["total"])
    budget = float(output["budget"])

    res = sandbox.run(_RECOMPUTE_SUM, {"line_items": line_items})
    if not res.ok:
        return CriticVerdict(
            passed=False, property="budget_fit", kind="schema_invalid",
            detail=f"recompute failed: {res.error}",
        )
    recomputed = float(res.value["recomputed_sum"])
    evidence = {
        "recomputed_sum": recomputed,
        "claimed_total": claimed_total,
        "budget": budget,
    }

    if abs(recomputed - claimed_total) > 0.01:
        return CriticVerdict(
            passed=False, property="budget_fit", kind="inconsistent_total",
            detail=(f"recomputed sum {recomputed} != claimed total "
                    f"{claimed_total}"),
            evidence=evidence,
        )
    if claimed_total > budget:
        return CriticVerdict(
            passed=False, property="budget_fit", kind="budget_exceeded",
            detail=(f"total {claimed_total} exceeds budget {budget} by "
                    f"{round(claimed_total - budget, 2)}"),
            evidence=evidence,
        )
    return CriticVerdict(
        passed=True, property="budget_fit", kind="ok",
        detail=(f"total {claimed_total} within budget {budget}; sum consistent"),
        evidence=evidence,
    )
