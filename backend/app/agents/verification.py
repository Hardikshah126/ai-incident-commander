"""Verification Agent -- Milestone 10.

RCA (Milestone 8) answers "what might have caused this?" by reasoning over
already-persisted findings/evidence. This agent answers a different
question: "can we test whether that explanation is consistent with
observable evidence?" -- by going back to the Milestone 3 SPE, through the
same typed tools the investigation agents use, and running a small, fixed,
deterministic set of checks specifically chosen to corroborate or refute
one hypothesis (deployment timing, metric before/after relationships), then
asking the LLM to interpret those checks -- never to recompute them, and
never to be asked "is this hypothesis correct?" directly.

Core principle, mirrored from every other agent in this codebase: the
application owns the observations (real SPE data + deterministic derived
facts, persisted as `Evidence` before the LLM ever sees them); the LLM only
interprets already-gathered, already-labeled evidence and can never
fabricate an observation that wasn't actually retrieved (ADR-022's
label-citation mechanism, reused here for "V1", "V2", ... labels).

Boundaries (same layering as every other agent -- see
app.agents.triage's module docstring):
- Only imports `LLMProvider` from `app.llm` -- never a concrete provider
  or the Gemini SDK.
- Only imports repositories from `app.repositories` -- never opens or
  touches a SQLAlchemy `Session` itself.
- Only queries the SPE through `app.tools.spe_tools.query_deployments`/
  `query_metrics` (reused verbatim from Milestone 7 -- no duplicate query
  implementation here); never a scenario's internals.
- No LangGraph/`app.graph` import here -- `app.graph.nodes.make_verification_node`
  is the adapter between this agent and the graph.
"""

import json
import time
import uuid
from datetime import datetime
from enum import Enum
from typing import NamedTuple

from pydantic import BaseModel, Field

from app.agents.rca import RCAHypothesis
from app.agents.triage import TriageResult
from app.db.models import AgentName
from app.db.models import VerificationOutcome as DBVerificationOutcome
from app.llm.base import LLMProvider
from app.repositories.agent_execution_repository import AgentExecutionRepository
from app.repositories.evidence_repository import EvidenceRepository
from app.repositories.hypothesis_repository import HypothesisRepository
from app.spe.base import ScenarioEnvironment
from app.spe.models import MetricName, MetricPoint
from app.tools.spe_tools import query_deployments, query_metrics

VERIFICATION_PROMPT_VERSION = "verification-v1"

# Bounded, fixed query sizes -- see app.tools.spe_tools.MAX_RESULT_LIMIT (200)
# for the hard ceiling both of these respect. The metric limit is generous
# enough to cover the N+1 scenario's full ~60-minute, 1-point-per-minute
# window in one call (needed for a meaningful before/after split), not
# "as much data as possible."
VERIFICATION_METRIC_QUERY_LIMIT = 100
VERIFICATION_DEPLOYMENT_QUERY_LIMIT = 5

# Simple, transparent, documented thresholds for the deterministic checks
# below -- deliberately not a statistical model. "Amplification" (query
# volume) needs a magnitude, not just a direction, so a substantial (not
# marginal) increase is required; "saturation" needs both a direction and
# an absolute high-utilization level, not just any increase.
AMPLIFICATION_THRESHOLD = 2.0
SATURATION_THRESHOLD_PCT = 90.0

# A CONFIRMED/REJECTED verdict with zero validated evidence of the matching
# kind is not trustworthy, regardless of what confidence the model itself
# claimed -- mirrors RCA's MAX_CONFIDENCE_WITHOUT_SUPPORTING_EVIDENCE
# (docs/DECISIONS.md ADR-024), extended to verification (ADR-025).
MAX_CONFIDENCE_WITHOUT_VALIDATED_OBSERVATIONS = 0.2

