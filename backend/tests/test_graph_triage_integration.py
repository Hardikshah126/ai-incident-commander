"""Graph-level integration: the real Triage Agent wired into the full
Milestone 5 graph (Milestone 6). Uses `MockProvider` (no network, no
Gemini key) and a real, committed Incident row (`real_incident_id`
fixture, conftest.py) -- `triage_node` opens its own session per call, so
it can't participate in `db_session`'s rolled-back transaction the rest
of the suite uses; only triage's own persistence needs a real row here,
since it's the only real node."""

from app.agents.triage import Severity, TriageResult
from app.graph import IncidentState, WorkflowStatus, run_incident_workflow
from app.llm import MockProvider


def test_graph_still_completes_successfully_with_the_real_triage_node(real_incident_id: object) -> None:
    canned = TriageResult(
        severity=Severity.HIGH,
        affected_service="checkout-service",
        summary="elevated latency and errors",
        suspected_impact="checkout requests degraded for some users",
        investigation_plan=["logs", "metrics", "deployment"],
        confidence=0.75,
        reasoning_summary="reported error spike in the trigger payload",
    )
    state = IncidentState(incident_id=real_incident_id, raw_trigger={"service": "checkout-service"})

    result = run_incident_workflow(state, llm_provider=MockProvider(next_data=canned))

    assert result.status is WorkflowStatus.COMPLETE
    assert result.triage_error is None
    assert result.incident_context == canned
    # only triage is real here -- everything downstream is still exactly
    # the Milestone 5 stub, producing exactly what it always did
    assert len(result.findings) == 3
    assert result.verification_result is not None
    assert result.verification_result.confirmed is True


def test_graph_state_includes_the_real_triage_agent_execution_id(real_incident_id: object) -> None:
    state = IncidentState(incident_id=real_incident_id, raw_trigger={"service": "checkout-service"})

    result = run_incident_workflow(state, llm_provider=MockProvider())

    # 1 real triage execution + 3 stub investigation-branch executions
    assert len(result.agent_execution_ids) == 4


def test_triage_failure_does_not_corrupt_the_rest_of_the_graph(real_incident_id: object) -> None:
    state = IncidentState(incident_id=real_incident_id, raw_trigger={})  # empty -> TriageInputError

    result = run_incident_workflow(state, llm_provider=MockProvider())

    assert result.triage_error is not None
    assert "raw_trigger is empty" in result.triage_error
    assert result.incident_context is None
    # the rest of the graph -- Milestone 5's existing failure-handling
    # behavior -- is unaffected by triage's own failure
    assert result.status is WorkflowStatus.COMPLETE
    assert len(result.findings) == 3


def test_disagreement_loop_still_works_with_the_real_triage_node(real_incident_id: object) -> None:
    state = IncidentState(
        incident_id=real_incident_id,
        raw_trigger={"service": "checkout-service"},
        force_low_confidence_until_iteration=1,
    )

    result = run_incident_workflow(state, llm_provider=MockProvider())

    assert result.triage_error is None
    assert result.investigation_iteration == 1
    assert len(result.hypotheses) == 2
    assert result.status is WorkflowStatus.COMPLETE
