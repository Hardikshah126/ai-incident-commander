"""Graph-level integration: the real RCA Agent (Milestone 8) wired into
the full graph, downstream of the real Triage (Milestone 6) and
investigation (Milestone 7) agents. Uses `MockProvider`/`coherent_provider`
(no network, no Gemini key) and a real, committed Incident row
(`real_incident_id`, tests/conftest.py) -- `make_rca_node` opens its own
session per call, same as every other real node.
"""

import uuid
from collections.abc import Callable

from app.agents.rca import RCAResultContent
from app.db.models import AgentName
from app.db.session import SessionLocal
from app.graph import IncidentState, WorkflowStatus, run_incident_workflow
from app.llm import LLMProviderUnavailableError, MockProvider
from app.repositories.agent_execution_repository import AgentExecutionRepository
from app.repositories.hypothesis_repository import HypothesisRepository
from app.spe.n_plus_one import NPlusOneScenario

REAL_SERVICE = "candidate-search-service"


def test_graph_produces_persisted_hypotheses_traceable_to_db_rows(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    state = IncidentState(incident_id=real_incident_id, raw_trigger={"service": REAL_SERVICE})

    result = run_incident_workflow(
        state,
        llm_provider=coherent_provider(finding_confidence=0.9, service=REAL_SERVICE),
        scenario=NPlusOneScenario(),
    )

    assert result.status is WorkflowStatus.COMPLETE
    assert result.rca_error is None
    assert len(result.hypotheses) == 1
    state_hypothesis = result.hypotheses[0]

    with SessionLocal() as session:
        agent_executions = AgentExecutionRepository(session)
        hypotheses_repo = HypothesisRepository(session)

        executions = agent_executions.list_for_incident(real_incident_id)
        rca_execution = next(e for e in executions if e.agent_name is AgentName.ROOT_CAUSE_ANALYSIS)
        assert rca_execution.id in result.agent_execution_ids
        assert len(rca_execution.tool_calls) == 1
        assert rca_execution.tool_calls[0].tool_name == "llm.generate_structured"

        db_hypotheses = hypotheses_repo.list_for_incident(real_incident_id)
        assert len(db_hypotheses) == 1
        assert db_hypotheses[0].id == state_hypothesis.hypothesis_id
        assert db_hypotheses[0].description == state_hypothesis.description
        assert float(db_hypotheses[0].confidence) == state_hypothesis.confidence

        # the coherent provider always cites whatever real evidence its
        # own RCA prompt actually showed it -- with a matching service,
        # every branch has real evidence, so the hypothesis should have
        # at least one validated supporting link, not zero.
        hypothesis_row = hypotheses_repo.get(state_hypothesis.hypothesis_id)
        assert len(hypothesis_row.evidence_links) >= 1


def test_rca_failure_degrades_gracefully_without_crashing_the_graph(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    provider = coherent_provider(finding_confidence=0.9)
    original_generate_structured = provider.generate_structured

    def flaky_generate_structured(prompt: str, schema: type, *, system_prompt: str | None = None):
        if schema is RCAResultContent:
            raise LLMProviderUnavailableError("gemini is down for rca")
        return original_generate_structured(prompt, schema, system_prompt=system_prompt)

    provider.generate_structured = flaky_generate_structured

    state = IncidentState(incident_id=real_incident_id, raw_trigger={"service": "checkout-service"})
    result = run_incident_workflow(state, llm_provider=provider)

    # every RCA pass fails -> the bounded loop still terminates cleanly
    # rather than crashing or hanging
    assert result.status is WorkflowStatus.COMPLETE
    assert result.rca_error is not None
    assert "rca" in result.rca_error
    assert result.hypotheses == []
    assert result.investigation_iteration == result.max_investigation_iterations
    assert result.verification_result is not None
    assert result.verification_result.unresolved is True
