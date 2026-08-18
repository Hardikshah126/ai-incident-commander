"""Unit tests for the Root Cause Analysis Agent (app/agents/rca.py) --
`run_rca_analysis`/`build_evidence_package` called directly, not through
the graph. Real Postgres (never mocked); real, persisted Findings/Evidence
are set up via the real Milestone 7 investigation agents so RCA reasons
over genuinely persisted data, exactly as it would in production; only the
LLM boundary uses `MockProvider`.
"""

import uuid

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.agents.finding import FindingContent
from app.agents.logs_investigation import run_logs_investigation
from app.agents.rca import (
    MAX_CONFIDENCE_WITHOUT_SUPPORTING_EVIDENCE,
    InvestigationBranchOutcome,
    RCAHypothesis,
    RCAHypothesisContent,
    RCAResultContent,
    build_evidence_package,
    run_rca_analysis,
)
from app.db.models import AgentName, EvidenceRelationship, ExecutionStatus, HypothesisStatus
from app.llm import LLMMalformedResponseError, LLMProviderUnavailableError, MockProvider
from app.repositories.agent_execution_repository import AgentExecutionRepository
from app.repositories.evidence_repository import EvidenceRepository
from app.repositories.finding_repository import FindingRepository
from app.repositories.hypothesis_repository import HypothesisRepository
from app.repositories.incident_repository import IncidentRepository
from app.spe.n_plus_one import NPlusOneScenario


def _setup(db_session: Session):
    incident = IncidentRepository(db_session).create(
        title="t", raw_trigger={"service": "candidate-search-service"}
    )
    return (
        incident.id,
        AgentExecutionRepository(db_session),
        EvidenceRepository(db_session),
        FindingRepository(db_session),
        HypothesisRepository(db_session),
    )


def _make_logs_finding(
    incident_id: uuid.UUID,
    agent_executions: AgentExecutionRepository,
    evidence: EvidenceRepository,
    findings: FindingRepository,
    *,
    evidence_refs: list[str],
) -> uuid.UUID:
    """Produce a real, persisted logs Finding (with real, persisted
    Evidence rows behind it) via the real Milestone 7 agent -- so RCA
    tests reason over genuinely persisted data, not synthetic rows."""
    canned = FindingContent(
        summary="elevated error-rate log entries observed",
        confidence=0.8,
        evidence_refs=evidence_refs,
        reasoning_summary="s",
    )
    outcome = run_logs_investigation(
        incident_id=incident_id,
        triage_result=None,
        scenario=NPlusOneScenario(),
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        evidence=evidence,
        findings=findings,
    )
    return outcome.finding_id


# --- 1. structured output schema validation --------------------------------


def test_rca_hypothesis_content_rejects_out_of_range_confidence() -> None:
    with pytest.raises(ValidationError):
        RCAHypothesisContent(description="d", confidence=1.5, reasoning_summary="r")


def test_rca_result_content_requires_at_least_one_hypothesis() -> None:
    with pytest.raises(ValidationError):
        RCAResultContent(hypotheses=[], overall_confidence=0.5, disagreement=False)


def test_rca_types_have_no_root_cause_bypass_field() -> None:
    # structural guarantee: no field lets the model (or the app) assert a
    # single authoritative root cause outside the hypothesis list itself
    assert "root_cause" not in RCAHypothesisContent.model_fields
    assert "root_cause" not in RCAResultContent.model_fields
    assert "root_cause" not in RCAHypothesis.model_fields


# --- 2. multiple competing hypotheses ---------------------------------------


