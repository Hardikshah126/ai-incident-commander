"""Investigation branch failure without corrupting graph state, and
terminal failure when every branch fails.

`force_branch_failures` (IncidentState, test-only control, ADR-020) is
checked in the graph/node layer *before* a real agent's run function is
ever called (app.graph.nodes.make_investigation_node), so a forced branch
never touches the database -- only branches that are *not* forced attempt
real persistence and therefore need a real, committed Incident row and a
coherent provider (see tests/conftest.py) to succeed. When every branch is
forced, no real persistence happens at all, so a plain random incident_id
is fine.
"""

import uuid
from collections.abc import Callable

from app.graph import IncidentState, WorkflowStatus, run_incident_workflow
from app.graph.state import BranchStatus
from app.llm import MockProvider


def _new_state(incident_id: uuid.UUID | None = None, **kwargs: object) -> IncidentState:
    return IncidentState(
        incident_id=incident_id or uuid.uuid4(), raw_trigger={"service": "checkout-service"}, **kwargs
    )


def test_single_branch_failure_does_not_corrupt_state_or_halt_the_graph(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    result = run_incident_workflow(
        _new_state(real_incident_id, force_branch_failures=["logs"]),
        llm_provider=coherent_provider(finding_confidence=0.9),
    )

    assert result.logs_result.status is BranchStatus.FAILED
    assert result.logs_result.finding is None
    assert result.logs_result.error is not None
    # the other two branches are entirely unaffected -- both real, both
    # persisted successfully
    assert result.metrics_result.status is BranchStatus.SUCCEEDED
    assert result.deployment_result.status is BranchStatus.SUCCEEDED
    # graph still reaches a real terminal state, not an exception
    assert result.status is WorkflowStatus.COMPLETE
    assert result.final_report is not None


def test_two_branch_failures_still_continues_with_partial_evidence(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    result = run_incident_workflow(
        _new_state(real_incident_id, force_branch_failures=["logs", "metrics"]),
        llm_provider=coherent_provider(finding_confidence=0.9),
    )

    assert len(result.findings) == 1
    assert result.findings[0].source == "deployment"
    assert len(result.errors) == 2
    assert result.status is not WorkflowStatus.FAILED  # partial evidence -> not terminal


def test_all_branches_failing_is_a_terminal_failure(real_incident_id: uuid.UUID) -> None:
    # the branches themselves are forced and never touch the database, but
    # the Final Report agent (Milestone 13) now persists a real,
    # deterministic failure report on this path -- see
    # app.agents.report._terminal_failure_report -- so a real, committed
    # Incident row is needed here (same reasoning as the partial-failure
    # tests above).
    result = run_incident_workflow(
        _new_state(real_incident_id, force_branch_failures=["logs", "metrics", "deployment"])
    )

    assert result.status is WorkflowStatus.FAILED
    assert result.findings == []
    assert len(result.errors) == 3
    # RCA/verification/action-planning/approval never ran
    assert result.hypotheses == []
    assert result.verification_result is None
    assert result.recommended_actions == []
    # but a final report was still produced and persisted, explaining the
    # failure -- deterministically, with no LLM call (see
    # app.agents.report._terminal_failure_report)
    assert result.final_report is not None
    assert result.final_report_error is None
    assert result.final_report.report_id is not None
    assert "could not proceed" in result.final_report.narrative
    assert str(result.incident_id) in result.final_report.narrative
