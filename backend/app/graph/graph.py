"""Builds the incident investigation graph shape from docs/ARCHITECTURE.md §3.

Kept separate from the API layer -- this module only orchestrates the
node functions in app/graph/nodes.py. `build_graph` is the one place that
wires real infrastructure into each real node: an `LLMProvider` and a DB
session factory for `triage`/`rca`/`verification`/`action_planning`/
`final_report` (plus a `ScenarioEnvironment` for the investigation branches
and `verification`), and a DB session factory alone for `human_approval`
(no `LLMProvider` -- see app.services.approval_service's module
docstring). Every node is now real; only `disagreement_gate` stays a pure
stub with no infrastructure dependency at all, permanently -- see
app/graph/nodes.py's module docstring. See docs/DECISIONS.md ADR-020,
ADR-021, ADR-022, ADR-024, ADR-025, ADR-026, ADR-027, ADR-028.
"""

from collections.abc import Callable

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.graph.nodes import (
    disagreement_gate_node,
    evidence_aggregation_node,
    make_action_planning_node,
    make_final_report_node,
    make_human_approval_node,
    make_investigation_node,
    make_rca_node,
    make_triage_node,
    make_verification_node,
    prepare_reinvestigation_node,
    route_after_aggregation,
    route_after_disagreement_gate,
)
from app.graph.state import IncidentState
from app.llm import LLMProvider, get_llm_provider
from app.spe.base import ScenarioEnvironment
from app.spe.n_plus_one import NPlusOneScenario

INVESTIGATION_BRANCH_NODES = ("logs_investigation", "metrics_investigation", "deployment_investigation")


def build_graph(
    checkpointer: BaseCheckpointSaver | None = None,
    *,
    llm_provider: LLMProvider | None = None,
    scenario: ScenarioEnvironment | None = None,
    session_factory: Callable[[], Session] = SessionLocal,
) -> CompiledStateGraph:
    """`llm_provider` defaults to `get_llm_provider()` (Milestone 4's
    factory -- `MockProvider` unless `LLM_PROVIDER=gemini` is configured).
    `scenario` defaults to a fresh default-seed `NPlusOneScenario()`
    (Milestone 3) -- the only scenario that exists yet; which scenario an
    incident should be investigated against isn't part of the
    architecture yet (see docs/DECISIONS.md ADR-022). Tests should pass
    both explicitly rather than rely on the defaults, so test behavior
    doesn't silently change if `.env` changes or the default scenario's
    generation logic changes.
    """
    scenario = scenario or NPlusOneScenario()
    graph = StateGraph(IncidentState)

    resolved_llm = llm_provider or get_llm_provider()
    graph.add_node("triage", make_triage_node(resolved_llm, session_factory))
    graph.add_node(
        "logs_investigation",
        make_investigation_node("logs", llm=resolved_llm, scenario=scenario, session_factory=session_factory),
    )
    graph.add_node(
        "metrics_investigation",
        make_investigation_node(
            "metrics", llm=resolved_llm, scenario=scenario, session_factory=session_factory
        ),
    )
    graph.add_node(
        "deployment_investigation",
        make_investigation_node(
            "deployment", llm=resolved_llm, scenario=scenario, session_factory=session_factory
        ),
    )
    graph.add_node("evidence_aggregation", evidence_aggregation_node)
    graph.add_node("rca", make_rca_node(resolved_llm, session_factory))
    graph.add_node("disagreement_gate", disagreement_gate_node)
    graph.add_node("prepare_reinvestigation", prepare_reinvestigation_node)
    graph.add_node("verification", make_verification_node(resolved_llm, scenario, session_factory))
    graph.add_node("action_planning", make_action_planning_node(resolved_llm, session_factory))
    graph.add_node("human_approval", make_human_approval_node(session_factory))
    graph.add_node("final_report", make_final_report_node(resolved_llm, session_factory))

    graph.add_edge(START, "triage")

    # Fan-out: structurally parallel investigation branches.
    for node_name in INVESTIGATION_BRANCH_NODES:
        graph.add_edge("triage", node_name)
        graph.add_edge("prepare_reinvestigation", node_name)

    # Fan-in: evidence_aggregation waits for all active branches to finish.
    for node_name in INVESTIGATION_BRANCH_NODES:
        graph.add_edge(node_name, "evidence_aggregation")

    graph.add_conditional_edges(
        "evidence_aggregation",
        route_after_aggregation,
        {"rca": "rca", "terminal_failure": "final_report"},
    )

    graph.add_edge("rca", "disagreement_gate")

    graph.add_conditional_edges(
        "disagreement_gate",
        route_after_disagreement_gate,
        {"verification": "verification", "reinvestigate": "prepare_reinvestigation"},
    )

    graph.add_edge("verification", "action_planning")
    graph.add_edge("action_planning", "human_approval")
    graph.add_edge("human_approval", "final_report")
    graph.add_edge("final_report", END)

    return graph.compile(checkpointer=checkpointer)


def run_incident_workflow(
    state: IncidentState,
    *,
    checkpointer: BaseCheckpointSaver | None = None,
    thread_id: str | None = None,
    llm_provider: LLMProvider | None = None,
    scenario: ScenarioEnvironment | None = None,
    session_factory: Callable[[], Session] = SessionLocal,
) -> IncidentState:
    """Convenience wrapper: build, run to completion, and return a typed
    IncidentState (`.invoke()` itself returns a plain dict)."""
    compiled = build_graph(
        checkpointer=checkpointer, llm_provider=llm_provider, scenario=scenario, session_factory=session_factory
    )
    config = {"configurable": {"thread_id": thread_id or str(state.incident_id)}} if checkpointer else None
    result = compiled.invoke(state, config=config)
    return IncidentState.model_validate(result)
