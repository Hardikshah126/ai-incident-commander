"""Normal end-to-end execution (agreement path) and final state shape.

Milestone 7 note: all three investigation branches are now real agents
too (app.agents.logs_investigation / metrics_investigation /
deployment_investigation), each persisting its own AgentExecution --
exactly like triage (Milestone 6), any test expecting the branches to
*succeed* now needs a real, committed Incident row (`real_incident_id`
fixture, conftest.py) and a coherent provider (`coherent_provider`
fixture) so confidence-threshold-driven routing (agreement vs.
disagreement) is deterministic rather than dependent on generic
auto-fill's random-but-valid values. Tests that don't care whether
investigation succeeds (e.g. just checking the return type) are
unaffected and unchanged.
"""

import uuid
from collections.abc import Callable

from app.graph import ApprovalStatus, IncidentState, WorkflowStatus, run_incident_workflow
from app.llm import MockProvider


def _new_state(incident_id: uuid.UUID | None = None, **kwargs: object) -> IncidentState:
    return IncidentState(
        incident_id=incident_id or uuid.uuid4(),
        raw_trigger={"service": "candidate-search-service", "severity": "high"},
        **kwargs,
    )


def test_end_to_end_agreement_path_reaches_complete(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    result = run_incident_workflow(
        _new_state(incident_id=real_incident_id), llm_provider=coherent_provider(finding_confidence=0.9)
    )

    assert result.status is WorkflowStatus.COMPLETE
    assert result.disagreement is False
    assert result.investigation_iteration == 0


def test_final_state_shape_on_the_agreement_path(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    result = run_incident_workflow(
        _new_state(incident_id=real_incident_id),
        llm_provider=coherent_provider(finding_confidence=0.9, service="candidate-search-service"),
    )

    # every stage left its mark on the final state
    assert result.incident_context is not None
    assert result.incident_context.affected_service == "candidate-search-service"
    assert set(result.investigation_plan) == {"logs", "metrics", "deployment"}
    assert len(result.findings) == 3
    # exact evidence count depends on how much real SPE data matched --
    # not asserted here (see test_graph_investigation_integration.py for
    # per-branch evidence-count assertions against the real scenario)
    assert len(result.evidence_ids) > 0
    assert result.errors == []
    assert len(result.hypotheses) == 1
    assert result.overall_confidence is not None
    assert result.verification_result is not None
    assert result.verification_result.confirmed is True
    assert result.verification_result.unresolved is False
    assert len(result.recommended_actions) == 1
    # No decision was supplied (state.approval_decision_request is None) --
    # the real human_approval node (Milestone 12) never auto-approves.
    assert result.approval_status is ApprovalStatus.PENDING
    assert result.approval_error is None
    assert result.final_report is not None
    assert result.final_report.report_id is not None
    assert result.final_report.narrative
    assert result.final_report.structured_summary["incident_id"] == str(result.incident_id)
    # 1 triage + 3 investigation branches + 1 rca + 1 verification + 1 action
    # planning + 1 final report, no reinvestigation on this path
    assert len(result.agent_execution_ids) == 8


def test_run_incident_workflow_returns_a_typed_incident_state() -> None:
    # doesn't need real_incident_id: even the graceful-degradation/
    # terminal-failure path (a random, non-persisted incident_id) still
    # returns a fully valid, typed IncidentState -- that's the property
    # under test here, not investigation success.
    result = run_incident_workflow(_new_state())

    assert isinstance(result, IncidentState)
