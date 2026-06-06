"""dagent — a DAG-based agent.

A Planner emits a typed graph of skill invocations; an Executor runs that graph
(topologically, fanning out independent nodes concurrently); a Critic can sit
between a flagged producer and its successor and gate the result; a recovery
classifier decides what to do when the Critic fails.

Skills are *data*: a YAML catalogue entry plus a prompt file. Adding a skill is a
YAML edit and a prompt file — it never requires touching the Executor.

No agent frameworks. Every cross-layer boundary is a typed Pydantic v2 contract.
Every model call routes through a single Gateway; a deterministic mock gateway
lets the whole system run — and produce real logs — with no API key.
"""

__all__ = ["__version__"]
__version__ = "1.0.0"