def test_multiple_competing_hypotheses_are_all_persisted(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings, hypotheses = _setup(db_session)
    finding_id = _make_logs_finding(incident_id, agent_executions, evidence, findings, evidence_refs=["E1"])
    branch_outcomes = [InvestigationBranchOutcome(branch="logs", succeeded=True, finding_id=finding_id, error=None)]
    canned = RCAResultContent(
        hypotheses=[
            RCAHypothesisContent(description="hypothesis A", confidence=0.9, reasoning_summary="r"),
            RCAHypothesisContent(description="hypothesis B", confidence=0.4, reasoning_summary="r"),
            RCAHypothesisContent(description="hypothesis C", confidence=0.1, reasoning_summary="r"),
        ],
        overall_confidence=0.9,
        disagreement=True,
    )

    outcome = run_rca_analysis(
        incident_id=incident_id,
        triage_result=None,
        branch_outcomes=branch_outcomes,
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        findings=findings,
        evidence=evidence,
        hypotheses=hypotheses,
    )

    assert len(outcome.hypotheses) == 3
    persisted_rows = hypotheses.list_for_incident(incident_id)
    assert len(persisted_rows) == 3
    assert {row.description for row in persisted_rows} == {"hypothesis A", "hypothesis B", "hypothesis C"}


# --- 3/5/6. evidence citation + hypothesis + relationship persistence ------


def test_valid_supporting_citation_links_and_persists(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings, hypotheses = _setup(db_session)
    finding_id = _make_logs_finding(
        incident_id, agent_executions, evidence, findings, evidence_refs=["E1", "E2"]
    )
    branch_outcomes = [InvestigationBranchOutcome(branch="logs", succeeded=True, finding_id=finding_id, error=None)]

    packages, label_to_id = build_evidence_package(branch_outcomes, findings, evidence)
    first_label = packages[0].evidence[0].label
    canned = RCAResultContent(
        hypotheses=[
            RCAHypothesisContent(
                description="a hypothesis supported by real evidence",
                confidence=0.85,
                supporting_evidence_refs=[first_label],
                reasoning_summary="r",
            )
        ],
        overall_confidence=0.85,
        disagreement=False,
    )

    outcome = run_rca_analysis(
        incident_id=incident_id,
        triage_result=None,
        branch_outcomes=branch_outcomes,
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        findings=findings,
        evidence=evidence,
        hypotheses=hypotheses,
    )

    persisted = outcome.hypotheses[0]
    assert persisted.confidence == 0.85  # not clamped -- real supporting evidence exists
    assert persisted.supporting_evidence_ids == [label_to_id[first_label]]

    hypothesis_row = hypotheses.get(persisted.hypothesis_id)
    assert hypothesis_row is not None
    assert hypothesis_row.description == "a hypothesis supported by real evidence"
    assert hypothesis_row.status is HypothesisStatus.PROPOSED
    links = {(link.evidence_id, link.relationship_type) for link in hypothesis_row.evidence_links}
    assert links == {(label_to_id[first_label], EvidenceRelationship.SUPPORTING)}


# --- 4/11. hallucinated / missing evidence reference handling --------------


def test_hallucinated_evidence_reference_is_dropped_not_persisted(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings, hypotheses = _setup(db_session)
    finding_id = _make_logs_finding(incident_id, agent_executions, evidence, findings, evidence_refs=["E1"])
    branch_outcomes = [InvestigationBranchOutcome(branch="logs", succeeded=True, finding_id=finding_id, error=None)]
    canned = RCAResultContent(
        hypotheses=[
            RCAHypothesisContent(
                description="hypothesis citing evidence that was never shown to it",
                confidence=0.95,
                supporting_evidence_refs=["RE999", "not-a-real-label"],
                reasoning_summary="r",
            )
        ],
        overall_confidence=0.95,
        disagreement=False,
    )

    outcome = run_rca_analysis(
        incident_id=incident_id,
        triage_result=None,
        branch_outcomes=branch_outcomes,
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        findings=findings,
        evidence=evidence,
        hypotheses=hypotheses,
    )

    persisted = outcome.hypotheses[0]
    assert persisted.supporting_evidence_ids == []
    hypothesis_row = hypotheses.get(persisted.hypothesis_id)
    assert hypothesis_row.evidence_links == []
    # a hallucinated/invalid reference means no *validated* supporting
    # evidence -- the model's self-reported 0.95 must not survive
    assert persisted.confidence <= MAX_CONFIDENCE_WITHOUT_SUPPORTING_EVIDENCE


def test_no_supporting_refs_at_all_is_clamped_the_same_as_hallucinated(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings, hypotheses = _setup(db_session)
    finding_id = _make_logs_finding(incident_id, agent_executions, evidence, findings, evidence_refs=["E1"])
    branch_outcomes = [InvestigationBranchOutcome(branch="logs", succeeded=True, finding_id=finding_id, error=None)]
    canned = RCAResultContent(
        hypotheses=[RCAHypothesisContent(description="an unsupported guess", confidence=0.8, reasoning_summary="r")],
        overall_confidence=0.8,
        disagreement=False,
    )

    outcome = run_rca_analysis(
        incident_id=incident_id,
        triage_result=None,
        branch_outcomes=branch_outcomes,
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        findings=findings,
        evidence=evidence,
        hypotheses=hypotheses,
    )

    assert outcome.hypotheses[0].confidence <= MAX_CONFIDENCE_WITHOUT_SUPPORTING_EVIDENCE


# --- 7. RCA AgentExecution persistence --------------------------------------


def test_rca_agent_execution_persists_tool_call_with_model_and_usage(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings, hypotheses = _setup(db_session)
    finding_id = _make_logs_finding(incident_id, agent_executions, evidence, findings, evidence_refs=["E1"])
    branch_outcomes = [InvestigationBranchOutcome(branch="logs", succeeded=True, finding_id=finding_id, error=None)]
    canned = RCAResultContent(
        hypotheses=[RCAHypothesisContent(description="h", confidence=0.5, reasoning_summary="r")],
        overall_confidence=0.5,
        disagreement=False,
    )

    outcome = run_rca_analysis(
        incident_id=incident_id,
        triage_result=None,
        branch_outcomes=branch_outcomes,
        llm=MockProvider(next_data=canned, model="mock-gemini-2.0-flash"),
        agent_executions=agent_executions,
        findings=findings,
        evidence=evidence,
        hypotheses=hypotheses,
    )

    execution = agent_executions.get(outcome.execution_id)
    assert execution.status is ExecutionStatus.SUCCEEDED
    assert execution.agent_name is AgentName.ROOT_CAUSE_ANALYSIS
    tool_calls = list(execution.tool_calls)
    assert len(tool_calls) == 1
    assert tool_calls[0].tool_name == "llm.generate_structured"
    assert tool_calls[0].output["model"] == "mock-gemini-2.0-flash"
    assert tool_calls[0].output["result"]["hypotheses"][0]["description"] == "h"


# --- 8. evidence package construction is bounded and deterministic --------


def test_evidence_package_only_includes_what_was_actually_cited(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings, hypotheses = _setup(db_session)
    cited_finding_id = _make_logs_finding(
        incident_id, agent_executions, evidence, findings, evidence_refs=["E1"]
    )
    # a second, real, persisted finding for the same incident that is
    # deliberately NOT included in branch_outcomes below
    _make_logs_finding(incident_id, agent_executions, evidence, findings, evidence_refs=["E1", "E2"])

    branch_outcomes = [
        InvestigationBranchOutcome(branch="logs", succeeded=True, finding_id=cited_finding_id, error=None)
    ]
    packages, label_to_id = build_evidence_package(branch_outcomes, findings, evidence)

    assert len(packages) == 1
    assert packages[0].finding_id == cited_finding_id
    # only the cited finding's own evidence appears -- exactly 1 row
    # (evidence_refs=["E1"]), never the second finding's rows, never a
    # broader database scan
    assert len(packages[0].evidence) == 1
    assert len(label_to_id) == 1


# --- 9. missing evidence handling (failed branch) ---------------------------


def test_missing_evidence_for_a_failed_branch_does_not_crash_rca(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings, hypotheses = _setup(db_session)
    finding_id = _make_logs_finding(incident_id, agent_executions, evidence, findings, evidence_refs=["E1"])
    branch_outcomes = [
        InvestigationBranchOutcome(branch="logs", succeeded=True, finding_id=finding_id, error=None),
        InvestigationBranchOutcome(branch="metrics", succeeded=False, finding_id=None, error="metrics: llm down"),
    ]
    canned = RCAResultContent(
        hypotheses=[RCAHypothesisContent(description="h", confidence=0.5, reasoning_summary="r")],
        unresolved_questions=["metrics data was never collected for this incident"],
        overall_confidence=0.5,
        disagreement=False,
    )

    outcome = run_rca_analysis(
        incident_id=incident_id,
        triage_result=None,
        branch_outcomes=branch_outcomes,
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        findings=findings,
        evidence=evidence,
        hypotheses=hypotheses,
    )

    assert len(outcome.hypotheses) == 1
    assert outcome.unresolved_questions == ["metrics data was never collected for this incident"]

    packages, _ = build_evidence_package(branch_outcomes, findings, evidence)
    metrics_pkg = next(p for p in packages if p.branch == "metrics")
    assert metrics_pkg.succeeded is False
    assert metrics_pkg.evidence == []


# --- 10. contradictory evidence handling ------------------------------------


def test_contradicting_citation_is_linked_as_contradicting(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings, hypotheses = _setup(db_session)
    finding_id = _make_logs_finding(
        incident_id, agent_executions, evidence, findings, evidence_refs=["E1", "E2"]
    )
    branch_outcomes = [InvestigationBranchOutcome(branch="logs", succeeded=True, finding_id=finding_id, error=None)]
    packages, label_to_id = build_evidence_package(branch_outcomes, findings, evidence)
    supporting_label = packages[0].evidence[0].label
    contradicting_label = packages[0].evidence[1].label

    canned = RCAResultContent(
        hypotheses=[
            RCAHypothesisContent(
                description="h",
                confidence=0.7,
                supporting_evidence_refs=[supporting_label],
                contradicting_evidence_refs=[contradicting_label],
                reasoning_summary="r",
            )
        ],
        overall_confidence=0.7,
        disagreement=False,
    )

    outcome = run_rca_analysis(
        incident_id=incident_id,
        triage_result=None,
        branch_outcomes=branch_outcomes,
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        findings=findings,
        evidence=evidence,
        hypotheses=hypotheses,
    )

    persisted = outcome.hypotheses[0]
    assert persisted.supporting_evidence_ids == [label_to_id[supporting_label]]
    assert persisted.contradicting_evidence_ids == [label_to_id[contradicting_label]]

    hypothesis_row = hypotheses.get(persisted.hypothesis_id)
    links = {(link.evidence_id, link.relationship_type) for link in hypothesis_row.evidence_links}
    assert links == {
        (label_to_id[supporting_label], EvidenceRelationship.SUPPORTING),
        (label_to_id[contradicting_label], EvidenceRelationship.CONTRADICTING),
    }


def test_a_label_cited_as_both_supporting_and_contradicting_favors_supporting(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings, hypotheses = _setup(db_session)
    finding_id = _make_logs_finding(incident_id, agent_executions, evidence, findings, evidence_refs=["E1"])
    branch_outcomes = [InvestigationBranchOutcome(branch="logs", succeeded=True, finding_id=finding_id, error=None)]
    packages, label_to_id = build_evidence_package(branch_outcomes, findings, evidence)
    label = packages[0].evidence[0].label

    canned = RCAResultContent(
        hypotheses=[
            RCAHypothesisContent(
                description="h",
                confidence=0.7,
                supporting_evidence_refs=[label],
                contradicting_evidence_refs=[label],
                reasoning_summary="r",
            )
        ],
        overall_confidence=0.7,
        disagreement=False,
    )

    outcome = run_rca_analysis(
        incident_id=incident_id,
        triage_result=None,
        branch_outcomes=branch_outcomes,
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        findings=findings,
        evidence=evidence,
        hypotheses=hypotheses,
    )

    persisted = outcome.hypotheses[0]
    assert persisted.supporting_evidence_ids == [label_to_id[label]]
    assert persisted.contradicting_evidence_ids == []


# --- 12. high-confidence RCA preserved --------------------------------------


def test_high_confidence_hypothesis_with_real_supporting_evidence_is_preserved(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings, hypotheses = _setup(db_session)
    finding_id = _make_logs_finding(incident_id, agent_executions, evidence, findings, evidence_refs=["E1"])
    branch_outcomes = [InvestigationBranchOutcome(branch="logs", succeeded=True, finding_id=finding_id, error=None)]
    packages, _ = build_evidence_package(branch_outcomes, findings, evidence)
    label = packages[0].evidence[0].label
    canned = RCAResultContent(
        hypotheses=[
            RCAHypothesisContent(
                description="well-supported hypothesis",
                confidence=0.93,
                supporting_evidence_refs=[label],
                reasoning_summary="r",
            )
        ],
        overall_confidence=0.93,
        disagreement=False,
    )

    outcome = run_rca_analysis(
        incident_id=incident_id,
        triage_result=None,
        branch_outcomes=branch_outcomes,
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        findings=findings,
        evidence=evidence,
        hypotheses=hypotheses,
    )

    assert outcome.hypotheses[0].confidence == 0.93
    assert outcome.overall_confidence == 0.93


# --- overall_confidence derivation is deterministic, not the model's own --


def test_overall_confidence_is_the_max_of_persisted_hypothesis_confidences_not_the_models_own(
    db_session: Session,
) -> None:
    incident_id, agent_executions, evidence, findings, hypotheses = _setup(db_session)
    finding_id = _make_logs_finding(incident_id, agent_executions, evidence, findings, evidence_refs=["E1"])
    branch_outcomes = [InvestigationBranchOutcome(branch="logs", succeeded=True, finding_id=finding_id, error=None)]
    packages, _ = build_evidence_package(branch_outcomes, findings, evidence)
    label = packages[0].evidence[0].label
    canned = RCAResultContent(
        hypotheses=[
            RCAHypothesisContent(
                description="a", confidence=0.6, supporting_evidence_refs=[label], reasoning_summary="r"
            ),
            RCAHypothesisContent(description="b", confidence=0.2, reasoning_summary="r"),
        ],
        overall_confidence=0.05,  # deliberately inconsistent with the hypotheses above
        disagreement=False,
    )

    outcome = run_rca_analysis(
        incident_id=incident_id,
        triage_result=None,
        branch_outcomes=branch_outcomes,
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        findings=findings,
        evidence=evidence,
        hypotheses=hypotheses,
    )

    # the model's self-reported 0.05 is never trusted -- the authoritative
    # value is derived from the persisted hypotheses themselves
    assert outcome.overall_confidence == 0.6


# --- 15/16. failure handling -------------------------------------------------


def test_provider_failure_marks_execution_failed_and_raises(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings, hypotheses = _setup(db_session)
    finding_id = _make_logs_finding(incident_id, agent_executions, evidence, findings, evidence_refs=["E1"])
    branch_outcomes = [InvestigationBranchOutcome(branch="logs", succeeded=True, finding_id=finding_id, error=None)]
    llm = MockProvider(next_error=LLMProviderUnavailableError("gemini is down"))

    with pytest.raises(LLMProviderUnavailableError):
        run_rca_analysis(
            incident_id=incident_id,
            triage_result=None,
            branch_outcomes=branch_outcomes,
            llm=llm,
            agent_executions=agent_executions,
            findings=findings,
            evidence=evidence,
            hypotheses=hypotheses,
        )

    executions = agent_executions.list_for_incident(incident_id)
    rca_execution = next(e for e in executions if e.agent_name is AgentName.ROOT_CAUSE_ANALYSIS)
    assert rca_execution.status is ExecutionStatus.FAILED
    assert hypotheses.list_for_incident(incident_id) == []


def test_malformed_structured_response_marks_execution_failed_and_raises(db_session: Session) -> None:
    incident_id, agent_executions, evidence, findings, hypotheses = _setup(db_session)
    finding_id = _make_logs_finding(incident_id, agent_executions, evidence, findings, evidence_refs=["E1"])
    branch_outcomes = [InvestigationBranchOutcome(branch="logs", succeeded=True, finding_id=finding_id, error=None)]
    llm = MockProvider(next_error=LLMMalformedResponseError("response did not match schema"))

    with pytest.raises(LLMMalformedResponseError):
        run_rca_analysis(
            incident_id=incident_id,
            triage_result=None,
            branch_outcomes=branch_outcomes,
            llm=llm,
            agent_executions=agent_executions,
            findings=findings,
            evidence=evidence,
            hypotheses=hypotheses,
        )

    executions = agent_executions.list_for_incident(incident_id)
    rca_execution = next(e for e in executions if e.agent_name is AgentName.ROOT_CAUSE_ANALYSIS)
    assert rca_execution.status is ExecutionStatus.FAILED
