"""Unit tests for the Verification Agent (app/agents/verification.py) --
`run_verification`/`select_hypothesis_to_verify`/`build_verification_package`
called directly, not through the graph. Real Postgres and the real SPE
(never mocked); `MockProvider` for the LLM boundary only.
"""

import uuid

import pytest
from sqlalchemy.orm import Session

from app.agents.verification import (
    MAX_CONFIDENCE_WITHOUT_VALIDATED_OBSERVATIONS,
    VerificationContent,
    VerificationResult,
    VerificationStatus,
    build_verification_package,
    run_verification,
    select_hypothesis_to_verify,
)
from app.agents.rca import RCAHypothesis
from app.agents.triage import Severity, TriageResult
from app.db.models import AgentName, EvidenceRelationship, ExecutionStatus
from app.llm import LLMMalformedResponseError, LLMProviderUnavailableError, MockProvider
from app.repositories.agent_execution_repository import AgentExecutionRepository
from app.repositories.evidence_repository import EvidenceRepository
from app.repositories.hypothesis_repository import HypothesisRepository
from app.repositories.incident_repository import IncidentRepository
from app.spe.n_plus_one import NPlusOneScenario

REAL_SERVICE = "candidate-search-service"


def _setup(db_session: Session):
    incident = IncidentRepository(db_session).create(title="t", raw_trigger={"service": REAL_SERVICE})
    return (
        incident.id,
        AgentExecutionRepository(db_session),
        EvidenceRepository(db_session),
        HypothesisRepository(db_session),
    )


def _make_hypothesis(
    incident_id: uuid.UUID,
    agent_executions: AgentExecutionRepository,
    evidence: EvidenceRepository,
    hypotheses: HypothesisRepository,
    *,
    description: str = "a candidate root-cause hypothesis",
    confidence: float = 0.8,
    with_supporting_evidence: bool = True,
) -> RCAHypothesis:
    """Build a real, persisted Hypothesis (with a real, persisted Evidence
    row behind it if requested) -- the same shape RCA (Milestone 8) would
    have produced, so verification tests reason over genuinely persisted
    data."""
    execution = agent_executions.create_execution(incident_id=incident_id, agent_name=AgentName.ROOT_CAUSE_ANALYSIS)
    tool_call = agent_executions.add_tool_call(
        agent_execution_id=execution.id, tool_name="llm.generate_structured", input={}, output={}
    )
    supporting_ids: list[uuid.UUID] = []
    if with_supporting_evidence:
        ev = evidence.create(tool_call_id=tool_call.id, source="rca", raw_payload={"note": "synthetic"})
        supporting_ids = [ev.id]

    row = hypotheses.create(incident_id=incident_id, description=description, confidence=confidence)
    for evidence_id in supporting_ids:
        hypotheses.link_evidence(row.id, evidence_id, EvidenceRelationship.SUPPORTING)

    return RCAHypothesis(
        hypothesis_id=row.id,
        description=description,
        confidence=confidence,
        reasoning_summary="synthetic rca reasoning",
        assumptions=[],
        supporting_evidence_ids=supporting_ids,
        contradicting_evidence_ids=[],
    )


_TRIAGE_RESULT = TriageResult(
    severity=Severity.HIGH,
    affected_service=REAL_SERVICE,
    summary="s",
    suspected_impact="s",
    investigation_plan=["logs", "metrics", "deployment"],
    confidence=0.8,
    reasoning_summary="s",
)


# --- structured type guarantees -------------------------------------------


def test_verification_result_has_no_root_cause_bypass_field() -> None:
    assert "root_cause" not in VerificationContent.model_fields
    assert "root_cause" not in VerificationResult.model_fields


# --- 1/2. hypothesis selection ---------------------------------------------


def test_selects_highest_confidence_viable_hypothesis(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    low = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses, description="low", confidence=0.3)
    high = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses, description="high", confidence=0.9)
    mid = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses, description="mid", confidence=0.6)

    selected = select_hypothesis_to_verify(
        [low, high, mid], incident_id=incident_id, hypotheses_repo=hypotheses, evidence=evidence
    )

    assert selected is not None
    assert selected.hypothesis_id == high.hypothesis_id


