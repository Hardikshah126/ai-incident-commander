"""Unit tests for the Final Report agent (app/agents/report.py) --
`run_report_generation` called directly, not through the graph. Real
Postgres (never mocked); `MockProvider` for the LLM boundary only.
"""

import uuid

import pytest
from sqlalchemy.orm import Session

from app.agents.action_planner import RecommendedActionResult
from app.agents.rca import RCAHypothesis
from app.agents.report import ReportContent, build_structured_summary, run_report_generation
from app.agents.triage import Severity, TriageResult
from app.agents.verification import VerificationResult, VerificationStatus
from app.db.models import AgentName, ApprovalDecision, ExecutionStatus, RiskLevel
from app.llm import LLMMalformedResponseError, LLMProviderUnavailableError, MockProvider
from app.repositories.agent_execution_repository import AgentExecutionRepository
from app.repositories.incident_repository import IncidentRepository
from app.repositories.report_repository import ReportRepository


def _setup(db_session: Session):
    incident = IncidentRepository(db_session).create(
        title="t", raw_trigger={"service": "candidate-search-service"}
    )
    return incident.id, AgentExecutionRepository(db_session), ReportRepository(db_session)


def _triage(**overrides: object) -> TriageResult:
    defaults = dict(
        severity=Severity.HIGH,
        affected_service="candidate-search-service",
        summary="elevated latency and errors",
        suspected_impact="checkout degraded",
        investigation_plan=["logs", "metrics", "deployment"],
        confidence=0.8,
        reasoning_summary="high error rate reported",
    )
    defaults.update(overrides)
    return TriageResult(**defaults)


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
        confidence=0.9,
        supporting_evidence_ids=[uuid.uuid4()],
        contradicting_evidence_ids=[],
        observation_ids=[uuid.uuid4()],
        reasoning_summary="query volume amplification and connection saturation both confirmed",
        unresolved_questions=[],
        summary="confirmed: deployment v1.5.0 caused the incident",
    )
    defaults.update(overrides)
    return VerificationResult(**defaults)


def _default_kwargs(incident_id: uuid.UUID, **overrides: object) -> dict:
    hypothesis = _hypothesis()
    verification = _confirmed_verification(hypothesis_id=hypothesis.hypothesis_id)
    defaults = dict(
        incident_id=incident_id,
        raw_trigger={"service": "candidate-search-service"},
        investigation_failed=False,
        errors=[],
        triage_result=_triage(),
        findings=[],
        hypotheses=[hypothesis],
        overall_confidence=0.9,
        disagreement=False,
        disagreement_reason=None,
        verification_result=verification,
        recommended_action=None,
        approval_decision=ApprovalDecision.APPROVED,
        approval_id=uuid.uuid4(),
        approval_decided_at=None,
        rejection_reason=None,
        evidence_ids=[uuid.uuid4()],
        agent_execution_ids=[uuid.uuid4()],
    )
    defaults.update(overrides)
    return defaults


# --- 1. normal path: real, persisted report -------------------------------


def test_normal_path_produces_a_real_persisted_report(db_session: Session) -> None:
    incident_id, agent_executions, reports = _setup(db_session)
    canned = ReportContent(narrative="Incident narrative grounded in the given facts.")

    outcome = run_report_generation(
        **_default_kwargs(incident_id),
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        reports=reports,
    )

    assert outcome.result.report_id is not None
    assert outcome.result.narrative == canned.narrative
    assert outcome.result.generated_at is not None

    persisted = reports.get_for_incident(incident_id)
    assert persisted is not None
    assert persisted.id == outcome.result.report_id
    assert persisted.narrative == canned.narrative
    assert persisted.structured_summary["incident_id"] == str(incident_id)

    execution = agent_executions.get(outcome.execution_id)
    assert execution.status is ExecutionStatus.SUCCEEDED
    assert execution.agent_name is AgentName.REPORT_GENERATION


# --- 2. structured_summary answers the ten questions, deterministically ----


