"""Parallel investigation branches and evidence aggregation (including
partial aggregation when one branch fails)."""

import uuid

from app.graph import IncidentState, run_incident_workflow
from app.graph.state import BranchStatus


def _new_state(**kwargs: object) -> IncidentState:
    return IncidentState(incident_id=uuid.uuid4(), raw_trigger={"service": "checkout-service"}, **kwargs)


def test_all_three_branches_run_and_produce_independent_findings() -> None:
    result = run_incident_workflow(_new_state())

    assert result.logs_result is not None
    assert result.metrics_result is not None
    assert result.deployment_result is not None
    assert result.logs_result.status is BranchStatus.SUCCEEDED
    assert result.metrics_result.status is BranchStatus.SUCCEEDED
    assert result.deployment_result.status is BranchStatus.SUCCEEDED

    sources = {f.source for f in result.findings}
    assert sources == {"logs", "metrics", "deployment"}
    # independent: each branch's finding is distinguishable, not a shared object
    assert len({f.summary for f in result.findings}) == 3


def test_evidence_aggregation_collects_one_evidence_id_per_successful_branch() -> None:
    result = run_incident_workflow(_new_state())

    assert len(result.evidence_ids) == 3
    assert len(set(result.evidence_ids)) == 3  # all distinct


def test_partial_evidence_aggregation_when_one_branch_fails() -> None:
    result = run_incident_workflow(_new_state(force_branch_failures=["deployment"]))

    assert result.deployment_result.status is BranchStatus.FAILED
    assert result.logs_result.status is BranchStatus.SUCCEEDED
    assert result.metrics_result.status is BranchStatus.SUCCEEDED

    # partial results still aggregated -- the 2 successful findings, not 3
    assert len(result.findings) == 2
    assert {f.source for f in result.findings} == {"logs", "metrics"}
    assert len(result.evidence_ids) == 2
    assert len(result.errors) == 1
    assert "deployment" in result.errors[0]