VERIFICATION_SYSTEM_PROMPT = f"""\
You are the Verification agent for an automated incident-investigation system \
(prompt version: {VERIFICATION_PROMPT_VERSION}).

You do not decide whether a hypothesis "sounds right." You are given a single \
root-cause hypothesis and a small, fixed set of *already-computed* observations --
real data freshly re-queried from the production environment, plus simple objective \
relationships (before/after averages, whether a value increased, whether an increase \
was substantial, whether a value reached a high absolute level) that the application \
already calculated for you. Your job is to interpret those specific observations and \
decide whether they are consistent with the hypothesis, not to reason about the \
hypothesis in the abstract and not to perform any arithmetic yourself -- the numbers \
are already final.

Rules:
- Do not invent observations. Every fact you cite must be one of the labeled \
  observations given to you below -- do not describe data that was not shown to you.
- Do not recompute or second-guess the arithmetic in the observations (means, \
  increase/decrease, ratios) -- treat the computed values as given facts; your job is \
  interpretation, not calculation.
- Choose exactly one status:
  - CONFIRMED: the observations you cite as supporting evidence are consistent with \
    and specifically corroborate this hypothesis.
  - REJECTED: the observations you cite as contradicting evidence are inconsistent \
    with this hypothesis -- they actively argue against it.
  - INCONCLUSIVE: the observations are missing, ambiguous, or mixed enough that you \
    cannot honestly confirm or reject the hypothesis. Prefer this over guessing.
- Cite the specific observation labels (for example "V1", "V3") that support your \
  verdict in `supporting_evidence_refs`, and any that argue against it in \
  `contradicting_evidence_refs`. A CONFIRMED verdict needs at least one supporting \
  citation; a REJECTED verdict needs at least one contradicting citation -- do not \
  choose either status without a citation backing it.
- Observations can be mixed or contradictory (for example, timing lines up but \
  latency did not increase) -- weigh them honestly; that is exactly the kind of case \
  where INCONCLUSIVE is the correct answer.
- List `unresolved_questions` for anything the given observations cannot settle.
- Do NOT recommend or imply any remediation, rollback, or fix -- that is a separate, \
  later stage.
- Return ONLY the requested structured output.
"""


class VerificationStatus(str, Enum):
    CONFIRMED = "CONFIRMED"
    REJECTED = "REJECTED"
    INCONCLUSIVE = "INCONCLUSIVE"


class VerificationContent(BaseModel):
    """What the LLM actually generates. No `confirmed` field -- that is
    derived deterministically from `status` by application code, never
    trusted as a separate, possibly-inconsistent boolean from the model
    (see run_verification)."""

    status: VerificationStatus
    supporting_evidence_refs: list[str] = Field(default_factory=list)
    contradicting_evidence_refs: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    reasoning_summary: str
    unresolved_questions: list[str] = Field(default_factory=list)


class VerificationResult(BaseModel):
    """The full, persisted-ready result -- what `IncidentState.verification_result`
    holds. `hypothesis_id` is None only when no viable hypothesis existed to
    verify at all (nothing was invented in its place). `confirmed`/
    `unresolved` are set deterministically from `status`, never taken
    directly from the model (see run_verification)."""

    hypothesis_id: uuid.UUID | None
    status: VerificationStatus
    confirmed: bool
    unresolved: bool
    confidence: float
    supporting_evidence_ids: list[uuid.UUID] = Field(default_factory=list)
    contradicting_evidence_ids: list[uuid.UUID] = Field(default_factory=list)
    observation_ids: list[uuid.UUID] = Field(default_factory=list)
    reasoning_summary: str
    unresolved_questions: list[str] = Field(default_factory=list)
    # Short display line -- used directly in the Final Report's narrative
    # prompt (app.agents.report.build_report_prompt, Milestone 13) -- kept
    # as its own field (rather than reusing reasoning_summary by
    # convention alone) because the two "verification never really ran"
    # cases (no viable hypothesis; unresolved disagreement) need custom
    # text here that isn't a hypothesis's reasoning summary at all.
    summary: str


class VerificationOutcome(NamedTuple):
    execution_id: uuid.UUID
    result: VerificationResult


