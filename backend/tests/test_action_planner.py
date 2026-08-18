"""Unit tests for the Action Planner (app/agents/action_planner.py) --
`run_action_planning` called directly, not through the graph. Real
Postgres (never mocked); `MockProvider` for the LLM boundary only.
"""

import uuid

import pytest
from sqlalchemy.orm import Session

from app.agents.action_planner import (
    ESCALATE_DESCRIPTION,
    ActionPlanContent,
    run_action_planning,
)
from app.agents.rca import RCAHypothesis
from app.agents.verification import VerificationResult, VerificationStatus
from app.db.models import AgentName, ExecutionStatus, RiskLevel
from app.llm import LLMMalformedResponseError, LLMProviderUnavailableError, MockProvider
from app.repositories.action_repository import ActionRepository
from app.repositories.agent_execution_repository import AgentExecutionRepository
from app.repositories.incident_repository import IncidentRepository


def _setup(db_session: Session):
    incident = IncidentRepository(db_session).create(
        title="t", raw_trigger={"service": "candidate-search-service"}
    )
    return incident.id, AgentExecutionRepository(db_session), ActionRepository(db_session)


def _hypothesis(**overrides: object) -> RCAHypothesis:
    defaults = dict(
        hypothesis_id=uuid.uuid4(),
        description="the N+1 query deployment caused the DB connection saturation",
        confidence=0.9,
        reasoning_summary="query volume amplified 24x immediately after the deployment",
        assumptions=[],
        supporting_evidence_ids=[uuid.uuid4()],
        contradicting_evidence_ids=[],
    )
    defaults.update(overrides)
    return RCAHypothesis(**defaults)


def _confirmed_verification(**overrides: object) -> VerificationResult:
    defaults = dict(
        hypothesis_id=uuid.uuid4(),
        status=VerificationStatus.CONFIRMED,
        confirmed=True,
        unresolved=False,
        confidence=0.85,
        supporting_evidence_ids=[uuid.uuid4()],
        contradicting_evidence_ids=[],
        observation_ids=[uuid.uuid4()],
        reasoning_summary="query volume amplification and connection saturation both confirmed after deployment",
        unresolved_questions=[],
        summary="confirmed",
    )
    defaults.update(overrides)
    return VerificationResult(**defaults)


# --- 1. verified hypothesis -> action ---------------------------------------


def test_confirmed_verification_produces_a_real_recommended_action(db_session: Session) -> None:
    incident_id, agent_executions, actions = _setup(db_session)
    hypothesis = _hypothesis()
    verification = _confirmed_verification(hypothesis_id=hypothesis.hypothesis_id)
    canned = ActionPlanContent(
        action="roll back the candidate-search-service deployment that introduced the N+1 query",
        rationale="the confirmed hypothesis and verification both point to this specific deployment",
        risk_level=RiskLevel.MEDIUM,
        expected_impact="query volume and DB connection utilization return to baseline",
        rollback_plan="if the rollback itself causes issues, redeploy the reverted version forward again",
        confidence=0.8,
    )

    outcome = run_action_planning(
        incident_id=incident_id,
        hypothesis=hypothesis,
        verification_result=verification,
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        actions=actions,
    )

    assert outcome.result.action == canned.action  # not hard-coded/rewritten by app code
    assert outcome.result.risk_level is RiskLevel.MEDIUM
    execution = agent_executions.get(outcome.execution_id)
    assert execution.status is ExecutionStatus.SUCCEEDED
    assert execution.agent_name is AgentName.ACTION_PLANNING


def test_recommendation_is_derived_from_evidence_not_hard_coded(db_session: Session) -> None:
    # a completely different (non-N+1) confirmed hypothesis must be able to
    # produce a completely different recommended action -- proving nothing
    # in run_action_planning special-cases "N+1"/"rollback" text
    incident_id, agent_executions, actions = _setup(db_session)
    hypothesis = _hypothesis(
        description="a third-party payment API latency spike caused the timeout errors",
        reasoning_summary="external API p99 latency rose from 200ms to 4s during the incident window",
    )
    verification = _confirmed_verification(hypothesis_id=hypothesis.hypothesis_id)
    canned = ActionPlanContent(
        action="enable the circuit breaker for the payment API integration and fail over to the cached quote path",
        rationale="the external dependency, not our own deployment, was confirmed as the cause",
        risk_level=RiskLevel.LOW,
        expected_impact="timeout errors stop without touching our own deployment",
        rollback_plan="disable the circuit breaker if failover introduces stale-quote issues",
        confidence=0.75,
    )

    outcome = run_action_planning(
        incident_id=incident_id,
        hypothesis=hypothesis,
        verification_result=verification,
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        actions=actions,
    )

    assert "circuit breaker" in outcome.result.action
    assert "rollback" not in outcome.result.action.lower()


# --- 2. unverified hypothesis -> safe/blocked recommendation ---------------


