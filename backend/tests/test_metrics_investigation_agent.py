"""Unit tests for the Metrics Investigation Agent
(app/agents/metrics_investigation.py) -- `run_metrics_investigation`
called directly, not through the graph. Real Postgres and the real SPE
(never mocked), `MockProvider` for the LLM boundary only."""

import pytest
from sqlalchemy.orm import Session

from app.agents.finding import Finding, FindingContent
from app.agents.metrics_investigation import run_metrics_investigation
from app.agents.triage import Severity, TriageResult
from app.db.models import AgentName, ExecutionStatus
from app.llm import LLMMalformedResponseError, LLMProviderUnavailableError, MockProvider
from app.repositories.agent_execution_repository import AgentExecutionRepository
from app.repositories.evidence_repository import EvidenceRepository
from app.repositories.finding_repository import FindingRepository
from app.repositories.incident_repository import IncidentRepository
from app.spe.n_plus_one import NPlusOneScenario


def _setup(db_session: Session):
    incident = IncidentRepository(db_session).create(
        title="t", raw_trigger={"service": "candidate-search-service"}
    )
    return (
        incident.id,
        AgentExecutionRepository(db_session),
        EvidenceRepository(db_session),
        FindingRepository(db_session),
    )


_TRIAGE_RESULT = TriageResult(
    severity=Severity.HIGH,
    affected_service="candidate-search-service",
    summary="s",
    suspected_impact="s",
    investigation_plan=["metrics"],
    confidence=0.8,
    reasoning_summary="s",
)