def select_hypothesis_to_verify(
    hypotheses: list[RCAHypothesis],
    *,
    incident_id: uuid.UUID,
    hypotheses_repo: HypothesisRepository,
    evidence: EvidenceRepository,
) -> RCAHypothesis | None:
    """Pick the highest-confidence *viable* hypothesis -- never blindly the
    highest-confidence one in the raw list. A hypothesis is viable only if:
    - it is actually persisted for this incident (re-checked against the
      database, not just trusted from the in-memory list -- state can be
      checkpointed/deserialized between passes);
    - it has a non-empty, non-whitespace description;
    - its confidence is genuinely within [0, 1] (defensive -- Pydantic
      already enforces this at construction, but this crosses a trust
      boundary, so it is re-checked rather than assumed);
    - every evidence id it cites (supporting or contradicting) resolves to
      a real, still-existing Evidence row.

    Returns None (never an invented hypothesis) if no candidate is viable.
    """
    persisted_ids = {h.id for h in hypotheses_repo.list_for_incident(incident_id)}

    def is_viable(h: RCAHypothesis) -> bool:
        if h.hypothesis_id not in persisted_ids:
            return False
        if not h.description or not h.description.strip():
            return False
        if not (0.0 <= h.confidence <= 1.0):
            return False
        for evidence_id in (*h.supporting_evidence_ids, *h.contradicting_evidence_ids):
            if evidence.get(evidence_id) is None:
                return False
        return True

    viable = [h for h in hypotheses if is_viable(h)]
    if not viable:
        return None
    return max(viable, key=lambda h: h.confidence)


class _MetricRelationship(NamedTuple):
    before_count: int
    after_count: int
    before_mean: float | None
    after_mean: float | None
    after_max: float | None
    increased: bool | None
    amplification_factor: float | None


def _metric_relationship(points: list[MetricPoint], anchor: datetime | None) -> _MetricRelationship:
    """Deterministic (plain Python, no LLM) before/after relationship for
    one metric series around a temporal anchor -- see CLAUDE.md §5,
    "deterministic code over LLM reasoning." `increased`/`amplification_factor`
    are None (not guessed) whenever there isn't data on both sides to
    compare, or no anchor (no deployment observed) at all. `after_max`
    (rather than `after_mean`) is what "saturation" is checked against
    below: a metric that gradually ramps up after deployment can have a
    modest post-deployment *average* while still genuinely reaching a
    saturated level -- the mean would understate that, the max does not."""
    if anchor is None:
        return _MetricRelationship(0, len(points), None, None, None, None, None)
    before = [p.value for p in points if p.timestamp < anchor]
    after = [p.value for p in points if p.timestamp >= anchor]
    before_mean = sum(before) / len(before) if before else None
    after_mean = sum(after) / len(after) if after else None
    after_max = max(after) if after else None
    increased = (after_mean > before_mean) if (before_mean is not None and after_mean is not None) else None
    amplification = (
        after_mean / before_mean if (before_mean is not None and before_mean > 0 and after_mean is not None) else None
    )
    return _MetricRelationship(len(before), len(after), before_mean, after_mean, after_max, increased, amplification)


_VERIFICATION_METRIC_CHECKS: tuple[tuple[MetricName, str], ...] = (
    (MetricName.DB_QUERY_COUNT, "query_volume_amplification"),
    (MetricName.DB_CONNECTION_UTILIZATION_PCT, "database_connection_saturation"),
    (MetricName.LATENCY_P99_MS, "latency_increase"),
    (MetricName.ERROR_RATE, "error_increase"),
)