def test_hypothesis_with_empty_description_is_not_viable(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    blank = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses, description="   ", confidence=0.9)
    good = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses, description="real one", confidence=0.2)

    selected = select_hypothesis_to_verify(
        [blank, good], incident_id=incident_id, hypotheses_repo=hypotheses, evidence=evidence
    )

    assert selected is not None
    assert selected.hypothesis_id == good.hypothesis_id


def test_hypothesis_not_persisted_for_this_incident_is_not_viable(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    # a well-formed RCAHypothesis object whose id was never actually
    # persisted (e.g. corrupted/stale state) must never be trusted blindly
    phantom = RCAHypothesis(
        hypothesis_id=uuid.uuid4(),
        description="never actually persisted",
        confidence=0.99,
        reasoning_summary="r",
        assumptions=[],
        supporting_evidence_ids=[],
        contradicting_evidence_ids=[],
    )

    selected = select_hypothesis_to_verify(
        [phantom], incident_id=incident_id, hypotheses_repo=hypotheses, evidence=evidence
    )

    assert selected is None


def test_hypothesis_with_dangling_evidence_reference_is_not_viable(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    real = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses, with_supporting_evidence=False)
    dangling = real.model_copy(update={"supporting_evidence_ids": [uuid.uuid4()]})

    selected = select_hypothesis_to_verify(
        [dangling], incident_id=incident_id, hypotheses_repo=hypotheses, evidence=evidence
    )

    assert selected is None


def test_no_viable_hypothesis_produces_inconclusive_result_without_inventing_one(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)

    outcome = run_verification(
        incident_id=incident_id,
        triage_result=_TRIAGE_RESULT,
        hypotheses=[],
        scenario=NPlusOneScenario(),
        llm=MockProvider(),
        agent_executions=agent_executions,
        evidence=evidence,
        hypotheses_repo=hypotheses,
    )

    assert outcome.result.hypothesis_id is None
    assert outcome.result.status is VerificationStatus.INCONCLUSIVE
    assert outcome.result.confirmed is False
    assert outcome.result.unresolved is True
    assert hypotheses.list_for_incident(incident_id) == []  # nothing invented
    execution = agent_executions.get(outcome.execution_id)
    assert execution.status is ExecutionStatus.SUCCEEDED


# --- 3/4/9. verification procedure / package uses real SPE data -----------


def test_verification_package_has_six_bounded_labeled_observations(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    hyp = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses)
    execution = agent_executions.create_execution(incident_id=incident_id, agent_name=AgentName.VERIFICATION)

    items, label_to_id = build_verification_package(
        hyp, _TRIAGE_RESULT, NPlusOneScenario(), agent_executions, evidence, execution.id
    )

    assert [label for label, _ in items] == ["V1", "V2", "V3", "V4", "V5", "V6"]
    assert len(label_to_id) == 6
    assert len(set(label_to_id.values())) == 6  # all distinct real Evidence rows


def test_verification_package_deployment_time_matches_real_scenario_data(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    hyp = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses)
    execution = agent_executions.create_execution(incident_id=incident_id, agent_name=AgentName.VERIFICATION)
    scenario = NPlusOneScenario()

    items, _ = build_verification_package(hyp, _TRIAGE_RESULT, scenario, agent_executions, evidence, execution.id)

    real_deployments = scenario.query_deployments(service=REAL_SERVICE)
    deployment_payload = dict(items[0][1])
    assert deployment_payload["check"] == "deployment_timing"
    assert deployment_payload["deployment_observed"] is True
    assert deployment_payload["deployment_time"] == real_deployments[0].timestamp.isoformat()


# --- 5/6/7/8/16. deterministic checks against real scenario data ----------


def test_query_amplification_check_detects_real_amplification(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    hyp = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses)
    execution = agent_executions.create_execution(incident_id=incident_id, agent_name=AgentName.VERIFICATION)

    items, _ = build_verification_package(
        hyp, _TRIAGE_RESULT, NPlusOneScenario(), agent_executions, evidence, execution.id
    )

    amplification_payload = next(p for _, p in items if p["check"] == "query_volume_amplification")
    assert amplification_payload["increased"] is True
    assert amplification_payload["amplified"] is True
    assert amplification_payload["amplification_factor"] > 2.0


def test_db_connection_saturation_check_detects_real_saturation(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    hyp = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses)
    execution = agent_executions.create_execution(incident_id=incident_id, agent_name=AgentName.VERIFICATION)

    items, _ = build_verification_package(
        hyp, _TRIAGE_RESULT, NPlusOneScenario(), agent_executions, evidence, execution.id
    )

    saturation_payload = next(p for _, p in items if p["check"] == "database_connection_saturation")
    assert saturation_payload["increased"] is True
    assert saturation_payload["saturated"] is True
    assert saturation_payload["after_max"] >= 90.0


def test_latency_and_error_checks_detect_real_increase_and_temporal_correlation(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    hyp = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses)
    execution = agent_executions.create_execution(incident_id=incident_id, agent_name=AgentName.VERIFICATION)

    items, _ = build_verification_package(
        hyp, _TRIAGE_RESULT, NPlusOneScenario(), agent_executions, evidence, execution.id
    )
    payloads = {p["check"]: p for _, p in items}

    assert payloads["latency_increase"]["increased"] is True
    assert payloads["error_increase"]["increased"] is True
    assert payloads["temporal_correlation"]["deployment_observed"] is True
    assert payloads["temporal_correlation"]["any_metric_increased_after_deployment"] is True


def test_no_deployment_observed_yields_indeterminate_relationships_not_a_crash(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    hyp = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses)
    execution = agent_executions.create_execution(incident_id=incident_id, agent_name=AgentName.VERIFICATION)
    # a service the N+1 scenario has no deployment (or any other) data for
    mismatched_triage = _TRIAGE_RESULT.model_copy(update={"affected_service": "unrelated-service"})

    items, _ = build_verification_package(
        hyp, mismatched_triage, NPlusOneScenario(), agent_executions, evidence, execution.id
    )

    deployment_payload = items[0][1]
    assert deployment_payload["deployment_observed"] is False
    temporal_payload = dict(items[-1][1])
    assert temporal_payload["any_metric_increased_after_deployment"] is False
    for _, payload in items[1:5]:
        assert payload["increased"] is None  # indeterminate, never guessed


# --- 10/11. evidence citation validation -----------------------------------


def test_valid_citations_are_linked_as_supporting_and_contradicting(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    hyp = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses)
    canned = VerificationContent(
        status=VerificationStatus.CONFIRMED,
        supporting_evidence_refs=["V1", "V2"],
        contradicting_evidence_refs=["V4"],
        confidence=0.85,
        reasoning_summary="r",
    )

    outcome = run_verification(
        incident_id=incident_id,
        triage_result=_TRIAGE_RESULT,
        hypotheses=[hyp],
        scenario=NPlusOneScenario(),
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        evidence=evidence,
        hypotheses_repo=hypotheses,
    )

    assert len(outcome.result.supporting_evidence_ids) == 2
    assert len(outcome.result.contradicting_evidence_ids) == 1
    hypothesis_row = hypotheses.get(hyp.hypothesis_id)
    verification_row = hypothesis_row.verification_results[0]
    linked_ids = {link.evidence_id for link in verification_row.evidence_links}
    assert linked_ids == set(outcome.result.supporting_evidence_ids) | set(outcome.result.contradicting_evidence_ids)


def test_hallucinated_citation_is_dropped_not_persisted(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    hyp = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses)
    canned = VerificationContent(
        status=VerificationStatus.CONFIRMED,
        supporting_evidence_refs=["V1", "V999", "not-a-real-label"],
        confidence=0.9,
        reasoning_summary="r",
    )

    outcome = run_verification(
        incident_id=incident_id,
        triage_result=_TRIAGE_RESULT,
        hypotheses=[hyp],
        scenario=NPlusOneScenario(),
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        evidence=evidence,
        hypotheses_repo=hypotheses,
    )

    # V1 is real and kept; the hallucinated labels are silently dropped
    assert len(outcome.result.supporting_evidence_ids) == 1


# --- 12/13/14/15. status/confidence/consistency ----------------------------


def test_confirmed_result_with_supporting_evidence(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    hyp = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses)
    canned = VerificationContent(
        status=VerificationStatus.CONFIRMED, supporting_evidence_refs=["V2"], confidence=0.88, reasoning_summary="r"
    )

    outcome = run_verification(
        incident_id=incident_id,
        triage_result=_TRIAGE_RESULT,
        hypotheses=[hyp],
        scenario=NPlusOneScenario(),
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        evidence=evidence,
        hypotheses_repo=hypotheses,
    )

    assert outcome.result.status is VerificationStatus.CONFIRMED
    assert outcome.result.confirmed is True
    assert outcome.result.unresolved is False
    assert outcome.result.confidence == 0.88


def test_rejected_result_with_contradicting_evidence(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    hyp = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses)
    canned = VerificationContent(
        status=VerificationStatus.REJECTED,
        contradicting_evidence_refs=["V3"],
        confidence=0.75,
        reasoning_summary="the observations argue against this hypothesis",
    )

    outcome = run_verification(
        incident_id=incident_id,
        triage_result=_TRIAGE_RESULT,
        hypotheses=[hyp],
        scenario=NPlusOneScenario(),
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        evidence=evidence,
        hypotheses_repo=hypotheses,
    )

    assert outcome.result.status is VerificationStatus.REJECTED
    assert outcome.result.confirmed is False
    assert outcome.result.unresolved is False
    assert outcome.result.confidence == 0.75


def test_inconclusive_result_when_llm_says_so(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    hyp = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses)
    canned = VerificationContent(
        status=VerificationStatus.INCONCLUSIVE,
        supporting_evidence_refs=["V1"],
        contradicting_evidence_refs=["V4"],
        confidence=0.4,
        reasoning_summary="mixed signals",
        unresolved_questions=["is the amplification actually caused by this code path?"],
    )

    outcome = run_verification(
        incident_id=incident_id,
        triage_result=_TRIAGE_RESULT,
        hypotheses=[hyp],
        scenario=NPlusOneScenario(),
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        evidence=evidence,
        hypotheses_repo=hypotheses,
    )

    assert outcome.result.status is VerificationStatus.INCONCLUSIVE
    assert outcome.result.confirmed is False
    assert outcome.result.unresolved is True
    assert outcome.result.unresolved_questions == ["is the amplification actually caused by this code path?"]


def test_confirmed_without_supporting_evidence_is_downgraded_to_inconclusive(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    hyp = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses)
    canned = VerificationContent(
        status=VerificationStatus.CONFIRMED, supporting_evidence_refs=[], confidence=0.95, reasoning_summary="r"
    )

    outcome = run_verification(
        incident_id=incident_id,
        triage_result=_TRIAGE_RESULT,
        hypotheses=[hyp],
        scenario=NPlusOneScenario(),
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        evidence=evidence,
        hypotheses_repo=hypotheses,
    )

    assert outcome.result.status is VerificationStatus.INCONCLUSIVE
    assert outcome.result.confirmed is False
    assert outcome.result.confidence <= MAX_CONFIDENCE_WITHOUT_VALIDATED_OBSERVATIONS


def test_rejected_without_contradicting_evidence_is_downgraded_to_inconclusive(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    hyp = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses)
    canned = VerificationContent(
        status=VerificationStatus.REJECTED, contradicting_evidence_refs=[], confidence=0.9, reasoning_summary="r"
    )

    outcome = run_verification(
        incident_id=incident_id,
        triage_result=_TRIAGE_RESULT,
        hypotheses=[hyp],
        scenario=NPlusOneScenario(),
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        evidence=evidence,
        hypotheses_repo=hypotheses,
    )

    assert outcome.result.status is VerificationStatus.INCONCLUSIVE
    assert outcome.result.confirmed is False
    assert outcome.result.confidence <= MAX_CONFIDENCE_WITHOUT_VALIDATED_OBSERVATIONS


def test_contradictory_observations_still_produce_a_coherent_result(db_session: Session) -> None:
    # both supporting and contradicting citations present at once -- must
    # not crash, and the resulting object must still be internally
    # consistent (confirmed/unresolved match status)
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    hyp = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses)
    canned = VerificationContent(
        status=VerificationStatus.INCONCLUSIVE,
        supporting_evidence_refs=["V1", "V2"],
        contradicting_evidence_refs=["V3", "V4"],
        confidence=0.5,
        reasoning_summary="deployment timing lines up but latency did not increase",
    )

    outcome = run_verification(
        incident_id=incident_id,
        triage_result=_TRIAGE_RESULT,
        hypotheses=[hyp],
        scenario=NPlusOneScenario(),
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        evidence=evidence,
        hypotheses_repo=hypotheses,
    )

    assert len(outcome.result.supporting_evidence_ids) == 2
    assert len(outcome.result.contradicting_evidence_ids) == 2
    assert outcome.result.confirmed is False
    assert outcome.result.unresolved is True


