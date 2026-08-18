"""Graph-level integration: the real Action Planner (Milestone 11) wired
into the full graph, downstream of the real Verification Agent
(Milestone 10). Uses `MockProvider`/`coherent_provider` (no network, no
Gemini key) and a real, committed Incident row (`real_incident_id`,
tests/conftest.py).
"""

import uuid
from collections.abc import Callable

from app.agents.action_planner import ActionPlanContent, ESCALATE_DESCRIPTION
from app.db.models import AgentName, RiskLevel
from app.db.session import SessionLocal
from app.graph import ApprovalStatus, IncidentState, WorkflowStatus, run_incident_workflow
from app.llm import LLMProviderUnavailableError, MockProvider
from app.repositories.action_repository import ActionRepository
from app.repositories.agent_execution_repository import AgentExecutionRepository
from app.spe.n_plus_one import NPlusOneScenario

REAL_SERVICE = "candidate-search-service"


def test_graph_produces_a_persisted_action_traceable_to_db_rows_on_the_agreement_path(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    state = IncidentState(incident_id=real_incident_id, raw_trigger={"service": REAL_SERVICE})

    result = run_incident_workflow(
        state,
        llm_provider=coherent_provider(finding_confidence=0.9, service=REAL_SERVICE),
        scenario=NPlusOneScenario(),
    )

    assert result.status is WorkflowStatus.COMPLETE
    assert result.action_planning_error is None
    assert len(result.recommended_actions) == 1
    action = result.recommended_actions[0]
    assert action.risk_level is RiskLevel.LOW
    assert action.requires_human_approval is True
    # No decision was supplied (state.approval_decision_request is None) --
    # the real human_approval node (Milestone 12) never auto-approves.
    assert result.approval_status is ApprovalStatus.PENDING
    assert result.approval_error is None

    with SessionLocal() as session:
        agent_executions = AgentExecutionRepository(session)
        actions_repo = ActionRepository(session)

        executions = agent_executions.list_for_incident(real_incident_id)
        action_execution = next(e for e in executions if e.agent_name is AgentName.ACTION_PLANNING)
        assert action_execution.id in result.agent_execution_ids
        tool_names = [tc.tool_name for tc in action_execution.tool_calls]
        assert "llm.generate_structured" in tool_names

        db_action = actions_repo.get_action(action.action_id)
        assert db_action is not None
        assert db_action.description == action.action
        assert db_action.risk_level is RiskLevel.LOW
        assert db_action.requires_human_approval is True


def test_action_planning_failure_degrades_gracefully_without_crashing_the_graph(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    provider = coherent_provider(finding_confidence=0.9, service=REAL_SERVICE)
    original_generate_structured = provider.generate_structured

    def flaky_generate_structured(prompt: str, schema: type, *, system_prompt: str | None = None):
        if schema is ActionPlanContent:
            raise LLMProviderUnavailableError("gemini is down for action planning")
        return original_generate_structured(prompt, schema, system_prompt=system_prompt)

    provider.generate_structured = flaky_generate_structured

    state = IncidentState(incident_id=real_incident_id, raw_trigger={"service": REAL_SERVICE})
    result = run_incident_workflow(state, llm_provider=provider, scenario=NPlusOneScenario())

    assert result.status is WorkflowStatus.COMPLETE
    assert result.action_planning_error is not None
    assert "action_planning" in result.action_planning_error
    # the graph must not report a successful plan after an internal failure
    assert result.recommended_actions == []


def test_unresolved_disagreement_produces_a_safe_escalation_action_not_a_remediation(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    # persistent forced-low confidence -> verification is skipped
    # (unresolved), so action planning must also escalate deterministically
    # rather than recommend any remediation
    state = IncidentState(
        incident_id=real_incident_id,
        raw_trigger={"service": REAL_SERVICE},
        force_low_confidence_until_iteration=999,
        max_investigation_iterations=1,
    )

    result = run_incident_workflow(
        state,
        llm_provider=coherent_provider(finding_confidence=0.9, service=REAL_SERVICE),
        scenario=NPlusOneScenario(),
    )

    assert result.status is WorkflowStatus.COMPLETE
    assert len(result.recommended_actions) == 1
    action = result.recommended_actions[0]
    assert action.action == ESCALATE_DESCRIPTION
    assert action.risk_level is RiskLevel.SAFE
    assert action.requires_human_approval is False
