"""Graph construction and node ordering -- no Gemini, no network, no DB."""

import uuid

from app.graph import IncidentState, build_graph

EXPECTED_NODES = {
    "triage",
    "logs_investigation",
    "metrics_investigation",
    "deployment_investigation",
    "evidence_aggregation",
    "rca",
    "disagreement_gate",
    "prepare_reinvestigation",
    "verification",
    "action_planning",
    "human_approval",
    "final_report",
}

INVESTIGATION_NODES = {"logs_investigation", "metrics_investigation", "deployment_investigation"}


def _node_sequence(state: IncidentState) -> list[str]:
    compiled = build_graph()
    return [name for chunk in compiled.stream(state, stream_mode="updates") for name in chunk]


def test_graph_builds_with_every_expected_node() -> None:
    compiled = build_graph()

    node_names = set(compiled.get_graph().nodes.keys()) - {"__start__", "__end__"}

    assert node_names == EXPECTED_NODES


def test_node_ordering_for_the_agreement_path() -> None:
    state = IncidentState(incident_id=uuid.uuid4(), raw_trigger={"service": "checkout-service"})

    sequence = _node_sequence(state)

    assert sequence[0] == "triage"
    # investigation branches fire immediately after triage, before aggregation
    assert set(sequence[1:4]) == INVESTIGATION_NODES
    # linear tail after the fan-in, in exact relative order
    tail = [n for n in sequence if n not in INVESTIGATION_NODES and n != "triage"]
    assert tail == [
        "evidence_aggregation",
        "rca",
        "disagreement_gate",
        "verification",
        "action_planning",
        "human_approval",
        "final_report",
    ]


def test_node_ordering_includes_reinvestigation_loop_on_disagreement() -> None:
    state = IncidentState(
        incident_id=uuid.uuid4(),
        raw_trigger={"service": "checkout-service"},
        force_low_confidence_until_iteration=1,
    )

    sequence = _node_sequence(state)

    first_gate = sequence.index("disagreement_gate")
    assert sequence[first_gate + 1] == "prepare_reinvestigation"
    # after looping back, the investigation branches and aggregation/rca/gate
    # run a second time before finally reaching verification
    assert sequence.count("disagreement_gate") == 2
    assert sequence.count("rca") == 2
    assert sequence[-1] == "final_report"