def build_verification_package(
    hypothesis: RCAHypothesis,
    triage_result: TriageResult | None,
    scenario: ScenarioEnvironment,
    agent_executions: AgentExecutionRepository,
    evidence: EvidenceRepository,
    execution_id: uuid.UUID,
) -> tuple[list[tuple[str, dict]], dict[str, uuid.UUID]]:
    """Run the fixed, bounded verification procedure: one real
    `query_deployments` call (deployment timing, the temporal anchor for
    everything else) plus one real `query_metrics` call per check in
    `_VERIFICATION_METRIC_CHECKS` (query-volume amplification, DB
    connection saturation, latency increase, error increase), plus one
    derived temporal-correlation summary -- always exactly 6 observations,
    each persisted as its own `Evidence` row and labeled "V1".."V6" before
    the LLM ever sees any of it. Reuses `app.tools.spe_tools.query_deployments`/
    `query_metrics` verbatim -- no duplicate SPE query implementation.

    This is the anti-hallucination boundary: everything in the returned
    package is either a real SPE observation or a plain-Python-computed
    fact about that observation -- nothing here is LLM-generated.
    """
    service = triage_result.affected_service if triage_result else None
    items: list[tuple[str, dict]] = []
    label_to_id: dict[str, uuid.UUID] = {}
    counter = 1

    started = time.monotonic()
    deployments = query_deployments(scenario, service=service, limit=VERIFICATION_DEPLOYMENT_QUERY_LIMIT)
    duration_ms = int((time.monotonic() - started) * 1000)
    deployment_tool_call = agent_executions.add_tool_call(
        agent_execution_id=execution_id,
        tool_name="spe.query_deployments",
        input={"service": service, "limit": VERIFICATION_DEPLOYMENT_QUERY_LIMIT},
        output={"count": len(deployments)},
        duration_ms=duration_ms,
    )
    deployment_time = deployments[0].timestamp if deployments else None

    deployment_payload = {
        "check": "deployment_timing",
        "deployment_observed": deployment_time is not None,
        "deployment_time": deployment_time.isoformat() if deployment_time else None,
        "deployment_count": len(deployments),
    }
    deployment_evidence = evidence.create(
        tool_call_id=deployment_tool_call.id,
        source="verification",
        raw_payload=deployment_payload,
        collected_at=deployment_time,
    )
    label = f"V{counter}"
    counter += 1
    label_to_id[label] = deployment_evidence.id
    items.append((label, deployment_payload))

    increased_flags: list[bool] = []
    for metric_name, check_name in _VERIFICATION_METRIC_CHECKS:
        started = time.monotonic()
        points = query_metrics(
            scenario, service=service, metric_name=metric_name, limit=VERIFICATION_METRIC_QUERY_LIMIT
        )
        duration_ms = int((time.monotonic() - started) * 1000)
        tool_call = agent_executions.add_tool_call(
            agent_execution_id=execution_id,
            tool_name="spe.query_metrics",
            input={"service": service, "metric_name": metric_name.value, "limit": VERIFICATION_METRIC_QUERY_LIMIT},
            output={"count": len(points)},
            duration_ms=duration_ms,
        )
        relationship = _metric_relationship(points, deployment_time)
        payload = {
            "check": check_name,
            "metric_name": metric_name.value,
            "before_count": relationship.before_count,
            "after_count": relationship.after_count,
            "before_mean": relationship.before_mean,
            "after_mean": relationship.after_mean,
            "increased": relationship.increased,
            "amplification_factor": relationship.amplification_factor,
        }
        if metric_name is MetricName.DB_QUERY_COUNT:
            payload["amplified"] = (
                relationship.amplification_factor is not None
                and relationship.amplification_factor >= AMPLIFICATION_THRESHOLD
            )
        if metric_name is MetricName.DB_CONNECTION_UTILIZATION_PCT:
            payload["after_max"] = relationship.after_max
            payload["saturated"] = bool(relationship.increased) and (
                relationship.after_max is not None and relationship.after_max >= SATURATION_THRESHOLD_PCT
            )
        metric_evidence = evidence.create(
            tool_call_id=tool_call.id, source="verification", raw_payload=payload, collected_at=deployment_time
        )
        label = f"V{counter}"
        counter += 1
        label_to_id[label] = metric_evidence.id
        items.append((label, payload))
        increased_flags.append(bool(relationship.increased))

    temporal_payload = {
        "check": "temporal_correlation",
        "deployment_observed": deployment_time is not None,
        "any_metric_increased_after_deployment": bool(deployment_time is not None and any(increased_flags)),
    }
    temporal_evidence = evidence.create(
        tool_call_id=deployment_tool_call.id,
        source="verification",
        raw_payload=temporal_payload,
        collected_at=deployment_time,
    )
    label = f"V{counter}"
    label_to_id[label] = temporal_evidence.id
    items.append((label, temporal_payload))

    return items, label_to_id