def test_same_label_cited_both_ways_favors_supporting(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    hyp = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses)
    canned = VerificationContent(
        status=VerificationStatus.CONFIRMED,
        supporting_evidence_refs=["V1"],
        contradicting_evidence_refs=["V1"],
        confidence=0.8,
        reasoning_summary="r",
    )

    outcome = run_verification(
        incident_id=incident_id,
        triage_result=_TRIAGE_RESULT,
        hypotheses=[hyp],
        scenario=NPlusOneScenario(),
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        evidence=evidence,
        hypotheses_repo=hypotheses,
    )

    assert len(outcome.result.supporting_evidence_ids) == 1
    assert outcome.result.contradicting_evidence_ids == []


# --- 17/18/19. persistence ---------------------------------------------


def test_agent_execution_persists_tool_calls_and_model_usage(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    hyp = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses)
    canned = VerificationContent(
        status=VerificationStatus.CONFIRMED, supporting_evidence_refs=["V1"], confidence=0.8, reasoning_summary="r"
    )

    outcome = run_verification(
        incident_id=incident_id,
        triage_result=_TRIAGE_RESULT,
        hypotheses=[hyp],
        scenario=NPlusOneScenario(),
        llm=MockProvider(next_data=canned, model="mock-gemini-2.0-flash"),
        agent_executions=agent_executions,
        evidence=evidence,
        hypotheses_repo=hypotheses,
    )

    execution = agent_executions.get(outcome.execution_id)
    assert execution.status is ExecutionStatus.SUCCEEDED
    assert execution.agent_name is AgentName.VERIFICATION
    tool_names = [tc.tool_name for tc in execution.tool_calls]
    assert tool_names.count("spe.query_deployments") == 1
    assert tool_names.count("spe.query_metrics") == 4
    assert tool_names.count("llm.generate_structured") == 1
    llm_call = next(tc for tc in execution.tool_calls if tc.tool_name == "llm.generate_structured")
    assert llm_call.output["model"] == "mock-gemini-2.0-flash"


