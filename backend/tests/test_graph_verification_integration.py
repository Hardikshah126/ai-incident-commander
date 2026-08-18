"""Graph-level integration: the real Verification Agent (Milestone 10)
wired into the full graph, downstream of the real Triage (Milestone 6),
investigation (Milestone 7), RCA (Milestone 8), and the unchanged
deterministic disagreement gate (Milestone 5/9). Uses `MockProvider`/
`coherent_provider` (no network, no Gemini key) and a real, committed
Incident row (`real_incident_id`, tests/conftest.py).
"""

import uuid
from collections.abc import Callable

from app.agents.verification import VerificationContent, VerificationStatus
from app.db.models import AgentName
from app.db.session import SessionLocal
from app.graph import IncidentState, WorkflowStatus, run_incident_workflow
from app.llm import LLMProviderUnavailableError, MockProvider
from app.repositories.agent_execution_repository import AgentExecutionRepository
from app.repositories.hypothesis_repository import HypothesisRepository
from app.spe.n_plus_one import NPlusOneScenario

REAL_SERVICE = "candidate-search-service"


def test_graph_reaches_confirmed_verification_traceable_to_db_rows(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    state = IncidentState(incident_id=real_incident_id, raw_trigger={"service": REAL_SERVICE})

    result = run_incident_workflow(
        state,
        llm_provider=coherent_provider(finding_confidence=0.9, service=REAL_SERVICE),
        scenario=NPlusOneScenario(),
    )

    assert result.status is WorkflowStatus.COMPLETE
    assert result.verification_error is None
    assert result.verification_result is not None
    assert result.verification_result.status is VerificationStatus.CONFIRMED
    assert result.verification_result.confirmed is True
    assert result.verification_result.unresolved is False
    assert result.verification_result.hypothesis_id == result.hypotheses[0].hypothesis_id
    assert len(result.verification_result.observation_ids) == 6
    assert len(result.verification_result.supporting_evidence_ids) >= 1

    with SessionLocal() as session:
        agent_executions = AgentExecutionRepository(session)
        hypotheses_repo = HypothesisRepository(session)

        executions = agent_executions.list_for_incident(real_incident_id)
        verification_execution = next(e for e in executions if e.agent_name is AgentName.VERIFICATION)
        assert verification_execution.id in result.agent_execution_ids
        tool_names = [tc.tool_name for tc in verification_execution.tool_calls]
        assert "spe.query_deployments" in tool_names
        assert tool_names.count("spe.query_metrics") == 4
        assert "llm.generate_structured" in tool_names

        hypothesis_row = hypotheses_repo.get(result.hypotheses[0].hypothesis_id)
        assert len(hypothesis_row.verification_results) == 1
        assert hypothesis_row.verification_results[0].outcome.value == "CONFIRMED"


def test_verification_failure_degrades_gracefully_without_crashing_the_graph(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    provider = coherent_provider(finding_confidence=0.9, service=REAL_SERVICE)
    original_generate_structured = provider.generate_structured

    def flaky_generate_structured(prompt: str, schema: type, *, system_prompt: str | None = None):
        if schema is VerificationContent:
            raise LLMProviderUnavailableError("gemini is down for verification")
        return original_generate_structured(prompt, schema, system_prompt=system_prompt)

    provider.generate_structured = flaky_generate_structured

    state = IncidentState(incident_id=real_incident_id, raw_trigger={"service": REAL_SERVICE})
    result = run_incident_workflow(state, llm_provider=provider, scenario=NPlusOneScenario())

    # the graph must not report successful verification after an internal failure
    assert result.status is WorkflowStatus.COMPLETE
    assert result.verification_error is not None
    assert "verification" in result.verification_error
    assert result.verification_result is not None
    assert result.verification_result.confirmed is False
    assert result.verification_result.unresolved is True
    assert result.verification_result.status is VerificationStatus.INCONCLUSIVE


def test_verification_is_never_invoked_when_disagreement_bound_forces_proceed(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    # persistent forced-low confidence -> the gate force-proceeds to
    # verification with disagreement still True; the real verification
    # agent must be skipped entirely in that case (no LLM call, no SPE
    # call, no AgentExecution row) -- see app.graph.nodes.make_verification_node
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
    assert result.disagreement is True
    assert result.verification_result is not None
    assert result.verification_result.unresolved is True
    assert result.verification_result.hypothesis_id is None

    with SessionLocal() as session:
        agent_executions = AgentExecutionRepository(session)
        executions = agent_executions.list_for_incident(real_incident_id)
        assert not any(e.agent_name is AgentName.VERIFICATION for e in executions)
