"""CLI: run a single query and print its transcript.

    uv run python -m dagent "Compare Tokyo, Lisbon and Reykjavik ..."
    uv run python -m dagent --file dag-agent/queries/parallel.txt

Mock is on by default (no API key needed). Set DAGENT_MOCK=0 to use the live
gateway (unimplemented stub in this checkout).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .agent import render_transcript, run_query


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="dagent")
    ap.add_argument("query", nargs="?", help="the query text")
    ap.add_argument("--file", "-f", help="read the query from a file")
    args = ap.parse_args(argv)

    if args.file:
        query = Path(args.file).read_text(encoding="utf-8").strip()
    elif args.query:
        query = args.query
    else:
        ap.error("provide a query or --file")
        return 2

    snapshot, report = run_query(query)
    print(render_transcript(snapshot, report))
    return 0 if report.status == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
