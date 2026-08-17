"""Normal end-to-end execution (agreement path) and final state shape."""

import uuid

from app.graph import ApprovalStatus, IncidentState, WorkflowStatus, run_incident_workflow


def _new_state(**kwargs: object) -> IncidentState:
    return IncidentState(
        incident_id=uuid.uuid4(), raw_trigger={"service": "checkout-service", "severity": "high"}, **kwargs
    )


def test_end_to_end_agreement_path_reaches_complete() -> None:
    result = run_incident_workflow(_new_state())

    assert result.status is WorkflowStatus.COMPLETE
    assert result.disagreement is False
    assert result.investigation_iteration == 0


def test_final_state_shape_on_the_agreement_path() -> None:
    result = run_incident_workflow(_new_state())

    # every stage left its mark on the final state
    assert result.incident_context is not None
    assert result.incident_context.service == "checkout-service"
    assert set(result.investigation_plan) == {"logs", "metrics", "deployment"}
    assert len(result.findings) == 3
    assert len(result.evidence_ids) == 3
    assert result.errors == []
    assert len(result.hypotheses) == 1
    assert result.overall_confidence is not None
    assert result.verification_result is not None
    assert result.verification_result.confirmed is True
    assert result.verification_result.unresolved is False
    assert len(result.recommended_actions) == 1
    assert result.approval_status is ApprovalStatus.APPROVED
    assert result.final_report is not None
    assert str(result.incident_id) in result.final_report.summary
    # 1 triage + 3 investigation branches, no reinvestigation on this path
    assert len(result.agent_execution_ids) == 4


def test_incident_context_derived_from_raw_trigger() -> None:
    state = _new_state()

    result = run_incident_workflow(state)

    assert result.incident_context.service == "checkout-service"
    assert result.incident_context.severity == "high"


def test_run_incident_workflow_returns_a_typed_incident_state() -> None:
    result = run_incident_workflow(_new_state())

    assert isinstance(result, IncidentState)
