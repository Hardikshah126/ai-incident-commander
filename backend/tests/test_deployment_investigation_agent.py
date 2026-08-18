"""Unit tests for the Deployment Investigation Agent
(app/agents/deployment_investigation.py) -- `run_deployment_investigation`
called directly, not through the graph. Real Postgres and the real SPE
(never mocked), `MockProvider` for the LLM boundary only."""

import pytest
from sqlalchemy.orm import Session

from app.agents.deployment_investigation import run_deployment_investigation
from app.agents.finding import Finding, FindingContent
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
    investigation_plan=["deployment"],
    confidence=0.8,
    reasoning_summary="s",
)


def test_successful_investigation_with_mock_provider(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings = _setup(db_session)
    canned = FindingContent(
        summary="one deployment landed shortly before the incident window",
        confidence=0.6,
        evidence_refs=["E1"],
        reasoning_summary="deployment timestamp precedes the reported onset by a short margin",
    )
    llm = MockProvider(next_data=canned)

    outcome = run_deployment_investigation(
        incident_id=incident_id,
        triage_result=_TRIAGE_RESULT,
        scenario=NPlusOneScenario(),
        llm=llm,
        agent_executions=agent_executions,
        evidence=evidence,
        findings=findings,
    )

    assert isinstance(outcome.finding, Finding)
    assert outcome.finding.source == "deployment"
    assert outcome.finding.confidence == 0.6
    assert len(outcome.evidence_ids) == 1  # the N+1 scenario has exactly one deployment


def test_deployment_finding_does_not_claim_causation_field(db_session: Session) -> None:
    # structural guarantee: there is no field the agent could even use to
    # assert causation in -- see Finding's docstring
    assert "caused_incident" not in Finding.model_fields
    assert "root_cause" not in Finding.model_fields


def test_evidence_is_associated_with_the_finding_via_valid_citation(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings = _setup(db_session)
    canned = FindingContent(summary="s", confidence=0.6, evidence_refs=["E1"], reasoning_summary="s")
    llm = MockProvider(next_data=canned)

    outcome = run_deployment_investigation(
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
    assert linked_evidence_ids == set(outcome.evidence_ids)


def test_no_fabricated_evidence_is_accepted_for_invalid_citations(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings = _setup(db_session)
    canned = FindingContent(
        summary="s", confidence=0.6, evidence_refs=["E77", "made-up-label"], reasoning_summary="s"
    )
    llm = MockProvider(next_data=canned)

    outcome = run_deployment_investigation(
        incident_id=incident_id,
        triage_result=_TRIAGE_RESULT,
        scenario=NPlusOneScenario(),
        llm=llm,
        agent_executions=agent_executions,
        evidence=evidence,
        findings=findings,
    )

    finding_row = findings.get(outcome.finding_id)
    assert finding_row.evidence_links == []


def test_no_deployments_in_window_yields_a_finding_with_no_evidence(db_session: Session) -> None:
    from datetime import timedelta

    incident_id, agent_executions, evidence, findings = _setup(db_session)
    scenario = NPlusOneScenario()
    # a window entirely before the one deployment in this scenario
    triage_result = _TRIAGE_RESULT.model_copy(
        update={
            "time_window_start": scenario.start_time,
            "time_window_end": scenario.deployment_time - timedelta(minutes=1),
        }
    )
    llm = MockProvider()

    outcome = run_deployment_investigation(
        incident_id=incident_id,
        triage_result=triage_result,
        scenario=scenario,
        llm=llm,
        agent_executions=agent_executions,
        evidence=evidence,
        findings=findings,
    )

    assert outcome.evidence_ids == []


def test_provider_failure_marks_execution_failed_and_raises(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings = _setup(db_session)
    llm = MockProvider(next_error=LLMProviderUnavailableError("gemini is down"))

    with pytest.raises(LLMProviderUnavailableError):
        run_deployment_investigation(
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
    assert executions[0].agent_name is AgentName.DEPLOYMENT_INVESTIGATION


def test_malformed_structured_response_marks_execution_failed_and_raises(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings = _setup(db_session)
    llm = MockProvider(next_error=LLMMalformedResponseError("response did not match schema"))

    with pytest.raises(LLMMalformedResponseError):
        run_deployment_investigation(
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


def test_agent_execution_persists_tool_call_and_evidence_raw_payload(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings = _setup(db_session)
    llm = MockProvider(model="mock-gemini-2.0-flash")

    outcome = run_deployment_investigation(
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
    # the other (see app/agents/deployment_investigation.py, the
    # instrumentation fix that added the second tool call).
    assert len(tool_calls) == 2
    spe_call = next(tc for tc in tool_calls if tc.tool_name == "spe.query_deployments")
    assert spe_call.output["count"] == 1
    llm_call = next(tc for tc in tool_calls if tc.tool_name == "llm.generate_structured")
    assert llm_call.output["model"] == "mock-gemini-2.0-flash"
    assert llm_call.output["usage"] is not None
    assert llm_call.duration_ms is not None

    evidence_row = evidence.get(outcome.evidence_ids[0])
    assert evidence_row.raw_payload["service"] == "candidate-search-service"
    assert "commit_sha" in evidence_row.raw_payload
    assert "changed_files" in evidence_row.raw_payload


def test_llm_tool_call_is_persisted_alongside_the_spe_tool_call(db_session: Session) -> None:
    # Instrumentation fix: `llm.generate_structured` used to be called but
    # never persisted as its own ToolCall (unlike triage/rca/verification/
    # action_planner). Both records must now exist, independently.
    incident_id, agent_executions, evidence, findings = _setup(db_session)
    llm = MockProvider(model="mock-gemini-2.5-flash")

    outcome = run_deployment_investigation(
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
    assert {tc.tool_name for tc in tool_calls} == {"spe.query_deployments", "llm.generate_structured"}

    llm_call = next(tc for tc in tool_calls if tc.tool_name == "llm.generate_structured")
    assert llm_call.input["prompt_version"] == "deployment-v1"
    assert llm_call.input["deployment_count"] == len(outcome.evidence_ids)
    assert llm_call.output["model"] == "mock-gemini-2.5-flash"
    assert llm_call.output["result"]["summary"] == outcome.finding.summary
    assert llm_call.output["usage"]["total_tokens"] > 0
    assert isinstance(llm_call.duration_ms, int)
    assert llm_call.duration_ms >= 0