def test_verification_result_persists_to_db(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    hyp = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses)
    canned = VerificationContent(
        status=VerificationStatus.CONFIRMED,
        supporting_evidence_refs=["V1"],
        confidence=0.8,
        reasoning_summary="clear reasoning",
    )

    outcome = run_verification(
        incident_id=incident_id,
        triage_result=_TRIAGE_RESULT,
        hypotheses=[hyp],
        scenario=NPlusOneScenario(),
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        evidence=evidence,
        hypotheses_repo=hypotheses,
    )

    hypothesis_row = hypotheses.get(hyp.hypothesis_id)
    assert len(hypothesis_row.verification_results) == 1
    persisted = hypothesis_row.verification_results[0]
    assert persisted.reasoning == "clear reasoning"
    assert outcome.result.hypothesis_id == hyp.hypothesis_id


def test_verification_result_evidence_links_persist(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    hyp = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses)
    canned = VerificationContent(
        status=VerificationStatus.CONFIRMED,
        supporting_evidence_refs=["V1", "V5"],
        confidence=0.8,
        reasoning_summary="r",
    )

    outcome = run_verification(
        incident_id=incident_id,
        triage_result=_TRIAGE_RESULT,
        hypotheses=[hyp],
        scenario=NPlusOneScenario(),
        llm=MockProvider(next_data=canned),
        agent_executions=agent_executions,
        evidence=evidence,
        hypotheses_repo=hypotheses,
    )

    hypothesis_row = hypotheses.get(hyp.hypothesis_id)
    linked_ids = {link.evidence_id for link in hypothesis_row.verification_results[0].evidence_links}
    assert linked_ids == set(outcome.result.supporting_evidence_ids)


