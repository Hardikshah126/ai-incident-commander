"""Graph-level integration: the real Human Approval service (Milestone 12)
wired into the full graph, downstream of the real Action Planner
(Milestone 11). Uses `MockProvider`/`coherent_provider` (no network, no
Gemini key) for the upstream LLM-backed stages only -- the approval node
itself never calls an LLM. Real, committed Incident rows
(`real_incident_id`, tests/conftest.py).
"""

import uuid
from collections.abc import Callable

from app.db.models import ApprovalDecision
from app.db.session import SessionLocal
from app.graph import ApprovalStatus, IncidentState, WorkflowStatus, run_incident_workflow
from app.llm import MockProvider
from app.repositories.action_repository import ActionRepository
from app.services.approval_service import ApprovalDecisionRequest
from app.spe.n_plus_one import NPlusOneScenario

REAL_SERVICE = "candidate-search-service"


def test_graph_reaches_real_approval_node_and_stays_pending_without_a_decision(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    state = IncidentState(incident_id=real_incident_id, raw_trigger={"service": REAL_SERVICE})

    result = run_incident_workflow(
        state,
        llm_provider=coherent_provider(finding_confidence=0.9, service=REAL_SERVICE),
        scenario=NPlusOneScenario(),
    )

    assert result.status is WorkflowStatus.COMPLETE
    assert result.approval_status is ApprovalStatus.PENDING
    assert result.approval_error is None
    assert result.approval_id is None
    # final_report (still a stub) runs regardless of approval outcome
    assert result.final_report is not None


def test_graph_records_an_approved_decision_when_one_is_supplied(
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

    assert result.approval_status is ApprovalStatus.APPROVED
    assert result.approval_error is None
    assert result.approval_id is not None
    assert result.approval_timestamp is not None

    with SessionLocal() as session:
        actions_repo = ActionRepository(session)
        action = actions_repo.get_action(result.recommended_actions[0].action_id)
        assert len(action.approvals) == 1
        assert action.approvals[0].id == result.approval_id
        assert action.approvals[0].decision is ApprovalDecision.APPROVED


def test_graph_records_a_rejected_decision_with_reason(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    state = IncidentState(
        incident_id=real_incident_id,
        raw_trigger={"service": REAL_SERVICE},
        approval_decision_request=ApprovalDecisionRequest(
            decision=ApprovalDecision.REJECTED, rejection_reason="too risky right now"
        ),
    )

    result = run_incident_workflow(
        state,
        llm_provider=coherent_provider(finding_confidence=0.9, service=REAL_SERVICE),
        scenario=NPlusOneScenario(),
    )

    assert result.approval_status is ApprovalStatus.REJECTED
    assert result.rejection_reason == "too risky right now"


def test_escalation_action_cannot_be_approved_even_if_a_decision_is_supplied(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    # Persistent forced-low confidence -> disagreement never resolves ->
    # verification is skipped (unresolved/INCONCLUSIVE) -> action planning
    # deterministically escalates instead of recommending a remediation.
    # Even with an explicit APPROVED decision supplied, the escalation
    # action must not become approved: verification never confirmed
    # anything for it.
    state = IncidentState(
        incident_id=real_incident_id,
        raw_trigger={"service": REAL_SERVICE},
        force_low_confidence_until_iteration=999,
        max_investigation_iterations=1,
        approval_decision_request=ApprovalDecisionRequest(decision=ApprovalDecision.APPROVED),
    )

    result = run_incident_workflow(
        state,
        llm_provider=coherent_provider(finding_confidence=0.9, service=REAL_SERVICE),
        scenario=NPlusOneScenario(),
    )

    assert result.approval_status is ApprovalStatus.PENDING
    assert result.approval_error is not None
    assert "did not confirm" in result.approval_error


def test_missing_recommended_action_leaves_approval_pending_with_an_error(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    # Upstream action-planning failure (LLM failure on ActionPlanContent) ->
    # recommended_actions stays empty -> the approval node has nothing to
    # decide on, and must say so rather than silently succeeding.
    from app.agents.action_planner import ActionPlanContent
    from app.llm import LLMProviderUnavailableError

    provider = coherent_provider(finding_confidence=0.9, service=REAL_SERVICE)
    original_generate_structured = provider.generate_structured

    def flaky_generate_structured(prompt: str, schema: type, *, system_prompt: str | None = None):
        if schema is ActionPlanContent:
            raise LLMProviderUnavailableError("gemini is down for action planning")
        return original_generate_structured(prompt, schema, system_prompt=system_prompt)

    provider.generate_structured = flaky_generate_structured

    state = IncidentState(
        incident_id=real_incident_id,
        raw_trigger={"service": REAL_SERVICE},
        approval_decision_request=ApprovalDecisionRequest(decision=ApprovalDecision.APPROVED),
    )
    result = run_incident_workflow(state, llm_provider=provider, scenario=NPlusOneScenario())

    assert result.recommended_actions == []
    assert result.approval_status is ApprovalStatus.PENDING
    assert result.approval_error is not None
    assert "no recommended action" in result.approval_error
    assert result.status is WorkflowStatus.COMPLETE
