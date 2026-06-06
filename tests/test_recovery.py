"""Unit tests for the recovery classifier.

This is the test the assignment singles out: the recovery classifier must keep
passing these after any change elsewhere in the agent. The classifier is a pure
function from a Critic verdict to an action, so these are fast and exhaustive
over the policy.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dagent.recovery import classify  # noqa: E402
from dagent.schemas import CriticVerdict, RecoveryAction  # noqa: E402


def _v(kind: str, passed: bool = False) -> CriticVerdict:
    return CriticVerdict(passed=passed, property="budget_fit", kind=kind)


def test_budget_exceeded_replans():
    assert classify(_v("budget_exceeded")).action is RecoveryAction.REPLAN


def test_inconsistent_total_retries():
    assert classify(_v("inconsistent_total")).action is RecoveryAction.RETRY


def test_schema_invalid_aborts():
    assert classify(_v("schema_invalid")).action is RecoveryAction.ABORT


def test_unknown_property_aborts():
    assert classify(_v("unknown_property")).action is RecoveryAction.ABORT


def test_passed_verdict_accepts():
    assert classify(_v("ok", passed=True)).action is RecoveryAction.ACCEPT


def test_unrecognised_kind_fails_closed_to_abort():
    # An unknown failure kind must never loop — it aborts.
    assert classify(_v("something_new_and_unmapped")).action is RecoveryAction.ABORT


def test_every_action_has_a_reason():
    for kind in ("budget_exceeded", "inconsistent_total", "schema_invalid",
                 "unknown_property", "ok", "mystery"):
        d = classify(_v(kind, passed=(kind == "ok")))
        assert d.reason and isinstance(d.reason, str)


if __name__ == "__main__":
    from _runner import main
    main(globals())