# --- 20/21. failure handling -------------------------------------------


def test_provider_failure_marks_execution_failed_and_raises(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    hyp = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses)
    llm = MockProvider(next_error=LLMProviderUnavailableError("gemini is down"))

    with pytest.raises(LLMProviderUnavailableError):
        run_verification(
            incident_id=incident_id,
            triage_result=_TRIAGE_RESULT,
            hypotheses=[hyp],
            scenario=NPlusOneScenario(),
            llm=llm,
            agent_executions=agent_executions,
            evidence=evidence,
            hypotheses_repo=hypotheses,
        )

    executions = agent_executions.list_for_incident(incident_id)
    verification_execution = next(e for e in executions if e.agent_name is AgentName.VERIFICATION)
    assert verification_execution.status is ExecutionStatus.FAILED
    assert hypotheses.get(hyp.hypothesis_id).verification_results == []


def test_malformed_structured_response_marks_execution_failed_and_raises(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    hyp = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses)
    llm = MockProvider(next_error=LLMMalformedResponseError("response did not match schema"))

    with pytest.raises(LLMMalformedResponseError):
        run_verification(
            incident_id=incident_id,
            triage_result=_TRIAGE_RESULT,
            hypotheses=[hyp],
            scenario=NPlusOneScenario(),
            llm=llm,
            agent_executions=agent_executions,
            evidence=evidence,
            hypotheses_repo=hypotheses,
        )

    executions = agent_executions.list_for_incident(incident_id)
    verification_execution = next(e for e in executions if e.agent_name is AgentName.VERIFICATION)
    assert verification_execution.status is ExecutionStatus.FAILED


