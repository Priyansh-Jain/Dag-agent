"""The recovery classifier.

Given a failed Critic verdict, decide what the Executor should do. This is a
pure, total function from a verdict to a :class:`RecoveryDecision` — no I/O, no
model call — which is exactly why it is unit-testable and why its tests must
keep passing after any change elsewhere (see ``tests/test_recovery.py``).

The mapping encodes the agent's recovery policy:

  budget_exceeded   -> REPLAN  (the plan is wrong for the constraint; re-plan it)
  inconsistent_total-> RETRY   (arithmetic mismatch; re-run the producer)
  schema_invalid    -> ABORT   (malformed output; recovery can't help)
  unknown_property  -> ABORT   (we can't verify it; don't pretend to fix it)
  ok / passed       -> ACCEPT  (nothing to recover)
  <anything else>   -> ABORT   (fail closed; never loop on an unknown failure)
"""
from __future__ import annotations

from .schemas import CriticVerdict, RecoveryAction, RecoveryDecision

_POLICY: dict[str, RecoveryAction] = {
    "budget_exceeded": RecoveryAction.REPLAN,
    "inconsistent_total": RecoveryAction.RETRY,
    "schema_invalid": RecoveryAction.ABORT,
    "unknown_property": RecoveryAction.ABORT,
}

_REASON: dict[RecoveryAction, str] = {
    RecoveryAction.REPLAN: "constraint violated — ask the Planner for a corrective subgraph",
    RecoveryAction.RETRY: "internal inconsistency — re-run the producer unchanged",
    RecoveryAction.ABORT: "unrecoverable — surface the failure",
    RecoveryAction.ACCEPT: "verdict passed — nothing to recover",
}


def classify(verdict: CriticVerdict) -> RecoveryDecision:
    if verdict.passed:
        action = RecoveryAction.ACCEPT
    else:
        action = _POLICY.get(verdict.kind, RecoveryAction.ABORT)
    return RecoveryDecision(action=action, reason=_REASON[action])
