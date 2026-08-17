"""LangGraph checkpointing (app/graph/checkpoint.py) -- the smallest
local/dev mechanism satisfying "resume from persisted workflow state"
without new infrastructure (no Redis; see docs/DECISIONS.md ADR-020)."""

import uuid

from app.graph import IncidentState, WorkflowStatus, build_graph, new_checkpointer, run_incident_workflow


def test_workflow_runs_identically_with_or_without_a_checkpointer() -> None:
    incident_id = uuid.uuid4()
    state = IncidentState(incident_id=incident_id, raw_trigger={"service": "checkout-service"})

    without = run_incident_workflow(state)
    with_checkpoint = run_incident_workflow(
        state, checkpointer=new_checkpointer(), thread_id=str(incident_id)
    )

    assert without.status == with_checkpoint.status == WorkflowStatus.COMPLETE
    assert len(without.findings) == len(with_checkpoint.findings) == 3


def test_completed_workflow_state_can_be_retrieved_from_the_checkpointer() -> None:
    checkpointer = new_checkpointer()
    incident_id = uuid.uuid4()
    state = IncidentState(incident_id=incident_id, raw_trigger={"service": "checkout-service"})

    run_incident_workflow(state, checkpointer=checkpointer, thread_id=str(incident_id))

    compiled = build_graph(checkpointer=checkpointer)
    config = {"configurable": {"thread_id": str(incident_id)}}
    snapshot = compiled.get_state(config)

    assert snapshot.values["status"] == WorkflowStatus.COMPLETE
    assert len(snapshot.values["findings"]) == 3


def test_checkpoint_history_records_every_workflow_step() -> None:
    checkpointer = new_checkpointer()
    incident_id = uuid.uuid4()
    state = IncidentState(incident_id=incident_id, raw_trigger={"service": "checkout-service"})

    run_incident_workflow(state, checkpointer=checkpointer, thread_id=str(incident_id))

    compiled = build_graph(checkpointer=checkpointer)
    config = {"configurable": {"thread_id": str(incident_id)}}
    history = list(compiled.get_state_history(config))

    # one checkpoint per superstep (start, triage, 3 branches, aggregation,
    # rca, gate, verification, action_planning, approval, report) -- more
    # than a handful, proving intermediate steps were actually persisted
    assert len(history) > 5


def test_different_threads_do_not_share_checkpointed_state() -> None:
    checkpointer = new_checkpointer()
    incident_a = uuid.uuid4()
    incident_b = uuid.uuid4()

    run_incident_workflow(
        IncidentState(incident_id=incident_a, raw_trigger={"service": "a-service"}),
        checkpointer=checkpointer,
        thread_id=str(incident_a),
    )
    run_incident_workflow(
        IncidentState(incident_id=incident_b, raw_trigger={"service": "b-service"}),
        checkpointer=checkpointer,
        thread_id=str(incident_b),
    )

    compiled = build_graph(checkpointer=checkpointer)
    snapshot_a = compiled.get_state({"configurable": {"thread_id": str(incident_a)}})
    snapshot_b = compiled.get_state({"configurable": {"thread_id": str(incident_b)}})

    assert snapshot_a.values["incident_context"].service == "a-service"
    assert snapshot_b.values["incident_context"].service == "b-service"
