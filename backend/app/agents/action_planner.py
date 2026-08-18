"""Action Planner -- Milestone 11.

CLAUDE.md §4 designates the Action Planner "a deterministic service, not an
LLM agent, unless a specific, documented reason emerges to change that."
This milestone is that documented reason (explicit user instruction; see
docs/DECISIONS.md ADR-026): the planner uses `LLMProvider` to reason about
*which* remediation to recommend and how risky it is, but every safety
decision remains deterministic, application-owned code -- the model never
decides whether an action requires human approval, never decides its own
confidence is trustworthy, and is never even called at all unless
verification actually confirmed a hypothesis.

Core principle: RCA proposes, Verification tests, this agent only ever
*recommends* -- it has no ability to execute anything (no rollback tool,
no deployment API exists anywhere in this codebase), and its prompt
explicitly forbids the model from claiming otherwise.

Boundaries (same layering as every other agent -- see
app.agents.triage's module docstring):
- Only imports `LLMProvider` from `app.llm` -- never a concrete provider
  or the Gemini SDK.
- Only imports repositories from `app.repositories` -- never opens or
  touches a SQLAlchemy `Session` itself.
- No LangGraph/`app.graph` import here -- `app.graph.nodes.make_action_planning_node`
  is the adapter between this agent and the graph.
- Takes the already-produced `RCAHypothesis`/`VerificationResult` objects
  directly (like every downstream agent takes its predecessor's typed
  output) -- never re-reads Evidence/Finding rows itself; verification's
  own `reasoning_summary` is the evidentiary basis for remediation, not a
  fresh evidence package.
"""

import time
import uuid
from typing import NamedTuple

from pydantic import BaseModel, Field

from app.agents.rca import RCAHypothesis
from app.agents.verification import VerificationResult, VerificationStatus
from app.db.models import AgentName, RiskLevel
from app.llm.base import LLMProvider
from app.llm.errors import LLMProviderError
from app.repositories.action_repository import ActionRepository
from app.repositories.agent_execution_repository import AgentExecutionRepository

ACTION_PLANNER_PROMPT_VERSION = "action-planner-v1"

ESCALATE_DESCRIPTION = "escalate to on-call engineer for manual investigation"

ACTION_PLANNER_SYSTEM_PROMPT = f"""\
You are the Action Planner for an automated incident-investigation system \
(prompt version: {ACTION_PLANNER_PROMPT_VERSION}).

You are given a root-cause hypothesis that has already been independently CONFIRMED \
by a separate verification stage, along with the reasoning that confirmed it. Your \
job is to recommend ONE concrete remediation action for a human to review -- you do \
not execute it, and nothing in this system executes it automatically. A human must \
separately approve any action before it is ever carried out.

Rules:
- Base your recommendation only on the confirmed hypothesis and verification \
  reasoning given below. Do not invent facts about the incident that are not \
  supported by what you were given.
- Recommend a specific, concrete action derived from what the evidence actually \
  showed (for example, if a specific deployment was confirmed as the cause, \
  recommending rolling back that specific deployment is appropriate) -- do not give \
  a generic or vague answer, and do not recommend something unrelated to the \
  confirmed cause.
- Classify the risk of the action you recommend (SAFE / LOW / MEDIUM / HIGH) \
  honestly. A production change is not SAFE merely because it reverses a known bad \
  change -- consider what could go wrong with the remediation itself.
- State the expected impact if the action is taken, and a rollback plan *for the \
  recommended action itself* (what to do if this action doesn't help or makes \
  things worse).
- State your own confidence in this specific recommendation.
- Do NOT claim you have performed, are performing, or will automatically perform \
  this action -- you are recommending one action for a human to decide on, nothing \
  more.
- Return ONLY the requested structured output.
"""


class ActionPlanContent(BaseModel):
    """What the LLM actually generates. No `requires_human_approval` field --
    that is derived deterministically from `risk_level` by application code
    (see run_action_planning), never asked of or trusted from the model."""

    action: str
    rationale: str
    risk_level: RiskLevel
    expected_impact: str
    rollback_plan: str
    confidence: float = Field(ge=0.0, le=1.0)


class RecommendedActionResult(BaseModel):
    """The full, persisted-ready result -- what `IncidentState.recommended_actions`
    holds. `requires_human_approval` and the final `confidence` are both
    computed deterministically, never taken directly from the model."""

    action_id: uuid.UUID
    action: str
    rationale: str
    risk_level: RiskLevel
    expected_impact: str
    rollback_plan: str
    requires_human_approval: bool
    confidence: float


class ActionPlanOutcome(NamedTuple):
    execution_id: uuid.UUID
    result: RecommendedActionResult


def build_action_plan_prompt(hypothesis: RCAHypothesis | None, verification_result: VerificationResult) -> str:
    hypothesis_text = hypothesis.description if hypothesis else "(hypothesis details unavailable)"
    hypothesis_reasoning = hypothesis.reasoning_summary if hypothesis else "(unavailable)"
    return (
        f"Confirmed hypothesis: {hypothesis_text}\n"
        f"RCA's own reasoning for this hypothesis (context, not proof on its own): "
        f"{hypothesis_reasoning}\n\n"
        f"Verification status: {verification_result.status.value} "
        f"(verification confidence {verification_result.confidence:.2f})\n"
        f"Verification's reasoning: {verification_result.reasoning_summary}\n"
    )


