#!/usr/bin/env python
"""Run all unit tests (no pytest required).

    uv run python dag-agent/scripts/run_tests.py
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TESTS))

from _runner import run  # noqa: E402


def main() -> int:
    rc = 0
    for path in sorted(TESTS.glob("test_*.py")):
        print(f"\n===== {path.name} =====")
        spec = importlib.util.spec_from_file_location(path.stem, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        rc |= run(vars(mod))
    print(f"\nOVERALL TESTS: {'PASS ✓' if rc == 0 else 'FAIL ✗'}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