def test_structured_summary_is_built_independently_of_the_llm(db_session: Session) -> None:
    incident_id, agent_executions, reports = _setup(db_session)
    kwargs = _default_kwargs(incident_id)
    # a wildly different narrative must never change the authoritative record
    canned = ReportContent(narrative="completely different prose, arbitrary wording")

    outcome = run_report_generation(
        **kwargs, llm=MockProvider(next_data=canned), agent_executions=agent_executions, reports=reports
    )

    expected = build_structured_summary(
        incident_id=kwargs["incident_id"],
        raw_trigger=kwargs["raw_trigger"],
        triage_result=kwargs["triage_result"],
        findings=kwargs["findings"],
        hypotheses=kwargs["hypotheses"],
        overall_confidence=kwargs["overall_confidence"],
        disagreement=kwargs["disagreement"],
        disagreement_reason=kwargs["disagreement_reason"],
        verification_result=kwargs["verification_result"],
        recommended_action=kwargs["recommended_action"],
        approval_decision=kwargs["approval_decision"],
        approval_id=kwargs["approval_id"],
        approval_decided_at=kwargs["approval_decided_at"],
        rejection_reason=kwargs["rejection_reason"],
        evidence_ids=kwargs["evidence_ids"],
        agent_execution_ids=kwargs["agent_execution_ids"],
    )
    assert outcome.result.structured_summary == expected
    # sanity: every one of the ten project-brief questions has a home
    assert expected["triage"]["affected_service"] == "candidate-search-service"  # which service
    assert expected["findings"] == []  # evidence (none given this test)
    assert len(expected["hypotheses_considered"]) == 1  # hypotheses considered
    assert expected["hypotheses_considered"][0]["preferred"] is True  # why preferred
    assert expected["verification"]["confidence"] == 0.9  # confidence
    assert expected["verification"]["contradicting_evidence_ids"] == []  # contradicting evidence
    assert expected["approval"]["decision"] == "APPROVED"


def test_only_the_verified_hypothesis_is_marked_preferred(db_session: Session) -> None:
    incident_id, agent_executions, reports = _setup(db_session)
    preferred = _hypothesis(description="preferred hypothesis")
    other = _hypothesis(description="a different, unconfirmed hypothesis")
    verification = _confirmed_verification(hypothesis_id=preferred.hypothesis_id)

    outcome = run_report_generation(
        **_default_kwargs(
            incident_id, hypotheses=[preferred, other], verification_result=verification
        ),
        llm=MockProvider(next_data=ReportContent(narrative="n")),
        agent_executions=agent_executions,
        reports=reports,
    )

    hyps = outcome.result.structured_summary["hypotheses_considered"]
    preferred_flags = {h["description"]: h["preferred"] for h in hyps}
    assert preferred_flags["preferred hypothesis"] is True
    assert preferred_flags["a different, unconfirmed hypothesis"] is False


# --- 3. terminal investigation failure: deterministic, no LLM call ---------


def test_terminal_failure_persists_a_deterministic_report_without_calling_the_model(
    db_session: Session,
) -> None:
    incident_id, agent_executions, reports = _setup(db_session)
    llm = MockProvider(next_error=LLMProviderUnavailableError("must not be called"))

    outcome = run_report_generation(
        **_default_kwargs(
            incident_id,
            investigation_failed=True,
            errors=["logs: forced failure", "metrics: forced failure"],
            triage_result=None,
            hypotheses=[],
            verification_result=None,
            overall_confidence=None,
        ),
        llm=llm,
        agent_executions=agent_executions,
        reports=reports,
    )

    assert "could not proceed" in outcome.result.narrative
    assert str(incident_id) in outcome.result.narrative
    assert outcome.result.report_id is not None

    persisted = reports.get_for_incident(incident_id)
    assert persisted is not None

    execution = agent_executions.get(outcome.execution_id)
    assert execution.status is ExecutionStatus.SUCCEEDED
    tool_names = [tc.tool_name for tc in execution.tool_calls]
    assert tool_names == ["report.terminal_failure"]
    assert "llm.generate_structured" not in tool_names


# --- 4/5. failure handling on the normal path -------------------------------


def test_provider_failure_marks_execution_failed_and_raises(db_session: Session) -> None:
    incident_id, agent_executions, reports = _setup(db_session)
    llm = MockProvider(next_error=LLMProviderUnavailableError("gemini is down"))

    with pytest.raises(LLMProviderUnavailableError):
        run_report_generation(
            **_default_kwargs(incident_id), llm=llm, agent_executions=agent_executions, reports=reports
        )

    executions = agent_executions.list_for_incident(incident_id)
    execution = next(e for e in executions if e.agent_name is AgentName.REPORT_GENERATION)
    assert execution.status is ExecutionStatus.FAILED
    assert reports.get_for_incident(incident_id) is None


def test_malformed_structured_response_marks_execution_failed_and_raises(db_session: Session) -> None:
    incident_id, agent_executions, reports = _setup(db_session)
    llm = MockProvider(next_error=LLMMalformedResponseError("response did not match schema"))

    with pytest.raises(LLMMalformedResponseError):
        run_report_generation(
            **_default_kwargs(incident_id), llm=llm, agent_executions=agent_executions, reports=reports
        )

    executions = agent_executions.list_for_incident(incident_id)
    execution = next(e for e in executions if e.agent_name is AgentName.REPORT_GENERATION)
    assert execution.status is ExecutionStatus.FAILED


