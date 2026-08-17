"""LangGraph checkpointing (app/graph/checkpoint.py) -- the smallest
local/dev mechanism satisfying "resume from persisted workflow state"
without new infrastructure (no Redis; see docs/DECISIONS.md ADR-020).

All three investigation branches are real, persistence-touching agents as
of Milestone 7 (same as triage since Milestone 6), so every test that
needs them to actually succeed uses a real, committed Incident row
(`real_incident_id`) and a coherent provider (`coherent_provider`) -- see
tests/conftest.py.
"""

import uuid
from collections.abc import Callable

from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.agents.triage import Severity, TriageResult
from app.db.models import Incident
from app.graph import IncidentState, WorkflowStatus, build_graph, new_checkpointer, run_incident_workflow
from app.llm import MockProvider
from app.repositories.incident_repository import IncidentRepository


def test_workflow_runs_identically_with_or_without_a_checkpointer(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    state = IncidentState(incident_id=real_incident_id, raw_trigger={"service": "checkout-service"})

    without = run_incident_workflow(state, llm_provider=coherent_provider(finding_confidence=0.9))
    with_checkpoint = run_incident_workflow(
        state,
        checkpointer=new_checkpointer(),
        thread_id=str(real_incident_id),
        llm_provider=coherent_provider(finding_confidence=0.9),
    )

    assert without.status == with_checkpoint.status == WorkflowStatus.COMPLETE
    assert len(without.findings) == len(with_checkpoint.findings) == 3


def test_completed_workflow_state_can_be_retrieved_from_the_checkpointer(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    checkpointer = new_checkpointer()
    state = IncidentState(incident_id=real_incident_id, raw_trigger={"service": "checkout-service"})

    run_incident_workflow(
        state,
        checkpointer=checkpointer,
        thread_id=str(real_incident_id),
        llm_provider=coherent_provider(finding_confidence=0.9),
    )

    compiled = build_graph(checkpointer=checkpointer)
    config = {"configurable": {"thread_id": str(real_incident_id)}}
    snapshot = compiled.get_state(config)

    assert snapshot.values["status"] == WorkflowStatus.COMPLETE
    assert len(snapshot.values["findings"]) == 3


def test_checkpoint_history_records_every_workflow_step(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    checkpointer = new_checkpointer()
    state = IncidentState(incident_id=real_incident_id, raw_trigger={"service": "checkout-service"})

    run_incident_workflow(
        state,
        checkpointer=checkpointer,
        thread_id=str(real_incident_id),
        llm_provider=coherent_provider(finding_confidence=0.9),
    )

    compiled = build_graph(checkpointer=checkpointer)
    config = {"configurable": {"thread_id": str(real_incident_id)}}
    history = list(compiled.get_state_history(config))

    # one checkpoint per superstep (start, triage, 3 branches, aggregation,
    # rca, gate, verification, action_planning, approval, report) -- more
    # than a handful, proving intermediate steps were actually persisted
    assert len(history) > 5


def test_different_threads_do_not_share_checkpointed_state(db_engine: Engine) -> None:
    # incident_context is now the real Triage Agent's output (Milestone
    # 6), which requires a real, committed Incident row (triage opens its
    # own DB session per call, independent of any test transaction) --
    # two here, created and cleaned up directly since `real_incident_id`
    # only provides one per test.
    with Session(bind=db_engine) as session:
        incident_a = IncidentRepository(session).create(title="thread a", raw_trigger={})
        incident_b = IncidentRepository(session).create(title="thread b", raw_trigger={})
        session.commit()
        incident_a_id, incident_b_id = incident_a.id, incident_b.id

    try:
        checkpointer = new_checkpointer()
        result_a = TriageResult(
            severity=Severity.LOW,
            affected_service="a-service",
            summary="s",
            suspected_impact="s",
            investigation_plan=[],
            confidence=0.5,
            reasoning_summary="s",
        )
        result_b = result_a.model_copy(update={"affected_service": "b-service"})

        run_incident_workflow(
            IncidentState(incident_id=incident_a_id, raw_trigger={"service": "a-service"}),
            checkpointer=checkpointer,
            thread_id=str(incident_a_id),
            llm_provider=MockProvider(next_data=result_a),
        )
        run_incident_workflow(
            IncidentState(incident_id=incident_b_id, raw_trigger={"service": "b-service"}),
            checkpointer=checkpointer,
            thread_id=str(incident_b_id),
            llm_provider=MockProvider(next_data=result_b),
        )

        compiled = build_graph(checkpointer=checkpointer)
        snapshot_a = compiled.get_state({"configurable": {"thread_id": str(incident_a_id)}})
        snapshot_b = compiled.get_state({"configurable": {"thread_id": str(incident_b_id)}})

        assert snapshot_a.values["incident_context"].affected_service == "a-service"
        assert snapshot_b.values["incident_context"].affected_service == "b-service"
    finally:
        with Session(bind=db_engine) as session:
            for incident_id in (incident_a_id, incident_b_id):
                incident = session.get(Incident, incident_id)
                if incident is not None:
                    session.delete(incident)
            session.commit()