def test_rejected_verification_escalates_without_calling_the_model(db_session: Session) -> None:
    incident_id, agent_executions, actions = _setup(db_session)
    hypothesis = _hypothesis()
    verification = _confirmed_verification(
        hypothesis_id=hypothesis.hypothesis_id, status=VerificationStatus.REJECTED, confirmed=False
    )
    # a provider that would fail loudly if ever called -- proves the
    # escalate path genuinely never calls generate_structured
    llm = MockProvider(next_error=LLMProviderUnavailableError("must not be called"))

    outcome = run_action_planning(
        incident_id=incident_id,
        hypothesis=hypothesis,
        verification_result=verification,
        llm=llm,
        agent_executions=agent_executions,
        actions=actions,
    )

    assert outcome.result.action == ESCALATE_DESCRIPTION
    assert outcome.result.risk_level is RiskLevel.SAFE
    assert outcome.result.requires_human_approval is False
    assert outcome.result.confidence == 0.0
    execution = agent_executions.get(outcome.execution_id)
    assert execution.status is ExecutionStatus.SUCCEEDED
    tool_names = [tc.tool_name for tc in execution.tool_calls]
    assert "llm.generate_structured" not in tool_names


def test_inconclusive_verification_escalates_without_calling_the_model(db_session: Session) -> None:
    incident_id, agent_executions, actions = _setup(db_session)
    hypothesis = _hypothesis()
    verification = _confirmed_verification(
        hypothesis_id=hypothesis.hypothesis_id,
        status=VerificationStatus.INCONCLUSIVE,
        confirmed=False,
        unresolved=True,
    )
    llm = MockProvider(next_error=LLMProviderUnavailableError("must not be called"))

    outcome = run_action_planning(
        incident_id=incident_id,
        hypothesis=hypothesis,
        verification_result=verification,
        llm=llm,
        agent_executions=agent_executions,
        actions=actions,
    )

    assert outcome.result.action == ESCALATE_DESCRIPTION
    assert outcome.result.requires_human_approval is False
    assert "did not confirm" in outcome.result.rationale


def test_no_viable_hypothesis_at_all_still_escalates_safely(db_session: Session) -> None:
    # verification_result.hypothesis_id is None (verification's own
    # "no viable hypothesis" case) -- action planning must handle a None
    # hypothesis gracefully, never crash or invent one
    incident_id, agent_executions, actions = _setup(db_session)
    verification = VerificationResult(
        hypothesis_id=None,
        status=VerificationStatus.INCONCLUSIVE,
        confirmed=False,
        unresolved=True,
        confidence=0.0,
        reasoning_summary="no viable hypothesis was available to verify",
        summary="no viable hypothesis was available to verify",
    )

    outcome = run_action_planning(
        incident_id=incident_id,
        hypothesis=None,
        verification_result=verification,
        llm=MockProvider(next_error=LLMProviderUnavailableError("must not be called")),
        agent_executions=agent_executions,
        actions=actions,
    )

    assert outcome.result.action == ESCALATE_DESCRIPTION


# --- 3. risk classification / 4. high-risk approval requirement -----------


@pytest.mark.parametrize(
    ("risk_level", "expected_requires_approval"),
    [
        (RiskLevel.SAFE, False),
        (RiskLevel.LOW, True),
        (RiskLevel.MEDIUM, True),
        (RiskLevel.HIGH, True),
    ],
)
def test_requires_human_approval_is_derived_deterministically_from_risk(
    db_session: Session, risk_level: RiskLevel, expected_requires_approval: bool
) -> None:
    incident_id, agent_executions, actions = _setup(db_session)
    hypothesis = _hypothesis()
    verification = _confirmed_verification(hypothesis_id=hypothesis.hypothesis_id)
    canned = ActionPlanContent(
        action="a",
        rationale="r",
        risk_level=risk_level,
        expected_impact="i",
        rollback_plan="p",
        confidence=0.5,
    )

    outcome = run_action_planning(
        incident_id=incident_id,
        hypothesis=hypothesis,
        verification_result=verification,
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        actions=actions,
    )

    assert outcome.result.requires_human_approval is expected_requires_approval


def test_high_risk_action_is_persisted_with_approval_required(db_session: Session) -> None:
    incident_id, agent_executions, actions = _setup(db_session)
    hypothesis = _hypothesis()
    verification = _confirmed_verification(hypothesis_id=hypothesis.hypothesis_id)
    canned = ActionPlanContent(
        action="force-restart the production database primary",
        rationale="r",
        risk_level=RiskLevel.HIGH,
        expected_impact="i",
        rollback_plan="p",
        confidence=0.6,
    )

    outcome = run_action_planning(
        incident_id=incident_id,
        hypothesis=hypothesis,
        verification_result=verification,
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        actions=actions,
    )

    action_row = actions.get_action(outcome.result.action_id)
    assert action_row.risk_level is RiskLevel.HIGH
    assert action_row.requires_human_approval is True


