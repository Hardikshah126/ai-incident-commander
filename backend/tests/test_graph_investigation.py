"""Full three-agent investigation execution against real SPE data, and
evidence traceability all the way to the persisted DB rows.

Milestone 5's version of this file tested the stub investigation
branches' fixed behavior; as of Milestone 7 all three branches are real
agents (app.agents.logs_investigation / metrics_investigation /
deployment_investigation) querying the real N+1 scenario
(app.spe.n_plus_one), so this file now tests that integration instead.
Per-branch unit tests (tool retrieval, structured output, citation
validation) live in their own dedicated test files; this file is about
the pipeline as a whole and DB-level traceability.
"""

import uuid
from collections.abc import Callable

from app.db.session import SessionLocal
from app.graph import IncidentState, run_incident_workflow
from app.graph.state import BranchStatus
from app.llm import MockProvider
from app.repositories.agent_execution_repository import AgentExecutionRepository
from app.repositories.finding_repository import FindingRepository
from app.spe.n_plus_one import NPlusOneScenario

REAL_SERVICE = "candidate-search-service"  # the only service the N+1 scenario has data for


def _new_state(incident_id: uuid.UUID, **kwargs: object) -> IncidentState:
    return IncidentState(incident_id=incident_id, raw_trigger={"service": REAL_SERVICE}, **kwargs)


def test_all_three_branches_query_real_spe_data_and_produce_independent_findings(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    scenario = NPlusOneScenario()
    result = run_incident_workflow(
        _new_state(real_incident_id),
        llm_provider=coherent_provider(finding_confidence=0.9, service=REAL_SERVICE),
        scenario=scenario,
    )

    assert result.logs_result.status is BranchStatus.SUCCEEDED
    assert result.metrics_result.status is BranchStatus.SUCCEEDED
    assert result.deployment_result.status is BranchStatus.SUCCEEDED

    sources = {r.finding.source for r in (result.logs_result, result.metrics_result, result.deployment_result)}
    assert sources == {"logs", "metrics", "deployment"}

    # real data was actually retrieved -- not fabricated, cross-checked
    # directly against the same scenario instance the graph queried
    assert len(result.logs_result.evidence_ids) > 0
    assert len(result.logs_result.evidence_ids) == len(scenario.query_logs(service=REAL_SERVICE)[:20])
    assert len(result.metrics_result.evidence_ids) == 5  # one row per MetricName, always (see agent module)
    assert len(result.deployment_result.evidence_ids) == len(scenario.query_deployments(service=REAL_SERVICE))
    assert len(result.deployment_result.evidence_ids) >= 1  # the N+1 scenario always has exactly one deployment


def test_evidence_aggregation_collects_evidence_from_all_three_branches(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    result = run_incident_workflow(
        _new_state(real_incident_id),
        llm_provider=coherent_provider(finding_confidence=0.9, service=REAL_SERVICE),
        scenario=NPlusOneScenario(),
    )

    assert result.errors == []
    total_branch_evidence = (
        len(result.logs_result.evidence_ids)
        + len(result.metrics_result.evidence_ids)
        + len(result.deployment_result.evidence_ids)
    )
    assert len(result.evidence_ids) == total_branch_evidence
    assert len(result.findings) == 3


_TOOL_NAME_BY_BRANCH = {
    "logs": "spe.query_logs",
    "metrics": "spe.query_metrics",
    "deployment": "spe.query_deployments",
}
_AGENT_NAME_BY_BRANCH = {
    "logs": "LOGS_INVESTIGATION",
    "metrics": "METRICS_INVESTIGATION",
    "deployment": "DEPLOYMENT_INVESTIGATION",
}


def test_findings_and_evidence_are_traceable_to_persisted_db_rows(
    real_incident_id: uuid.UUID, coherent_provider: Callable[..., MockProvider]
) -> None:
    result = run_incident_workflow(
        _new_state(real_incident_id),
        llm_provider=coherent_provider(finding_confidence=0.9, service=REAL_SERVICE),
        scenario=NPlusOneScenario(),
    )

    with SessionLocal() as session:
        agent_executions = AgentExecutionRepository(session)
        findings_repo = FindingRepository(session)

        executions = agent_executions.list_for_incident(real_incident_id)
        agent_names = {e.agent_name.value for e in executions}
        assert {"TRIAGE", "LOGS_INVESTIGATION", "METRICS_INVESTIGATION", "DEPLOYMENT_INVESTIGATION"} <= agent_names

        for branch_result in (result.logs_result, result.metrics_result, result.deployment_result):
            branch = branch_result.branch

            # which agent execution produced this branch's result?
            execution = next(e for e in executions if e.agent_name.value == _AGENT_NAME_BY_BRANCH[branch])
            assert execution.id in result.agent_execution_ids

            # which tool calls did this agent make -- the SPE query that
            # retrieved the supporting data, and the LLM call that
            # interpreted it (both persisted; see the investigation
            # agents' `llm.generate_structured` instrumentation fix)?
            assert len(execution.tool_calls) == 2
            tool_names = {tc.tool_name for tc in execution.tool_calls}
            assert tool_names == {_TOOL_NAME_BY_BRANCH[branch], "llm.generate_structured"}

            # which finding did this agent produce, with what confidence?
            finding_row = findings_repo.get(branch_result.finding_id)
            assert finding_row is not None
            assert finding_row.agent_execution_id == execution.id
            assert finding_row.evidence_source == branch
            assert float(finding_row.confidence) == branch_result.finding.confidence
