"""Shared structured output for the three investigation agents (Logs,
Metrics, Deployment) -- their findings are structurally identical
(a summary, confidence, cited evidence, reasoning), only the evidence
they interpret and the prompt content differ, so one schema is shared
rather than three incompatible ones.

Deliberately no `root_cause` field anywhere here: investigation agents
interpret evidence, they never diagnose. Root cause synthesis across all
three agents' findings is Milestone 8 (Root Cause Analysis).
"""

import uuid
from typing import Literal, NamedTuple

from pydantic import BaseModel, Field

InvestigationSource = Literal["logs", "metrics", "deployment"]


class FindingContent(BaseModel):
    """What the LLM actually generates via `LLMProvider.generate_structured`.

    `source` is deliberately NOT here -- it's the agent's own known
    identity (which agent is calling), a deterministic fact the code
    already has, not something to ask the model to self-report (see
    CLAUDE.md §5, "deterministic code over LLM reasoning"). `evidence_refs`
    are citation labels (e.g. "E1", "E3") from the evidence list shown in
    the prompt -- validated against real evidence before persistence, a
    label the model invents that doesn't match anything shown to it is
    silently dropped, never trusted blindly (see each agent module's
    `run_*_investigation`).
    """

    summary: str
    confidence: float = Field(ge=0.0, le=1.0)
    evidence_refs: list[str] = Field(default_factory=list)
    reasoning_summary: str


class Finding(FindingContent):
    """The full finding as stored in graph state: `FindingContent` plus
    the agent's own known source, filled in deterministically by the
    agent after the LLM call returns."""

    source: InvestigationSource


class InvestigationOutcome(NamedTuple):
    execution_id: uuid.UUID
    finding_id: uuid.UUID
    finding: Finding
    evidence_ids: list[uuid.UUID]
