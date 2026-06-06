"""The single model substrate.

Every model-driven step in dagent — the Planner emitting a graph, a `coder`
skill emitting Python, an `llm` skill emitting JSON — routes through one
Gateway. That keeps provider code in exactly one place and lets the whole agent
run offline against a deterministic mock that produces real logs.

The Critic is deliberately *not* on this interface: the Critic verifies a
property by recomputation (see ``critic.py``), so it never asks a model to grade
itself.
"""
from __future__ import annotations

import os
from typing import Protocol, runtime_checkable

from .schemas import CriticVerdict, Graph, NodeResult
from .skills import Catalogue, SkillSpec


@runtime_checkable
class Gateway(Protocol):
    def plan(self, query: str, catalogue: Catalogue) -> Graph: ...

    def recover(
        self,
        query: str,
        catalogue: Catalogue,
        failed: NodeResult,
        verdict: CriticVerdict,
    ) -> Graph: ...

    # Generic per-node mechanisms. The Executor calls exactly one of these per
    # node, chosen by the skill's `kind`.
    def run_llm(self, skill: SkillSpec, inputs: dict, query: str) -> dict: ...

    def run_code(self, skill: SkillSpec, inputs: dict, query: str) -> str: ...


class LiveGatewayUnavailable(RuntimeError):
    pass


class _LiveGateway:
    """Stub for a real provider.

    The wiring point is obvious — each method would build the prompt from
    ``skill.prompt_text`` + ``inputs`` and call the provider in structured mode,
    exactly as ``travel_buddy/llm.py`` does for Gemini. There is no working key
    in this checkout (see the project README), so the live path raises with
    guidance instead of failing deep inside an HTTP call.
    """

    def _unavailable(self, what: str):
        raise LiveGatewayUnavailable(
            f"Live gateway not wired for {what}. Set DAGENT_MOCK=1 (default) to "
            f"run against the deterministic mock, or implement _LiveGateway with "
            f"a real provider + API key."
        )

    def plan(self, query, catalogue):  # noqa: D401
        self._unavailable("plan")

    def recover(self, query, catalogue, failed, verdict):
        self._unavailable("recover")

    def run_llm(self, skill, inputs, query):
        self._unavailable(f"llm skill {skill.name!r}")

    def run_code(self, skill, inputs, query):
        self._unavailable(f"coder skill {skill.name!r}")


_GATEWAY: Gateway | None = None


def _mock_enabled() -> bool:
    # Mock is ON by default so the whole agent runs offline with no key.
    return os.getenv("DAGENT_MOCK", "1") in ("1", "true", "yes", "on")


def get_gateway(sim_latency_s: float = 0.25) -> Gateway:
    global _GATEWAY
    if _GATEWAY is None:
        if _mock_enabled():
            from .mock_gateway import MockGateway

            _GATEWAY = MockGateway(sim_latency_s=sim_latency_s)
        else:
            _GATEWAY = _LiveGateway()
    return _GATEWAY


def set_gateway(gateway: Gateway) -> None:
    """Inject an alternate gateway (tests)."""
    global _GATEWAY
    _GATEWAY = gateway


def reset_gateway() -> None:
    global _GATEWAY
    _GATEWAY = None
