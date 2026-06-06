#!/usr/bin/env python
"""Run the whole assignment as a proof suite.

For every query it: plans, executes, writes a transcript + JSONL trace under
``dag-agent/logs/``, and checks the named iteration/wall-clock bounds plus the
per-part assertions (parallel layer = max not sum; Critic pass vs fail; recovery
spliced; coder ran; new skill used). Prints a table and exits non-zero if any
check fails.

    uv run python dag-agent/scripts/run_suite.py            # all
    uv run python dag-agent/scripts/run_suite.py parallel   # a subset
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dagent.agent import run_query, write_logs  # noqa: E402
from dagent.skills import default_config_path, load_catalogue  # noqa: E402

ORDER = ["hello", "A", "I", "J", "K",
         "parallel", "critic_pass", "critic_fail", "coder", "translate"]
LOG_DIR = ROOT / "logs"


def _check(label: str, bound: dict, snapshot: dict, report) -> list[str]:
    """Return a list of failure strings (empty == pass)."""
    fails: list[str] = []
    if report.iterations > bound["iterations_max"]:
        fails.append(f"iterations {report.iterations} > {bound['iterations_max']}")
    if report.total_ms > bound["wall_ms_max"]:
        fails.append(f"wall {report.total_ms}ms > {bound['wall_ms_max']}ms")
    if report.status != bound.get("expect_status", "ok"):
        fails.append(f"status {report.status} != {bound.get('expect_status','ok')}")

    if "assert_parallel" in bound:
        minb = bound["assert_parallel"]["min_branches"]
        waves = [w for w in report.waves if len(w.node_ids) >= minb]
        if not waves:
            fails.append(f"no parallel wave with >= {minb} branches")
        else:
            w = waves[0]
            if not (w.wall_ms < 0.7 * w.sum_node_ms):
                fails.append(f"layer not parallel: wall {w.wall_ms} !< "
                             f"0.7*sum {round(0.7*w.sum_node_ms,1)}")
            if not (w.wall_ms <= 1.3 * w.max_node_ms):
                fails.append(f"layer wall {w.wall_ms} >> max branch {w.max_node_ms}")

    if "expect_critic" in bound:
        if not report.critics:
            fails.append("expected a Critic verdict, found none")
        else:
            any_fail = any(not c.verdict.passed for c in report.critics)
            if bound["expect_critic"] == "pass" and any_fail:
                fails.append("expected Critic pass but a verdict failed")
            if bound["expect_critic"] == "fail" and not any_fail:
                fails.append("expected a Critic failure but all passed")

    if "expect_recovery" in bound:
        replans = [r for r in report.recoveries if r.action == "replan"]
        if bound["expect_recovery"] and not replans:
            fails.append("expected a recovery (replan) but none occurred")
        if not bound["expect_recovery"] and replans:
            fails.append("unexpected recovery occurred")

    if bound.get("expect_coder") and not any(
            nr.aux.get("code") for nr in report.node_results):
        fails.append("expected a coder node (emitted Python) but found none")

    if "expect_skill" in bound and not any(
            nr.skill == bound["expect_skill"] for nr in report.node_results):
        fails.append(f"expected skill {bound['expect_skill']!r} but it was not used")
    return fails


def main(argv: list[str]) -> int:
    catalogue = load_catalogue(default_config_path())
    suite = json.loads((ROOT / "queries" / "suite.json").read_text())
    wanted = argv or ORDER

    rows = []
    all_ok = True
    for label in wanted:
        bound = suite["queries"][label]
        query = (ROOT / bound["file"]).read_text(encoding="utf-8").strip()
        snapshot, report = run_query(query, catalogue=catalogue)
        write_logs(label, snapshot, report, LOG_DIR, bound)
        fails = _check(label, bound, snapshot, report)
        ok = not fails
        all_ok = all_ok and ok
        rows.append((label, report.iterations, bound["iterations_max"],
                     report.total_ms, bound["wall_ms_max"], report.status,
                     "PASS" if ok else "FAIL", "; ".join(fails)))

    # summary table
    lines = []
    lines.append("dagent proof suite")
    lines.append("=" * 92)
    lines.append(f"{'query':<13}{'iters':>6}/{'max':<5}{'wall_ms':>10}/{'max':<7}"
                 f"{'status':>9}{'result':>8}  notes")
    lines.append("-" * 92)
    for (label, it, itmax, wall, wallmax, status, result, notes) in rows:
        lines.append(f"{label:<13}{it:>6}/{itmax:<5}{wall:>10}/{wallmax:<7}"
                     f"{status:>9}{result:>8}  {notes}")
    lines.append("-" * 92)
    base = suite["base_queries"]
    base_ok = all(r[6] == "PASS" for r in rows if r[0] in base)
    lines.append(f"BASE QUERIES (hello, A, I, J, K): "
                 f"{'PASS ✓' if base_ok else 'FAIL ✗'}")
    lines.append(f"OVERALL: {'PASS ✓' if all_ok else 'FAIL ✗'}  "
                 f"({sum(1 for r in rows if r[6]=='PASS')}/{len(rows)})")
    summary = "\n".join(lines)
    print(summary)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    (LOG_DIR / "SUMMARY.txt").write_text(summary + "\n", encoding="utf-8")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
