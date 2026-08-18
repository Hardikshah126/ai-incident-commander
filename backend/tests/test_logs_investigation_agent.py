"""Unit tests for the Logs Investigation Agent (app/agents/logs_investigation.py)
-- `run_logs_investigation` called directly, not through the graph. Real
Postgres (`db_session` fixture, CLAUDE.md §10: never mock the database)
and the real SPE (never mocked -- CLAUDE.md instructions for this
milestone). `MockProvider` only for the LLM boundary."""

import pytest
from sqlalchemy.orm import Session

from app.agents.finding import Finding, FindingContent
from app.agents.triage import Severity, TriageResult
from app.db.models import AgentName, ExecutionStatus
from app.llm import LLMMalformedResponseError, LLMProviderUnavailableError, MockProvider
from app.agents.logs_investigation import run_logs_investigation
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
    investigation_plan=["logs"],
    confidence=0.8,
    reasoning_summary="s",
)


def test_successful_investigation_with_mock_provider(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings = _setup(db_session)
    canned = FindingContent(
        summary="repeated connection pool exhaustion errors",
        confidence=0.85,
        evidence_refs=["E1", "E2"],
        reasoning_summary="multiple ConnectionPoolExhaustedError entries clustered late in the window",
    )
    llm = MockProvider(next_data=canned)

    outcome = run_logs_investigation(
        incident_id=incident_id,
        triage_result=_TRIAGE_RESULT,
        scenario=NPlusOneScenario(),
        llm=llm,
        agent_executions=agent_executions,
        evidence=evidence,
        findings=findings,
    )

    assert isinstance(outcome.finding, Finding)
    assert outcome.finding.source == "logs"
    assert outcome.finding.summary == canned.summary
    assert outcome.finding.confidence == 0.85
    assert len(outcome.evidence_ids) > 0  # real log entries were retrieved and persisted


def test_finding_has_no_root_cause_field() -> None:
    assert "root_cause" not in Finding.model_fields
    assert "root_cause" not in FindingContent.model_fields


def test_evidence_is_associated_with_the_finding_via_valid_citations(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings = _setup(db_session)
    # cite the first two labels -- real, valid citations
    canned = FindingContent(
        summary="s", confidence=0.7, evidence_refs=["E1", "E2"], reasoning_summary="s"
    )
    llm = MockProvider(next_data=canned)

    outcome = run_logs_investigation(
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
    assert len(linked_evidence_ids) == 2
    assert linked_evidence_ids <= set(outcome.evidence_ids)


def test_no_fabricated_evidence_is_accepted_for_invalid_citations(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings = _setup(db_session)
    # E1 is a real label; E999 is not -- the model hallucinated it
    canned = FindingContent(
        summary="s", confidence=0.7, evidence_refs=["E1", "E999", "not-a-label"], reasoning_summary="s"
    )
    llm = MockProvider(next_data=canned)

    outcome = run_logs_investigation(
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
    # only the one valid citation was linked -- the hallucinated labels
    # were silently dropped, never turned into a phantom link
    assert len(linked_evidence_ids) == 1


def test_provider_failure_marks_execution_failed_and_raises(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings = _setup(db_session)
    llm = MockProvider(next_error=LLMProviderUnavailableError("gemini is down"))

    with pytest.raises(LLMProviderUnavailableError):
        run_logs_investigation(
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
    assert executions[0].agent_name is AgentName.LOGS_INVESTIGATION
    assert "gemini is down" in executions[0].error_message


def test_malformed_structured_response_marks_execution_failed_and_raises(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings = _setup(db_session)
    llm = MockProvider(next_error=LLMMalformedResponseError("response did not match schema"))

    with pytest.raises(LLMMalformedResponseError):
        run_logs_investigation(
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


def test_agent_execution_persists_tool_call_with_model_and_usage(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings = _setup(db_session)
    llm = MockProvider(model="mock-gemini-2.0-flash")

    outcome = run_logs_investigation(
        incident_id=incident_id,
        triage_result=_TRIAGE_RESULT,
        scenario=NPlusOneScenario(),
        llm=llm,
        agent_executions=agent_executions,
        evidence=evidence,
        findings=findings,
    )

    execution = agent_executions.get(outcome.execution_id)
    assert execution.status is ExecutionStatus.SUCCEEDED
    tool_calls = list(execution.tool_calls)
    # both the SPE query and the LLM call are persisted -- neither replaces
    # the other (see app/agents/logs_investigation.py, the instrumentation
    # fix that added the second tool call).
    assert len(tool_calls) == 2
    spe_call = next(tc for tc in tool_calls if tc.tool_name == "spe.query_logs")
    assert spe_call.output["count"] == len(outcome.evidence_ids)
    llm_call = next(tc for tc in tool_calls if tc.tool_name == "llm.generate_structured")
    assert llm_call.output["model"] == "mock-gemini-2.0-flash"
    assert llm_call.output["result"]["summary"] == outcome.finding.summary
    assert llm_call.output["usage"] is not None
    assert llm_call.duration_ms is not None


def test_llm_tool_call_is_persisted_alongside_the_spe_tool_call(db_session: Session) -> None:
    # Instrumentation fix: `llm.generate_structured` used to be called but
    # never persisted as its own ToolCall (unlike triage/rca/verification/
    # action_planner). Both records must now exist, independently.
    incident_id, agent_executions, evidence, findings = _setup(db_session)
    llm = MockProvider(model="mock-gemini-2.5-flash")

    outcome = run_logs_investigation(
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
    assert {tc.tool_name for tc in tool_calls} == {"spe.query_logs", "llm.generate_structured"}

    spe_call = next(tc for tc in tool_calls if tc.tool_name == "spe.query_logs")
    llm_call = next(tc for tc in tool_calls if tc.tool_name == "llm.generate_structured")

    # the SPE record is untouched by the fix
    assert spe_call.output["count"] == len(outcome.evidence_ids)

    # the LLM record carries the same input/output/duration shape as
    # every other real agent's llm.generate_structured tool call
    assert llm_call.input["prompt_version"] == "logs-v1"
    assert llm_call.input["entry_count"] == len(outcome.evidence_ids)
    assert llm_call.output["model"] == "mock-gemini-2.5-flash"
    assert llm_call.output["result"]["summary"] == outcome.finding.summary
    assert llm_call.output["usage"]["total_tokens"] > 0
    assert isinstance(llm_call.duration_ms, int)
    assert llm_call.duration_ms >= 0


def test_investigation_still_runs_with_no_triage_result(db_session: Session) -> None:
    # triage may have failed (Milestone 6) -- investigation must still be
    # able to proceed, just without a service/time-window filter
    incident_id, agent_executions, evidence, findings = _setup(db_session)
    llm = MockProvider()

    outcome = run_logs_investigation(
        incident_id=incident_id,
        triage_result=None,
        scenario=NPlusOneScenario(),
        llm=llm,
        agent_executions=agent_executions,
        evidence=evidence,
        findings=findings,
    )

    assert outcome.finding.source == "logs"