def test_successful_investigation_with_mock_provider(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings = _setup(db_session)
    canned = FindingContent(
        summary="db_connection_utilization_pct rose from ~20% to ~95%",
        confidence=0.9,
        evidence_refs=["E4"],
        reasoning_summary="connection utilization and query count both climbed sharply within the window",
    )
    llm = MockProvider(next_data=canned)

    outcome = run_metrics_investigation(
        incident_id=incident_id,
        triage_result=_TRIAGE_RESULT,
        scenario=NPlusOneScenario(),
        llm=llm,
        agent_executions=agent_executions,
        evidence=evidence,
        findings=findings,
    )

    assert isinstance(outcome.finding, Finding)
    assert outcome.finding.source == "metrics"
    assert outcome.finding.confidence == 0.9
    # exactly one evidence row per metric name, always (see agent module)
    assert len(outcome.evidence_ids) == 5


def test_evidence_is_one_row_per_metric_name_even_with_no_service_match(db_session: Session) -> None:
    # a service with no real SPE data still gets 5 evidence rows (one per
    # metric, each faithfully recording "0 points found") -- absence of
    # data is still real, non-fabricated evidence; see agent module
    incident_id, agent_executions, evidence, findings = _setup(db_session)
    triage_result = _TRIAGE_RESULT.model_copy(update={"affected_service": "no-such-service"})
    llm = MockProvider()

    outcome = run_metrics_investigation(
        incident_id=incident_id,
        triage_result=triage_result,
        scenario=NPlusOneScenario(),
        llm=llm,
        agent_executions=agent_executions,
        evidence=evidence,
        findings=findings,
    )

    assert len(outcome.evidence_ids) == 5
    for evidence_id in outcome.evidence_ids:
        row = evidence.get(evidence_id)
        assert row.raw_payload["points"] == []


def test_no_fabricated_evidence_is_accepted_for_invalid_citations(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings = _setup(db_session)
    canned = FindingContent(
        summary="s", confidence=0.7, evidence_refs=["E2", "E999"], reasoning_summary="s"
    )
    llm = MockProvider(next_data=canned)

    outcome = run_metrics_investigation(
        incident_id=incident_id,
        triage_result=_TRIAGE_RESULT,
        scenario=NPlusOneScenario(),
        llm=llm,
        agent_executions=agent_executions,
        evidence=evidence,
        findings=findings,
    )

    finding_row = findings.get(outcome.finding_id)
    linked_evidence_ids = {link.evidence_id for link in finding_row.evidence_links}
    assert len(linked_evidence_ids) == 1


def test_provider_failure_marks_execution_failed_and_raises(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings = _setup(db_session)
    llm = MockProvider(next_error=LLMProviderUnavailableError("gemini is down"))

    with pytest.raises(LLMProviderUnavailableError):
        run_metrics_investigation(
            incident_id=incident_id,
            triage_result=_TRIAGE_RESULT,
            scenario=NPlusOneScenario(),
            llm=llm,
            agent_executions=agent_executions,
            evidence=evidence,
            findings=findings,
        )

    executions = agent_executions.list_for_incident(incident_id)
    assert len(executions) == 1
    assert executions[0].status is ExecutionStatus.FAILED
    assert executions[0].agent_name is AgentName.METRICS_INVESTIGATION


def test_malformed_structured_response_marks_execution_failed_and_raises(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings = _setup(db_session)
    llm = MockProvider(next_error=LLMMalformedResponseError("response did not match schema"))

    with pytest.raises(LLMMalformedResponseError):
        run_metrics_investigation(
            incident_id=incident_id,
            triage_result=_TRIAGE_RESULT,
            scenario=NPlusOneScenario(),
            llm=llm,
            agent_executions=agent_executions,
            evidence=evidence,
            findings=findings,
        )

    executions = agent_executions.list_for_incident(incident_id)
    assert executions[0].status is ExecutionStatus.FAILED


def test_agent_execution_persists_tool_call_with_all_five_metric_counts(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings = _setup(db_session)
    llm = MockProvider(model="mock-gemini-2.0-flash")

    outcome = run_metrics_investigation(
        incident_id=incident_id,
        triage_result=_TRIAGE_RESULT,
        scenario=NPlusOneScenario(),
        llm=llm,
        agent_executions=agent_executions,
        evidence=evidence,
        findings=findings,
    )

    execution = agent_executions.get(outcome.execution_id)
    tool_calls = list(execution.tool_calls)
    # both the SPE query and the LLM call are persisted -- neither replaces
    # the other (see app/agents/metrics_investigation.py, the
    # instrumentation fix that added the second tool call).
    assert len(tool_calls) == 2
    spe_call = next(tc for tc in tool_calls if tc.tool_name == "spe.query_metrics")
    assert set(spe_call.output.keys()) == {
        "request_count",
        "error_rate",
        "latency_p99_ms",
        "db_connection_utilization_pct",
        "db_query_count",
    }
    llm_call = next(tc for tc in tool_calls if tc.tool_name == "llm.generate_structured")
    assert llm_call.output["model"] == "mock-gemini-2.0-flash"
    assert llm_call.output["usage"] is not None
    assert llm_call.duration_ms is not None


def test_llm_tool_call_is_persisted_alongside_the_spe_tool_call(db_session: Session) -> None:
    # Instrumentation fix: `llm.generate_structured` used to be called but
    # never persisted as its own ToolCall (unlike triage/rca/verification/
    # action_planner). Both records must now exist, independently.
    incident_id, agent_executions, evidence, findings = _setup(db_session)
    llm = MockProvider(model="mock-gemini-2.5-flash")

    outcome = run_metrics_investigation(
        incident_id=incident_id,
        triage_result=_TRIAGE_RESULT,
        scenario=NPlusOneScenario(),
        llm=llm,
        agent_executions=agent_executions,
        evidence=evidence,
        findings=findings,
    )

    execution = agent_executions.get(outcome.execution_id)
    tool_calls = list(execution.tool_calls)
    assert {tc.tool_name for tc in tool_calls} == {"spe.query_metrics", "llm.generate_structured"}

    llm_call = next(tc for tc in tool_calls if tc.tool_name == "llm.generate_structured")
    assert llm_call.input["prompt_version"] == "metrics-v1"
    assert llm_call.input["point_count"] > 0
    assert llm_call.output["model"] == "mock-gemini-2.5-flash"
    assert llm_call.output["result"]["summary"] == outcome.finding.summary
    assert llm_call.output["usage"]["total_tokens"] > 0
    assert isinstance(llm_call.duration_ms, int)
    assert llm_call.duration_ms >= 0