class _ToolFailingScenario:
    """A minimal ScenarioEnvironment whose query methods always raise --
    simulates the SPE itself being unreachable/misbehaving, independent of
    the LLM."""

    def query_logs(self, **kwargs: object) -> list:
        return []

    def query_metrics(self, **kwargs: object) -> list:
        raise RuntimeError("SPE unavailable")

    def query_deployments(self, **kwargs: object) -> list:
        raise RuntimeError("SPE unavailable")

    def reset(self, seed: int | None = None) -> None:
        pass


def test_tool_failure_marks_execution_failed_and_raises(db_session: Session) -> None:
    incident_id, agent_executions, evidence, hypotheses = _setup(db_session)
    hyp = _make_hypothesis(incident_id, agent_executions, evidence, hypotheses)

    with pytest.raises(RuntimeError, match="SPE unavailable"):
        run_verification(
            incident_id=incident_id,
            triage_result=_TRIAGE_RESULT,
            hypotheses=[hyp],
            scenario=_ToolFailingScenario(),
            llm=MockProvider(),
            agent_executions=agent_executions,
            evidence=evidence,
            hypotheses_repo=hypotheses,
        )

    executions = agent_executions.list_for_incident(incident_id)
    verification_execution = next(e for e in executions if e.agent_name is AgentName.VERIFICATION)
    assert verification_execution.status is ExecutionStatus.FAILED
    assert hypotheses.get(hyp.hypothesis_id).verification_results == []
