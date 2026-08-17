"""Incident Triage Agent -- the first real (LLM-backed) agent.

Classifies and plans the investigation of a newly reported incident. Does
NOT diagnose it: `TriageResult` has no root-cause field, and the prompt
below explicitly forbids the model from claiming one -- that is Milestone
8's job (Root Cause Analysis), performed only after real evidence exists.

Boundaries (docs/ARCHITECTURE.md §3 implementation notes):
- Only imports `LLMProvider` from `app.llm` -- never a concrete provider
  or the Gemini SDK. `GeminiProvider` in real use, `MockProvider` in
  tests, selected by the caller (app.graph.graph.build_graph), not here.
- Only imports `AgentExecutionRepository` from `app.repositories` -- never
  opens or touches a SQLAlchemy `Session` itself. The caller owns the
  session lifecycle (open/commit/close) and hands this module a
  repository bound to it.
- No LangGraph import here at all -- this module doesn't know a graph
  exists. `app.graph.nodes.make_triage_node` is the adapter between this
  agent and the graph.
"""

import enum
import json
import time
import uuid
from datetime import datetime
from typing import NamedTuple

from pydantic import BaseModel, Field

from app.db.models import AgentName
from app.llm.base import LLMProvider
from app.llm.errors import LLMProviderError
from app.repositories.agent_execution_repository import AgentExecutionRepository

TRIAGE_PROMPT_VERSION = "triage-v1"

TRIAGE_SYSTEM_PROMPT = f"""\
You are the Incident Triage agent for an automated incident-investigation system \
(prompt version: {TRIAGE_PROMPT_VERSION}).

Your job is to classify a newly reported incident and plan its investigation. You do \
NOT diagnose the incident and you must NEVER state or imply a root cause -- that is a \
later stage's job, performed only after real evidence has been gathered by dedicated \
investigation agents.

Rules:
- Base your classification ONLY on the information given below. Do not invent \
  evidence, logs, metrics, or events that were not provided to you.
- Identify the single most likely affected service from the information given. If it \
  is genuinely unclear, say so honestly (e.g. "unknown") rather than guessing.
- Classify severity using only the information given -- do not assume the worst case \
  without justification in your reasoning.
- Propose which areas should be investigated next (for example: logs, metrics, recent \
  deployments) in `investigation_plan`, and why, in `reasoning_summary`.
- Provide a relevant time window for the investigation only if the input supports \
  one; leave the time window fields unset otherwise.
- State your confidence in this triage classification itself -- not in any diagnosis, \
  since you are not making one.
- Return ONLY the requested structured output. No free-form prose outside the \
  provided fields, no root cause, no remediation suggestions.
"""


def build_triage_prompt(raw_trigger: dict) -> str:
    payload = json.dumps(raw_trigger, indent=2, default=str, sort_keys=True) if raw_trigger else "{}"
    return (
        "Incident trigger information -- this is everything currently known about "
        "the incident; treat it as the complete set of facts available:\n\n"
        f"{payload}"
    )


class Severity(str, enum.Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class TriageResult(BaseModel):
    """The Triage Agent's structured output: classification and
    investigation planning only. Deliberately has no root-cause field --
    see the module docstring."""

    severity: Severity
    affected_service: str
    summary: str
    suspected_impact: str
    investigation_plan: list[str]
    time_window_start: datetime | None = None
    time_window_end: datetime | None = None
    confidence: float = Field(ge=0.0, le=1.0)
    reasoning_summary: str


class TriageInputError(ValueError):
    """Raised when there is nothing usable to triage (empty raw_trigger)."""


class TriageOutcome(NamedTuple):
    execution_id: uuid.UUID
    result: TriageResult


def run_triage(
    *,
    incident_id: uuid.UUID,
    raw_trigger: dict,
    llm: LLMProvider,
    agent_executions: AgentExecutionRepository,
) -> TriageOutcome:
    """Run triage for one incident and persist the AgentExecution record.

    Raises (after recording the execution as FAILED, if it was created):
    - TriageInputError if `raw_trigger` is empty.
    - LLMProviderError (or a subtype from app.llm.errors) on any provider
      failure, including a malformed structured response.

    Any other exception (e.g. a persistence failure while creating the
    execution row itself, such as `incident_id` not referencing a real
    Incident) is not caught here -- there is no execution row to update
    in that case. The caller (app.graph.nodes.make_triage_node) is the
    documented outer safety net for that.
    """
    execution = agent_executions.create_execution(incident_id=incident_id, agent_name=AgentName.TRIAGE)

    try:
        if not raw_trigger:
            raise TriageInputError("raw_trigger is empty -- nothing to triage")

        prompt = build_triage_prompt(raw_trigger)
        started = time.monotonic()
        response = llm.generate_structured(prompt, TriageResult, system_prompt=TRIAGE_SYSTEM_PROMPT)
        duration_ms = int((time.monotonic() - started) * 1000)
    except (LLMProviderError, TriageInputError) as exc:
        agent_executions.mark_failed(execution.id, error_message=str(exc))
        raise

    agent_executions.add_tool_call(
        agent_execution_id=execution.id,
        tool_name="llm.generate_structured",
        input={"prompt_version": TRIAGE_PROMPT_VERSION, "raw_trigger": raw_trigger},
        output={
            "result": response.data.model_dump(mode="json"),
            "model": response.model,
            "usage": response.usage.model_dump() if response.usage else None,
        },
        duration_ms=duration_ms,
    )
    agent_executions.mark_succeeded(execution.id)

    return TriageOutcome(execution_id=execution.id, result=response.data)
