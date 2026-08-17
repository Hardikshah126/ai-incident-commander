"""Normal end-to-end execution (agreement path) and final state shape.

Milestone 6 note: triage is now the real agent (app.agents.triage), so
any assertion touching `incident_context` needs a real, committed
Incident row (`real_incident_id` fixture, conftest.py -- triage opens its
own DB session per call) and an explicit MockProvider response for
determinism (auto-filled mock output doesn't read `raw_trigger`
semantically, so it can't be asserted to equal specific input values).
`test_incident_context_derived_from_raw_trigger` was removed here as
redundant with the stronger, dedicated
tests/test_graph_triage_integration.py, which asserts the full
`TriageResult` round-trips into state. Tests that don't touch
`incident_context` are unaffected by triage's own success/failure and are
unchanged.
"""

import uuid

from app.agents.triage import Severity, TriageResult
from app.graph import ApprovalStatus, IncidentState, WorkflowStatus, run_incident_workflow
from app.llm import MockProvider


def _new_state(incident_id: uuid.UUID | None = None, **kwargs: object) -> IncidentState:
    return IncidentState(
        incident_id=incident_id or uuid.uuid4(),
        raw_trigger={"service": "checkout-service", "severity": "high"},
        **kwargs,
    )


def test_end_to_end_agreement_path_reaches_complete() -> None:
    result = run_incident_workflow(_new_state())

    assert result.status is WorkflowStatus.COMPLETE
    assert result.disagreement is False
    assert result.investigation_iteration == 0


def test_final_state_shape_on_the_agreement_path(real_incident_id: uuid.UUID) -> None:
    canned = TriageResult(
        severity=Severity.HIGH,
        affected_service="checkout-service",
        summary="elevated latency and errors",
        suspected_impact="checkout requests degraded",
        investigation_plan=["logs", "metrics", "deployment"],
        confidence=0.8,
        reasoning_summary="reported error spike",
    )
    result = run_incident_workflow(
        _new_state(incident_id=real_incident_id), llm_provider=MockProvider(next_data=canned)
    )

    # every stage left its mark on the final state
    assert result.incident_context == canned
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


def test_run_incident_workflow_returns_a_typed_incident_state() -> None:
    result = run_incident_workflow(_new_state())

    assert isinstance(result, IncidentState)