# --- 6. persistence / tool call model+usage --------------------------------


def test_agent_execution_persists_tool_call_with_model_and_usage(db_session: Session) -> None:
    incident_id, agent_executions, reports = _setup(db_session)
    canned = ReportContent(narrative="n")

    outcome = run_report_generation(
        **_default_kwargs(incident_id),
        llm=MockProvider(next_data=canned, model="mock-gemini-2.5-flash"),
        agent_executions=agent_executions,
        reports=reports,
    )

    execution = agent_executions.get(outcome.execution_id)
    llm_call = next(tc for tc in execution.tool_calls if tc.tool_name == "llm.generate_structured")
    assert llm_call.output["model"] == "mock-gemini-2.5-flash"
    assert llm_call.output["result"]["narrative"] == "n"
    assert llm_call.output["usage"] is not None
    assert llm_call.duration_ms is not None


# --- 7/8. approval decision reflected in the record -------------------------


def test_rejected_approval_with_reason_is_recorded(db_session: Session) -> None:
    incident_id, agent_executions, reports = _setup(db_session)

    outcome = run_report_generation(
        **_default_kwargs(
            incident_id,
            approval_decision=ApprovalDecision.REJECTED,
            rejection_reason="too risky right now",
        ),
        llm=MockProvider(next_data=ReportContent(narrative="n")),
        agent_executions=agent_executions,
        reports=reports,
    )

    approval = outcome.result.structured_summary["approval"]
    assert approval["decision"] == "REJECTED"
    assert approval["rejection_reason"] == "too risky right now"


def test_pending_approval_is_recorded_as_pending_not_a_fabricated_decision(db_session: Session) -> None:
    incident_id, agent_executions, reports = _setup(db_session)

    outcome = run_report_generation(
        **_default_kwargs(incident_id, approval_decision=None, approval_id=None),
        llm=MockProvider(next_data=ReportContent(narrative="n")),
        agent_executions=agent_executions,
        reports=reports,
    )

    approval = outcome.result.structured_summary["approval"]
    assert approval["decision"] == "PENDING"
    assert approval["approval_id"] is None


# --- 9. no viable hypothesis at all still produces a coherent report -------


def test_no_hypothesis_at_all_still_produces_a_real_report(db_session: Session) -> None:
    incident_id, agent_executions, reports = _setup(db_session)
    verification = VerificationResult(
        hypothesis_id=None,
        status=VerificationStatus.INCONCLUSIVE,
        confirmed=False,
        unresolved=True,
        confidence=0.0,
        reasoning_summary="no viable hypothesis was available to verify",
        summary="verification inconclusive: no viable hypothesis was available to verify",
    )

    outcome = run_report_generation(
        **_default_kwargs(
            incident_id, hypotheses=[], verification_result=verification, overall_confidence=0.2
        ),
        llm=MockProvider(next_data=ReportContent(narrative="n")),
        agent_executions=agent_executions,
        reports=reports,
    )

    assert outcome.result.structured_summary["hypotheses_considered"] == []
    assert outcome.result.structured_summary["verification"]["hypothesis_id"] is None
    assert outcome.result.structured_summary["verification"]["status"] == "INCONCLUSIVE"


# --- 10. recommended action / why safe-or-risky -----------------------------


def test_recommended_action_and_its_risk_classification_are_recorded(db_session: Session) -> None:
    incident_id, agent_executions, reports = _setup(db_session)
    action = RecommendedActionResult(
        action_id=uuid.uuid4(),
        action="roll back the candidate-search-service deployment",
        rationale="the confirmed hypothesis points to this specific deployment",
        risk_level=RiskLevel.LOW,
        expected_impact="query volume returns to baseline",
        rollback_plan="redeploy forward if this makes things worse",
        requires_human_approval=True,
        confidence=0.8,
    )

    outcome = run_report_generation(
        **_default_kwargs(incident_id, recommended_action=action),
        llm=MockProvider(next_data=ReportContent(narrative="n")),
        agent_executions=agent_executions,
        reports=reports,
    )

    recorded = outcome.result.structured_summary["recommended_action"]
    assert recorded["action_id"] == str(action.action_id)
    assert recorded["action"] == action.action
    assert recorded["risk_level"] == "LOW"
    assert recorded["requires_human_approval"] is True
    assert recorded["rationale"] == action.rationale
