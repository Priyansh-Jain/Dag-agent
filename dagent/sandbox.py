"""SandboxExecutor — runs the Python a `coder` skill emits.

Isolation, in order of what actually constrains the child:

* a **separate process** (`python -I`, isolated mode: ignores PYTHONPATH, the
  user site, and `PYTHON*` env vars);
* a **scrubbed environment** (only PATH/SYSTEMROOT are passed through);
* a **temp working directory** (no access to the project tree);
* a **wall-clock timeout** (runaway programs are killed);
* inputs handed in out-of-band as base64'd JSON on argv, so the program reads a
  module-level ``INPUTS`` dict and never has to be string-formatted with data.

The contract the `coder` prompt promises: the program prints exactly one JSON
object as the last line of stdout. The executor parses that line.

This is process-level isolation, not a kernel sandbox — sufficient for running
the agent's own generated code in this assignment, and the boundary is explicit
and in one place.
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from pydantic import BaseModel

_BOOTSTRAP = (
    "import json as _dj, sys as _ds, base64 as _db\n"
    "INPUTS = _dj.loads(_db.b64decode(_ds.argv[1]).decode('utf-8'))\n"
)


class SandboxResult(BaseModel):
    ok: bool
    value: object = None
    stdout: str = ""
    stderr: str = ""
    error: str | None = None
    wall_ms: float = 0.0


class SandboxExecutor:
    def __init__(self, timeout_s: float = 5.0):
        self.timeout_s = timeout_s

    def run(self, code: str, inputs: dict) -> SandboxResult:
        program = _BOOTSTRAP + code
        payload = base64.b64encode(
            json.dumps(inputs, default=str).encode("utf-8")
        ).decode("ascii")

        env = {
            "PATH": os.environ.get("PATH", ""),
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        }
        t0 = time.perf_counter()
        with tempfile.TemporaryDirectory() as tmp:
            prog_path = Path(tmp) / "_dagent_node.py"
            prog_path.write_text(program, encoding="utf-8")
            try:
                proc = subprocess.run(
                    [sys.executable, "-I", str(prog_path), payload],
                    capture_output=True, text=True,
                    timeout=self.timeout_s, cwd=tmp, env=env,
                )
            except subprocess.TimeoutExpired:
                wall = (time.perf_counter() - t0) * 1000
                return SandboxResult(
                    ok=False, error=f"timeout after {self.timeout_s}s", wall_ms=wall
                )

        wall = (time.perf_counter() - t0) * 1000
        if proc.returncode != 0:
            return SandboxResult(
                ok=False, stdout=proc.stdout, stderr=proc.stderr,
                error=f"exit {proc.returncode}: {proc.stderr.strip()[:300]}",
                wall_ms=wall,
            )

        last = ""
        for line in proc.stdout.splitlines():
            if line.strip():
                last = line.strip()
        try:
            value = json.loads(last)
        except json.JSONDecodeError as exc:
            return SandboxResult(
                ok=False, stdout=proc.stdout, stderr=proc.stderr,
                error=f"result line was not JSON: {exc} (last line: {last!r})",
                wall_ms=wall,
            )
        return SandboxResult(
            ok=True, value=value, stdout=proc.stdout, stderr=proc.stderr, wall_ms=wall
        )
