"""Graph-level integration: the real Triage Agent wired into the full
graph (Milestone 6). As of Milestone 7 the three investigation branches
are real agents too, so every test here uses a real, committed Incident
row (`real_incident_id`) and a coherent provider (`coherent_provider`,
tests/conftest.py) for reliable, deterministic confidence-driven routing.
"""

import uuid
from collections.abc import Callable

from app.agents.triage import Severity, TriageResult
from app.graph import IncidentState, WorkflowStatus, run_incident_workflow
from app.llm import MockProvider


def test_graph_still_completes_successfully_with_the_real_triage_node(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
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
    # next_data is one-shot: triage (which runs first) consumes this exact
    # canned TriageResult; the investigation agents' later calls fall
    # through to the coherent provider's own reliable FindingContent.
    provider = coherent_provider(finding_confidence=0.9)
    provider.next_data = canned

    result = run_incident_workflow(state, llm_provider=provider)

    assert result.status is WorkflowStatus.COMPLETE
    assert result.triage_error is None
    assert result.incident_context == canned
    assert len(result.findings) == 3
    assert result.verification_result is not None
    assert result.verification_result.confirmed is True


def test_graph_state_includes_the_real_triage_agent_execution_id(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    state = IncidentState(incident_id=real_incident_id, raw_trigger={"service": "checkout-service"})

    result = run_incident_workflow(state, llm_provider=coherent_provider(finding_confidence=0.9))

    # 1 real triage execution + 3 real investigation-branch executions + 1 real rca
    # execution + 1 real verification execution + 1 real action-planning execution +
    # 1 real final-report execution
    assert len(result.agent_execution_ids) == 8


def test_triage_failure_does_not_corrupt_the_rest_of_the_graph(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    state = IncidentState(incident_id=real_incident_id, raw_trigger={})  # empty -> TriageInputError

    result = run_incident_workflow(state, llm_provider=coherent_provider(finding_confidence=0.9))

    assert result.triage_error is not None
    assert "raw_trigger is empty" in result.triage_error
    assert result.incident_context is None
    # the rest of the graph -- the existing failure-handling behavior --
    # is unaffected by triage's own failure; investigation branches don't
    # depend on incident_context being set (they degrade to querying with
    # no service filter, per app.agents.*_investigation)
    assert result.status is WorkflowStatus.COMPLETE
    assert len(result.findings) == 3


def test_disagreement_loop_still_works_with_the_real_triage_node(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    state = IncidentState(
        incident_id=real_incident_id,
        raw_trigger={"service": "checkout-service"},
        force_low_confidence_until_iteration=1,
    )

    result = run_incident_workflow(state, llm_provider=coherent_provider(finding_confidence=0.9))

    assert result.triage_error is None
    assert result.investigation_iteration == 1
    assert len(result.hypotheses) == 2
    assert result.status is WorkflowStatus.COMPLETE
