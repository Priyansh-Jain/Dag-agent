"""The skill catalogue — skills are *data*, not code.

A skill is one entry in ``agent_config.yaml`` plus a prompt file. Each entry
declares a generic ``kind`` that tells the Executor *which mechanism* runs the
node:

    llm      — a model call: prompt + resolved inputs -> text/structured output
    coder    — a model call that emits Python, run by the SandboxExecutor
    critic   — a verification mechanism spliced between a producer and successor
    meta     — the Planner itself (produces the graph; never run as a node)

Adding a new skill of an existing kind is a YAML edit and a prompt file. The
Executor dispatches purely on ``kind`` and never names an individual skill, so a
new skill needs no Executor change. ``KNOWN_KINDS`` is the closed set of
mechanisms; introducing a genuinely new mechanism (a new kind) is the only thing
that may touch the Executor — and that is reportable, by design.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import yaml
from pydantic import BaseModel, Field

# The closed set of generic mechanisms the Executor knows how to run.
# A new *skill* reuses one of these. A new *kind* is a new mechanism.
KNOWN_KINDS = frozenset({"llm", "coder", "critic", "meta"})


class SkillSpec(BaseModel):
    name: str
    kind: str
    description: str
    prompt: str = Field(..., description="Path to the prompt file, relative to repo root.")
    prompt_text: str = ""

    def model_post_init(self, __ctx) -> None:  # noqa: D401
        if self.kind not in KNOWN_KINDS:
            raise ValueError(
                f"skill {self.name!r} declares unknown kind {self.kind!r}; "
                f"known mechanisms are {sorted(KNOWN_KINDS)}. A new kind is a "
                f"new Executor mechanism — that is reportable."
            )


class Limits(BaseModel):
    max_nodes: int = 24
    max_recoveries: int = 2
    # A global per-LLM-call simulated latency (seconds) used by the mock so the
    # parallel-fan-out proof has real wall-clock to measure.
    sim_latency_s: float = 0.25


class Catalogue(BaseModel):
    skills: dict[str, SkillSpec]
    limits: Limits = Field(default_factory=Limits)

    def get(self, name: str) -> SkillSpec:
        if name not in self.skills:
            raise KeyError(
                f"unknown skill {name!r}; catalogue has {sorted(self.skills)}"
            )
        return self.skills[name]

    def kind_of(self, name: str) -> str:
        return self.get(name).kind

    def planner_card(self) -> str:
        """The skill menu shown to the Planner — name + one-line description.

        This is the *only* place the Planner learns what skills exist; it never
        sees skill internals. Mirrors the 'Decision learns tools from their
        docstrings' discipline.
        """
        lines = []
        for spec in self.skills.values():
            if spec.kind == "meta":
                continue  # the Planner does not schedule itself
            lines.append(f"- {spec.name} ({spec.kind}): {spec.description}")
        return "\n".join(lines)


def load_catalogue(config_path: str | Path) -> Catalogue:
    """Load ``agent_config.yaml`` and inline each skill's prompt file."""
    config_path = Path(config_path)
    root = config_path.parent
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))

    skills: dict[str, SkillSpec] = {}
    for entry in raw.get("skills", []):
        prompt_rel = entry["prompt"]
        prompt_text = (root / prompt_rel).read_text(encoding="utf-8")
        spec = SkillSpec(
            name=entry["name"],
            kind=entry["kind"],
            description=entry["description"],
            prompt=prompt_rel,
            prompt_text=prompt_text,
        )
        if spec.name in skills:
            raise ValueError(f"duplicate skill name in catalogue: {spec.name}")
        skills[spec.name] = spec

    limits = Limits(**(raw.get("limits") or {}))
    return Catalogue(skills=skills, limits=limits)


def default_config_path() -> Path:
    """``agent_config.yaml`` lives at the project root, next to ``prompts/``."""
    return Path(__file__).resolve().parents[1] / "agent_config.yaml"
