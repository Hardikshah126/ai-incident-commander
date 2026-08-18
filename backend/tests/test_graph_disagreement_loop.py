"""Agreement path, disagreement path, and the bounded reinvestigation loop.

`force_low_confidence_until_iteration` is a test-only control on
IncidentState (app/graph/state.py) -- the real `rca` node (Milestone 8)
still always runs for real (real hypotheses, real persistence), but
`app.graph.nodes.make_rca_node` overrides the *routing* confidence
afterward when this control is active, so the disagreement gate can be
driven deterministically regardless of what confidence value the real
RCA agent's hypotheses carry. All three investigation branches (Milestone
7) and RCA (Milestone 8) are real agents, so every test here needs a
real, committed Incident row (`real_incident_id`) and a coherent provider
(`coherent_provider`) so they reliably succeed (real agents persist an
AgentExecution per call, which needs a real Incident to satisfy the FK)
-- see tests/conftest.py.
"""

import uuid
from collections.abc import Callable

from app.graph import IncidentState, WorkflowStatus, run_incident_workflow
from app.llm import MockProvider


def _new_state(incident_id: uuid.UUID, **kwargs: object) -> IncidentState:
    return IncidentState(incident_id=incident_id, raw_trigger={"service": "checkout-service"}, **kwargs)


def test_agreement_path_never_loops(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    result = run_incident_workflow(
        _new_state(real_incident_id), llm_provider=coherent_provider(finding_confidence=0.9)
    )

    assert result.disagreement is False
    assert result.investigation_iteration == 0
    assert len(result.hypotheses) == 1
    assert result.verification_result.confirmed is True
    assert result.verification_result.unresolved is False


def test_disagreement_path_routes_back_to_investigation_and_resolves(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    # low confidence for iteration 0 only -> exactly one loop-back, then
    # resolves on iteration 1 (force_low overrides the *routing* confidence
    # make_rca_node derives on iteration 0 only -- RCA itself always runs
    # for real on every pass, so its own hypotheses' own reported
    # confidence (0.9, from the coherent provider) is independent of the
    # forced-low routing override; see make_rca_node's docstring and
    # docs/DECISIONS.md ADR-024).
    result = run_incident_workflow(
        _new_state(real_incident_id, force_low_confidence_until_iteration=1),
        llm_provider=coherent_provider(finding_confidence=0.9),
    )

    assert result.investigation_iteration == 1
    assert len(result.hypotheses) == 2  # one RCA pass per investigation pass
    assert result.disagreement is False  # resolved by the time verification runs
    assert result.verification_result.confirmed is True
    assert result.verification_result.unresolved is False
    assert result.status is WorkflowStatus.COMPLETE


def test_disagreement_loop_is_bounded_at_max_investigation_iterations(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    # persistent disagreement (never resolves) -- must not loop forever
    result = run_incident_workflow(
        _new_state(real_incident_id, force_low_confidence_until_iteration=999, max_investigation_iterations=2),
        llm_provider=coherent_provider(finding_confidence=0.9),
    )

    assert result.investigation_iteration == 2  # stopped exactly at the bound
    assert len(result.hypotheses) == 3  # initial pass + 2 retries, then stop
    assert result.disagreement is True
    assert result.status is WorkflowStatus.COMPLETE  # still terminates cleanly


def test_max_iteration_forces_verification_with_explicit_unresolved_state(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    result = run_incident_workflow(
        _new_state(real_incident_id, force_low_confidence_until_iteration=999, max_investigation_iterations=1),
        llm_provider=coherent_provider(finding_confidence=0.9),
    )

    assert result.verification_result is not None
    assert result.verification_result.confirmed is False
    assert result.verification_result.unresolved is True
    assert "insufficient confidence" in result.verification_result.summary
    assert "unresolved disagreement" in result.verification_result.summary


def test_loop_bound_is_configurable_and_respected(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    result_bound_0 = run_incident_workflow(
        _new_state(real_incident_id, force_low_confidence_until_iteration=999, max_investigation_iterations=0),
        llm_provider=coherent_provider(finding_confidence=0.9),
    )
    result_bound_3 = run_incident_workflow(
        _new_state(real_incident_id, force_low_confidence_until_iteration=999, max_investigation_iterations=3),
        llm_provider=coherent_provider(finding_confidence=0.9),
    )

    assert result_bound_0.investigation_iteration == 0  # no retries at all
    assert result_bound_3.investigation_iteration == 3
