"""Investigation branch failure without corrupting graph state, and
terminal failure when every branch fails."""

import uuid

from app.graph import IncidentState, WorkflowStatus, run_incident_workflow
from app.graph.state import BranchStatus


def _new_state(**kwargs: object) -> IncidentState:
    return IncidentState(incident_id=uuid.uuid4(), raw_trigger={"service": "checkout-service"}, **kwargs)


def test_single_branch_failure_does_not_corrupt_state_or_halt_the_graph() -> None:
    result = run_incident_workflow(_new_state(force_branch_failures=["logs"]))

    assert result.logs_result.status is BranchStatus.FAILED
    assert result.logs_result.finding is None
    assert result.logs_result.error is not None
    # the other two branches are entirely unaffected
    assert result.metrics_result.status is BranchStatus.SUCCEEDED
    assert result.deployment_result.status is BranchStatus.SUCCEEDED
    # graph still reaches a real terminal state, not an exception
    assert result.status is WorkflowStatus.COMPLETE
    assert result.final_report is not None


def test_two_branch_failures_still_continues_with_partial_evidence() -> None:
    result = run_incident_workflow(_new_state(force_branch_failures=["logs", "metrics"]))

    assert len(result.findings) == 1
    assert result.findings[0].source == "deployment"
    assert len(result.errors) == 2
    assert result.status is not WorkflowStatus.FAILED  # partial evidence -> not terminal


def test_all_branches_failing_is_a_terminal_failure() -> None:
    result = run_incident_workflow(
        _new_state(force_branch_failures=["logs", "metrics", "deployment"])
    )

    assert result.status is WorkflowStatus.FAILED
    assert result.findings == []
    assert len(result.errors) == 3
    # RCA/verification/action-planning/approval never ran
    assert result.hypotheses == []
    assert result.verification_result is None
    assert result.recommended_actions == []
    # but a final report was still produced, explaining the failure
    assert result.final_report is not None
    assert "could not proceed" in result.final_report.summary
    assert str(result.incident_id) in result.final_report.summary
