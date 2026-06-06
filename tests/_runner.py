"""Minimal test runner so the suite needs no pytest.

Each test file calls ``run(globals())`` from its ``__main__`` guard; this finds
every ``test_*`` callable, runs it, prints a line per test, and returns an exit
code. The files are also valid pytest modules if pytest is ever added.
"""
from __future__ import annotations

import sys
import traceback


def run(ns: dict) -> int:
    tests = sorted((n, f) for n, f in ns.items()
                   if n.startswith("test_") and callable(f))
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"  PASS  {name}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"  FAIL  {name}: {exc}")
            traceback.print_exc()
    total = len(tests)
    print(f"\n{total - failed}/{total} passed")
    return 1 if failed else 0


def main(ns: dict) -> None:
    sys.exit(run(ns))