def test_action_confidence_cannot_exceed_verifications_own_confidence(db_session: Session) -> None:
    incident_id, agent_executions, actions = _setup(db_session)
    hypothesis = _hypothesis()
    verification = _confirmed_verification(hypothesis_id=hypothesis.hypothesis_id, confidence=0.4)
    canned = ActionPlanContent(
        action="a", rationale="r", risk_level=RiskLevel.LOW, expected_impact="i", rollback_plan="p", confidence=0.99
    )

    outcome = run_action_planning(
        incident_id=incident_id,
        hypothesis=hypothesis,
        verification_result=verification,
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        actions=actions,
    )

    assert outcome.result.confidence == 0.4


# --- 5/6. failure handling ---------------------------------------------


def test_provider_failure_marks_execution_failed_and_raises(db_session: Session) -> None:
    incident_id, agent_executions, actions = _setup(db_session)
    hypothesis = _hypothesis()
    verification = _confirmed_verification(hypothesis_id=hypothesis.hypothesis_id)
    llm = MockProvider(next_error=LLMProviderUnavailableError("gemini is down"))

    with pytest.raises(LLMProviderUnavailableError):
        run_action_planning(
            incident_id=incident_id,
            hypothesis=hypothesis,
            verification_result=verification,
            llm=llm,
            agent_executions=agent_executions,
            actions=actions,
        )

    executions = agent_executions.list_for_incident(incident_id)
    execution = next(e for e in executions if e.agent_name is AgentName.ACTION_PLANNING)
    assert execution.status is ExecutionStatus.FAILED
    assert actions.list_actions_for_incident(incident_id) == []


def test_malformed_structured_response_marks_execution_failed_and_raises(db_session: Session) -> None:
    incident_id, agent_executions, actions = _setup(db_session)
    hypothesis = _hypothesis()
    verification = _confirmed_verification(hypothesis_id=hypothesis.hypothesis_id)
    llm = MockProvider(next_error=LLMMalformedResponseError("response did not match schema"))

    with pytest.raises(LLMMalformedResponseError):
        run_action_planning(
            incident_id=incident_id,
            hypothesis=hypothesis,
            verification_result=verification,
            llm=llm,
            agent_executions=agent_executions,
            actions=actions,
        )

    executions = agent_executions.list_for_incident(incident_id)
    execution = next(e for e in executions if e.agent_name is AgentName.ACTION_PLANNING)
    assert execution.status is ExecutionStatus.FAILED


# --- 7. persistence -------------------------------------------------------


def test_agent_execution_persists_tool_call_with_model_and_usage(db_session: Session) -> None:
    incident_id, agent_executions, actions = _setup(db_session)
    hypothesis = _hypothesis()
    verification = _confirmed_verification(hypothesis_id=hypothesis.hypothesis_id)
    canned = ActionPlanContent(
        action="a", rationale="r", risk_level=RiskLevel.LOW, expected_impact="i", rollback_plan="p", confidence=0.5
    )

    outcome = run_action_planning(
        incident_id=incident_id,
        hypothesis=hypothesis,
        verification_result=verification,
        llm=MockProvider(next_data=canned, model="mock-gemini-2.0-flash"),
        agent_executions=agent_executions,
        actions=actions,
    )

    execution = agent_executions.get(outcome.execution_id)
    llm_call = next(tc for tc in execution.tool_calls if tc.tool_name == "llm.generate_structured")
    assert llm_call.output["model"] == "mock-gemini-2.0-flash"
    assert llm_call.output["result"]["action"] == "a"


def test_recommended_action_persists_all_required_fields(db_session: Session) -> None:
    incident_id, agent_executions, actions = _setup(db_session)
    hypothesis = _hypothesis()
    verification = _confirmed_verification(hypothesis_id=hypothesis.hypothesis_id)
    canned = ActionPlanContent(
        action="roll back deployment d-123",
        rationale="confirmed root cause",
        risk_level=RiskLevel.MEDIUM,
        expected_impact="latency and error rate return to baseline",
        rollback_plan="redeploy forward if rollback introduces new issues",
        confidence=0.7,
    )

    outcome = run_action_planning(
        incident_id=incident_id,
        hypothesis=hypothesis,
        verification_result=verification,
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        actions=actions,
    )

    action_row = actions.get_action(outcome.result.action_id)
    assert action_row is not None
    assert action_row.incident_id == incident_id
    assert action_row.description == "roll back deployment d-123"
    assert action_row.rationale == "confirmed root cause"
    assert action_row.risk_level is RiskLevel.MEDIUM
    assert action_row.expected_impact == "latency and error rate return to baseline"
    assert action_row.rollback_plan == "redeploy forward if rollback introduces new issues"
    assert action_row.requires_human_approval is True
    assert float(action_row.confidence) == 0.7
