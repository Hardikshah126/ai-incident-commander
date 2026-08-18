"""Graph-level integration: the real Final Report agent (Milestone 13)
wired into the full graph, downstream of the real Human Approval service
(Milestone 12). Uses `MockProvider`/`coherent_provider` (no network, no
Gemini key) and a real, committed Incident row (`real_incident_id`,
tests/conftest.py).
"""

import uuid
from collections.abc import Callable

from app.agents.report import ReportContent
from app.db.models import AgentName, ApprovalDecision
from app.db.session import SessionLocal
from app.graph import ApprovalStatus, IncidentState, WorkflowStatus, run_incident_workflow
from app.llm import LLMProviderUnavailableError, MockProvider
from app.repositories.agent_execution_repository import AgentExecutionRepository
from app.repositories.report_repository import ReportRepository
from app.services.approval_service import ApprovalDecisionRequest
from app.spe.n_plus_one import NPlusOneScenario

REAL_SERVICE = "candidate-search-service"


def test_graph_produces_a_persisted_report_traceable_to_db_rows_on_the_agreement_path(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    state = IncidentState(
        incident_id=real_incident_id,
        raw_trigger={"service": REAL_SERVICE},
        approval_decision_request=ApprovalDecisionRequest(decision=ApprovalDecision.APPROVED),
    )

    result = run_incident_workflow(
        state,
        llm_provider=coherent_provider(finding_confidence=0.9, service=REAL_SERVICE),
        scenario=NPlusOneScenario(),
    )

    assert result.status is WorkflowStatus.COMPLETE
    assert result.final_report_error is None
    assert result.final_report is not None
    assert result.final_report.report_id is not None
    assert result.final_report.narrative
    assert result.approval_status is ApprovalStatus.APPROVED

    summary = result.final_report.structured_summary
    assert summary["incident_id"] == str(real_incident_id)
    assert summary["triage"]["affected_service"] == REAL_SERVICE
    assert len(summary["hypotheses_considered"]) >= 1
    assert summary["verification"]["status"] == "CONFIRMED"
    assert summary["recommended_action"] is not None
    assert summary["approval"]["decision"] == "APPROVED"
    assert summary["approval"]["approval_id"] == str(result.approval_id)

    with SessionLocal() as session:
        agent_executions = AgentExecutionRepository(session)
        reports_repo = ReportRepository(session)

        executions = agent_executions.list_for_incident(real_incident_id)
        report_execution = next(e for e in executions if e.agent_name is AgentName.REPORT_GENERATION)
        assert report_execution.id in result.agent_execution_ids
        tool_names = [tc.tool_name for tc in report_execution.tool_calls]
        assert "llm.generate_structured" in tool_names

        db_report = reports_repo.get_for_incident(real_incident_id)
        assert db_report is not None
        assert db_report.id == result.final_report.report_id
        assert db_report.narrative == result.final_report.narrative
        assert db_report.structured_summary["incident_id"] == str(real_incident_id)


def test_report_generation_failure_degrades_gracefully_without_crashing_the_graph(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    provider = coherent_provider(finding_confidence=0.9, service=REAL_SERVICE)
    original_generate_structured = provider.generate_structured

    def flaky_generate_structured(prompt: str, schema: type, *, system_prompt: str | None = None):
        if schema is ReportContent:
            raise LLMProviderUnavailableError("gemini is down for report generation")
        return original_generate_structured(prompt, schema, system_prompt=system_prompt)

    provider.generate_structured = flaky_generate_structured

    state = IncidentState(
        incident_id=real_incident_id,
        raw_trigger={"service": REAL_SERVICE},
        approval_decision_request=ApprovalDecisionRequest(decision=ApprovalDecision.APPROVED),
    )
    result = run_incident_workflow(state, llm_provider=provider, scenario=NPlusOneScenario())

    # the graph still reaches a real terminal state, not an exception
    assert result.status is WorkflowStatus.COMPLETE
    assert result.final_report_error is not None
    assert "final_report" in result.final_report_error
    # the workflow must not report a successful, persisted report after an
    # internal failure -- the in-memory fallback is explicit about that
    assert result.final_report is not None
    assert result.final_report.report_id is None

    with SessionLocal() as session:
        reports_repo = ReportRepository(session)
        assert reports_repo.get_for_incident(real_incident_id) is None


def test_pending_approval_still_produces_a_real_report_recording_pending(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    # no approval_decision_request supplied -> approval stays PENDING, but
    # the report must still be generated and persisted, never skipped
    state = IncidentState(incident_id=real_incident_id, raw_trigger={"service": REAL_SERVICE})

    result = run_incident_workflow(
        state,
        llm_provider=coherent_provider(finding_confidence=0.9, service=REAL_SERVICE),
        scenario=NPlusOneScenario(),
    )

    assert result.approval_status is ApprovalStatus.PENDING
    assert result.final_report is not None
    assert result.final_report.report_id is not None
    assert result.final_report.structured_summary["approval"]["decision"] == "PENDING"
    assert result.final_report.structured_summary["approval"]["approval_id"] is None