def _escalate_without_calling_the_model(
    *,
    incident_id: uuid.UUID,
    verification_result: VerificationResult,
    agent_executions: AgentExecutionRepository,
    actions: ActionRepository,
    execution_id: uuid.UUID,
) -> RecommendedActionResult:
    """Verification did not confirm a hypothesis -- deterministically
    escalate rather than asking the model to invent a remediation for a
    cause that was never established. No LLM call happens on this path at
    all: "unverified hypotheses cannot produce a confident remediation
    recommendation" and "failed verification cannot produce a successful
    remediation state" are enforced structurally, not by hoping the model
    declines to guess."""
    agent_executions.add_tool_call(
        agent_execution_id=execution_id,
        tool_name="action_planner.select_strategy",
        input={"verification_status": verification_result.status.value},
        output={"strategy": "escalate", "reason": "verification did not confirm a hypothesis"},
    )
    rationale = (
        f"Verification did not confirm a root cause (status={verification_result.status.value}); "
        "no automated remediation can be safely recommended."
    )
    expected_impact = "No automated change is made; a human investigates and decides directly."
    rollback_plan = "Not applicable -- no remediation action is taken."

    action_row = actions.create_action(
        incident_id=incident_id,
        description=ESCALATE_DESCRIPTION,
        risk_level=RiskLevel.SAFE,
        rationale=rationale,
        expected_impact=expected_impact,
        rollback_plan=rollback_plan,
        requires_human_approval=False,
        confidence=0.0,
    )
    return RecommendedActionResult(
        action_id=action_row.id,
        action=ESCALATE_DESCRIPTION,
        rationale=rationale,
        risk_level=RiskLevel.SAFE,
        expected_impact=expected_impact,
        rollback_plan=rollback_plan,
        requires_human_approval=False,
        confidence=0.0,
    )


def run_action_planning(
    *,
    incident_id: uuid.UUID,
    hypothesis: RCAHypothesis | None,
    verification_result: VerificationResult,
    llm: LLMProvider,
    agent_executions: AgentExecutionRepository,
    actions: ActionRepository,
) -> ActionPlanOutcome:
    """Run one action-planning pass for one incident and persist the
    AgentExecution and RecommendedAction record.

    Raises (after recording the execution as FAILED):
    - LLMProviderError (or a subtype from app.llm.errors) on any provider
      failure, including a malformed structured response. Only possible on
      the CONFIRMED path -- the escalate path never calls the LLM.

    Any other exception (e.g. a persistence failure while creating the
    execution row itself) is not caught here -- the caller
    (app.graph.nodes.make_action_planning_node) is the documented outer
    safety net for that, same as every other real agent in this codebase.
    """
    execution = agent_executions.create_execution(incident_id=incident_id, agent_name=AgentName.ACTION_PLANNING)

    if verification_result.status is not VerificationStatus.CONFIRMED:
        try:
            result = _escalate_without_calling_the_model(
                incident_id=incident_id,
                verification_result=verification_result,
                agent_executions=agent_executions,
                actions=actions,
                execution_id=execution.id,
            )
        except Exception as exc:
            agent_executions.mark_failed(execution.id, error_message=str(exc))
            raise
        agent_executions.mark_succeeded(execution.id)
        return ActionPlanOutcome(execution_id=execution.id, result=result)

    try:
        prompt = build_action_plan_prompt(hypothesis, verification_result)
        started = time.monotonic()
        response = llm.generate_structured(prompt, ActionPlanContent, system_prompt=ACTION_PLANNER_SYSTEM_PROMPT)
        duration_ms = int((time.monotonic() - started) * 1000)
    except LLMProviderError as exc:
        agent_executions.mark_failed(execution.id, error_message=str(exc))
        raise

    agent_executions.add_tool_call(
        agent_execution_id=execution.id,
        tool_name="llm.generate_structured",
        input={
            "prompt_version": ACTION_PLANNER_PROMPT_VERSION,
            "hypothesis_id": str(hypothesis.hypothesis_id) if hypothesis else None,
        },
        output={
            "result": response.data.model_dump(mode="json"),
            "model": response.model,
            "usage": response.usage.model_dump() if response.usage else None,
        },
        duration_ms=duration_ms,
    )

    # Deterministic safety rules, applied outside the LLM (CLAUDE.md §5):
    # - a remediation can never be more confident than the verification it
    #   rests on -- "unverified/weakly-verified hypotheses cannot produce a
    #   confident remediation recommendation," enforced even on the
    #   CONFIRMED path where verification's own confidence may still be low.
    confidence = min(response.data.confidence, verification_result.confidence)
    # - approval gating is entirely deterministic, never the model's own
    #   opinion: only a SAFE-risk action can proceed without a human --
    #   matches docs/ROADMAP.md Milestone 12's own design ("gating any
    #   action above SAFE risk"), a strict superset of "high-risk actions
    #   always require approval."
    requires_human_approval = response.data.risk_level is not RiskLevel.SAFE

    action_row = actions.create_action(
        incident_id=incident_id,
        description=response.data.action,
        risk_level=response.data.risk_level,
        rationale=response.data.rationale,
        expected_impact=response.data.expected_impact,
        rollback_plan=response.data.rollback_plan,
        requires_human_approval=requires_human_approval,
        confidence=confidence,
    )
    agent_executions.mark_succeeded(execution.id)

    result = RecommendedActionResult(
        action_id=action_row.id,
        action=response.data.action,
        rationale=response.data.rationale,
        risk_level=response.data.risk_level,
        expected_impact=response.data.expected_impact,
        rollback_plan=response.data.rollback_plan,
        requires_human_approval=requires_human_approval,
        confidence=confidence,
    )
    return ActionPlanOutcome(execution_id=execution.id, result=result)