def build_verification_prompt(hypothesis: RCAHypothesis, items: list[tuple[str, dict]]) -> str:
    lines = [
        f"Hypothesis under verification: {hypothesis.description}",
        f"RCA's own reasoning for this hypothesis (context only -- not proof): {hypothesis.reasoning_summary}",
        "",
        "Observations (freshly re-queried from the production environment for this "
        "verification pass -- each already includes any relevant computed relationship; "
        "cite these labels, do not describe anything not listed here):",
        "",
    ]
    for label, payload in items:
        lines.append(f"[{label}] {json.dumps(payload, sort_keys=True, default=str)}")
    return "\n".join(lines)


def run_verification(
    *,
    incident_id: uuid.UUID,
    triage_result: TriageResult | None,
    hypotheses: list[RCAHypothesis],
    scenario: ScenarioEnvironment,
    llm: LLMProvider,
    agent_executions: AgentExecutionRepository,
    evidence: EvidenceRepository,
    hypotheses_repo: HypothesisRepository,
) -> VerificationOutcome:
    """Run one verification pass for one incident and persist the
    AgentExecution, verification ToolCalls, and (if a hypothesis was
    actually verified) VerificationResult record.

    Raises (after recording the execution as FAILED):
    - Exception from the SPE tools (a "tool failure") or LLMProviderError
      (or a subtype) from the LLM call -- both are caught together here
      because both happen during the same "gather real observations, then
      interpret them" phase, and both must be recorded identically: the
      execution failed, nothing was fabricated in their place.

    Any other exception (e.g. a persistence failure while creating the
    execution row itself) is not caught here -- the caller
    (app.graph.nodes.make_verification_node) is the documented outer
    safety net for that, same as every other real agent in this codebase.
    """
    execution = agent_executions.create_execution(incident_id=incident_id, agent_name=AgentName.VERIFICATION)

    try:
        selected = select_hypothesis_to_verify(
            hypotheses, incident_id=incident_id, hypotheses_repo=hypotheses_repo, evidence=evidence
        )
        if selected is None:
            agent_executions.add_tool_call(
                agent_execution_id=execution.id,
                tool_name="verification.select_hypothesis",
                input={"candidate_count": len(hypotheses)},
                output={"selected": None, "reason": "no viable hypothesis"},
            )
            agent_executions.mark_succeeded(execution.id)
            result = VerificationResult(
                hypothesis_id=None,
                status=VerificationStatus.INCONCLUSIVE,
                confirmed=False,
                unresolved=True,
                confidence=0.0,
                reasoning_summary="no viable hypothesis was available to verify",
                unresolved_questions=[
                    "no RCA hypothesis met the minimum viability requirements (exists in this "
                    "incident, meaningful description, confidence in [0,1], resolvable evidence "
                    "references)"
                ],
                summary="verification inconclusive: no viable hypothesis was available to verify",
            )
            return VerificationOutcome(execution_id=execution.id, result=result)

        items, label_to_id = build_verification_package(
            selected, triage_result, scenario, agent_executions, evidence, execution.id
        )
        prompt = build_verification_prompt(selected, items)

        started = time.monotonic()
        response = llm.generate_structured(prompt, VerificationContent, system_prompt=VERIFICATION_SYSTEM_PROMPT)
        duration_ms = int((time.monotonic() - started) * 1000)
    except Exception as exc:
        # Broad on purpose: a "tool failure" (the SPE query layer raising,
        # e.g. an unreachable/misbehaving scenario) and an LLMProviderError
        # both happen during this same "gather real observations, then
        # interpret them" phase and must be recorded identically -- the
        # execution failed, nothing was fabricated in their place.
        agent_executions.mark_failed(execution.id, error_message=str(exc))
        raise

    agent_executions.add_tool_call(
        agent_execution_id=execution.id,
        tool_name="llm.generate_structured",
        input={"prompt_version": VERIFICATION_PROMPT_VERSION, "hypothesis_id": str(selected.hypothesis_id)},
        output={
            "result": response.data.model_dump(mode="json"),
            "model": response.model,
            "usage": response.usage.model_dump() if response.usage else None,
        },
        duration_ms=duration_ms,
    )

    # Only ever link observations we actually retrieved and showed the
    # model -- a label the model invents that doesn't match anything in
    # the package is silently dropped, never trusted (ADR-022, extended
    # here to verification -- see ADR-025).
    supporting_ids = [
        label_to_id[ref] for ref in response.data.supporting_evidence_refs if ref in label_to_id
    ]
    contradicting_ids = [
        label_to_id[ref] for ref in response.data.contradicting_evidence_refs if ref in label_to_id
    ]
    # A label cited as both supporting and contradicting is incoherent --
    # supporting wins, same tie-break as RCA.
    contradicting_ids = [eid for eid in contradicting_ids if eid not in supporting_ids]

    status = response.data.status
    confidence = response.data.confidence
    # Deterministic validation performed outside the LLM (CLAUDE.md §5):
    # a CONFIRMED/REJECTED verdict with no validated evidence of the
    # matching kind is not trustworthy, regardless of what the model
    # itself claimed -- downgrade to INCONCLUSIVE rather than persisting
    # an unsupported strong verdict (see MAX_CONFIDENCE_WITHOUT_VALIDATED_OBSERVATIONS).
    if status is VerificationStatus.CONFIRMED and not supporting_ids:
        status = VerificationStatus.INCONCLUSIVE
    elif status is VerificationStatus.REJECTED and not contradicting_ids:
        status = VerificationStatus.INCONCLUSIVE
    if status is VerificationStatus.INCONCLUSIVE:
        confidence = min(confidence, MAX_CONFIDENCE_WITHOUT_VALIDATED_OBSERVATIONS)

    # `confirmed`/`unresolved` are derived from `status` alone -- the LLM
    # is never asked for a separate boolean, so there is nothing for it to
    # report inconsistently (CLAUDE.md §5, "do not blindly trust the
    # LLM's boolean").
    confirmed = status is VerificationStatus.CONFIRMED
    unresolved = status is VerificationStatus.INCONCLUSIVE

    # verification_result_evidence_links (existing schema, §5) has no
    # supporting/contradicting distinction, unlike hypothesis_evidence_links
    # -- see docs/DECISIONS.md ADR-025. The full split is preserved above
    # (in the returned VerificationResult and the ToolCall audit trail);
    # only the persisted link set is flattened.
    all_evidence_ids = list(dict.fromkeys([*supporting_ids, *contradicting_ids]))
    if selected.hypothesis_id is not None:
        hypotheses_repo.add_verification_result(
            hypothesis_id=selected.hypothesis_id,
            outcome=DBVerificationOutcome.CONFIRMED if confirmed else DBVerificationOutcome.REFUTED,
            reasoning=response.data.reasoning_summary,
            evidence_ids=all_evidence_ids,
        )
    agent_executions.mark_succeeded(execution.id)

    result = VerificationResult(
        hypothesis_id=selected.hypothesis_id,
        status=status,
        confirmed=confirmed,
        unresolved=unresolved,
        confidence=confidence,
        supporting_evidence_ids=supporting_ids,
        contradicting_evidence_ids=contradicting_ids,
        observation_ids=list(label_to_id.values()),
        reasoning_summary=response.data.reasoning_summary,
        unresolved_questions=response.data.unresolved_questions,
        summary=response.data.reasoning_summary,
    )
    return VerificationOutcome(execution_id=execution.id, result=result)
