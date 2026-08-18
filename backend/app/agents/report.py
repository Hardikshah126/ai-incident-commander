"""Final Report -- Milestone 13.

`docs/ROADMAP.md`'s own Milestone 13 objective has always been "LLM-assisted
natural-language report layered over already-persisted structured state"
(unlike the Action Planner, this is not an override of an earlier
deterministic plan -- see docs/DECISIONS.md ADR-026 for that distinct
case). CLAUDE.md §5 lists "natural-language report generation" as one of
the explicit allowed LLM uses.

The LLM's *only* job is prose: turning already-decided facts into a
readable narrative. It is never asked to decide anything, and nothing it
writes ever becomes part of the authoritative record -- `structured_summary`
(the queryable, audited half of the persisted `IncidentReport`) is built
entirely by `build_structured_summary` below, straight from the same
already-validated `IncidentState` inputs, never from the model's output.
This is the same "deterministic code over LLM reasoning" pattern ADR-024
applied to RCA confidence and ADR-026 applied to `requires_human_approval`,
taken to its logical limit here: the model cannot corrupt the audited
record even if its prose is imperfect, because the record never reads
anything back from it.

Boundaries (same layering as every other agent -- see app.agents.triage's
module docstring):
- Only imports `LLMProvider` from `app.llm` -- never a concrete provider.
- Only imports repositories from `app.repositories` -- never opens a
  SQLAlchemy `Session` itself.
- No LangGraph/`app.graph` import here -- `app.graph.nodes.make_final_report_node`
  is the adapter between this agent and the graph. Approval state is taken
  as a plain `ApprovalDecision | None` (`app.db.models`, already reused
  elsewhere with no lossy conversion -- see ADR-026/ADR-027), not the
  graph-only `ApprovalStatus`, so this module never needs an `app.graph`
  import.
- Takes every upstream typed result (`TriageResult`, `Finding`s,
  `RCAHypothesis`es, `VerificationResult`, `RecommendedActionResult`)
  directly, like every downstream agent takes its predecessor's output --
  never re-reads Evidence/Finding rows itself.
"""

import time
import uuid
from datetime import datetime
from typing import NamedTuple

from pydantic import BaseModel

from app.agents.finding import Finding
from app.agents.rca import RCAHypothesis
from app.agents.triage import TriageResult
from app.agents.verification import VerificationResult
from app.agents.action_planner import RecommendedActionResult
from app.db.models import AgentName, ApprovalDecision
from app.llm.base import LLMProvider
from app.llm.errors import LLMProviderError
from app.repositories.agent_execution_repository import AgentExecutionRepository
from app.repositories.report_repository import ReportRepository

REPORT_PROMPT_VERSION = "report-v1"

REPORT_SYSTEM_PROMPT = f"""\
You are the Final Report agent for an automated incident-investigation system \
(prompt version: {REPORT_PROMPT_VERSION}).

You are given the complete, already-decided facts about a finished incident \
investigation: triage classification, the findings each investigation area \
reported, the competing root-cause hypotheses that were considered, which one \
verification confirmed (or why none was confirmed), the recommended remediation \
action, and the human approval decision. Every judgment call has already been made \
by earlier stages -- your only job is to write ONE clear, professional natural-\
language incident report narrative that explains what happened, in plain English, \
for a human reader (an on-call engineer or their manager) who was not present during \
the investigation.

Rules:
- Base the narrative ONLY on the facts given below. Do not invent evidence, \
  timestamps, services, hypotheses, confidence values, or decisions that are not \
  present in the input.
- Explain what was investigated, what was found, which hypothesis was preferred and \
  why (citing the reasoning already given, not inventing new reasoning), what \
  contradicted it if anything did, how confident the verification was, what action \
  was recommended and why it was classified as safe or risky, and what the human \
  approval decision was.
- If verification did not confirm a hypothesis, or the investigation could not \
  proceed at all, say so plainly rather than implying a confirmed root cause exists.
- Do not claim any action was executed -- only that it was recommended and what the \
  approval decision on it was.
- Return ONLY the requested structured output: one narrative, no other fields.
"""


class ReportContent(BaseModel):
    """What the LLM actually generates -- narrative prose only. No other
    field exists here on purpose: nothing else about this report is ever
    taken from the model (see module docstring)."""

    narrative: str


class IncidentReportResult(BaseModel):
    """The full, persisted-ready result -- what `IncidentState.final_report`
    holds. `report_id` is `None` only on the rare in-memory-only fallback
    path (the report agent's own LLM call failed after everything upstream
    already succeeded) -- see `app.graph.nodes.make_final_report_node`."""

    report_id: uuid.UUID | None
    incident_id: uuid.UUID
    narrative: str
    structured_summary: dict
    generated_at: datetime | None


class ReportOutcome(NamedTuple):
    execution_id: uuid.UUID
    result: IncidentReportResult


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def build_structured_summary(
    *,
    incident_id: uuid.UUID,
    raw_trigger: dict,
    triage_result: TriageResult | None,
    findings: list[Finding],
    hypotheses: list[RCAHypothesis],
    overall_confidence: float | None,
    disagreement: bool,
    disagreement_reason: str | None,
    verification_result: VerificationResult | None,
    recommended_action: RecommendedActionResult | None,
    approval_decision: ApprovalDecision | None,
    approval_id: uuid.UUID | None,
    approval_decided_at: datetime | None,
    rejection_reason: str | None,
    evidence_ids: list[uuid.UUID],
    agent_execution_ids: list[uuid.UUID],
) -> dict:
    """Deterministic, LLM-free construction of the authoritative half of the
    persisted report -- every field here traces directly to an already-
    persisted row referenced by id, answering the project brief's ten
    questions (what/when/which service/evidence/hypotheses considered/why
    preferred/contradicting evidence/confidence/recommended action/why
    safe-or-risky) without needing to trust any prose."""
    return {
        "incident_id": str(incident_id),
        "raw_trigger": raw_trigger,
        "triage": (
            {
                "severity": triage_result.severity.value,
                "affected_service": triage_result.affected_service,
                "summary": triage_result.summary,
                "suspected_impact": triage_result.suspected_impact,
                "time_window_start": _iso(triage_result.time_window_start),
                "time_window_end": _iso(triage_result.time_window_end),
                "confidence": triage_result.confidence,
                "reasoning_summary": triage_result.reasoning_summary,
            }
            if triage_result
            else None
        ),
        "findings": [
            {
                "source": f.source,
                "summary": f.summary,
                "confidence": f.confidence,
                "evidence_refs": f.evidence_refs,
                "reasoning_summary": f.reasoning_summary,
            }
            for f in findings
        ],
        "hypotheses_considered": [
            {
                "hypothesis_id": str(h.hypothesis_id),
                "description": h.description,
                "confidence": h.confidence,
                "reasoning_summary": h.reasoning_summary,
                "assumptions": h.assumptions,
                "supporting_evidence_ids": [str(e) for e in h.supporting_evidence_ids],
                "contradicting_evidence_ids": [str(e) for e in h.contradicting_evidence_ids],
                "preferred": bool(
                    verification_result and h.hypothesis_id == verification_result.hypothesis_id
                ),
            }
            for h in hypotheses
        ],
        "overall_confidence": overall_confidence,
        "disagreement": disagreement,
        "disagreement_reason": disagreement_reason,
        "verification": (
            {
                "hypothesis_id": str(verification_result.hypothesis_id)
                if verification_result.hypothesis_id
                else None,
                "status": verification_result.status.value,
                "confirmed": verification_result.confirmed,
                "unresolved": verification_result.unresolved,
                "confidence": verification_result.confidence,
                "supporting_evidence_ids": [
                    str(e) for e in verification_result.supporting_evidence_ids
                ],
                "contradicting_evidence_ids": [
                    str(e) for e in verification_result.contradicting_evidence_ids
                ],
                "observation_ids": [str(e) for e in verification_result.observation_ids],
                "reasoning_summary": verification_result.reasoning_summary,
                "summary": verification_result.summary,
                "unresolved_questions": verification_result.unresolved_questions,
            }
            if verification_result
            else None
        ),
        "recommended_action": (
            {
                "action_id": str(recommended_action.action_id),
                "action": recommended_action.action,
                "rationale": recommended_action.rationale,
                "risk_level": recommended_action.risk_level.value,
                "expected_impact": recommended_action.expected_impact,
                "rollback_plan": recommended_action.rollback_plan,
                "requires_human_approval": recommended_action.requires_human_approval,
                "confidence": recommended_action.confidence,
            }
            if recommended_action
            else None
        ),
        "approval": {
            "decision": approval_decision.value if approval_decision else "PENDING",
            "approval_id": str(approval_id) if approval_id else None,
            "decided_at": _iso(approval_decided_at),
            "rejection_reason": rejection_reason,
        },
        "audit": {
            "evidence_ids": [str(e) for e in evidence_ids],
            "agent_execution_ids": [str(e) for e in agent_execution_ids],
        },
    }


def build_report_prompt(structured_summary: dict) -> str:
    triage = structured_summary["triage"]
    verification = structured_summary["verification"]
    action = structured_summary["recommended_action"]
    approval = structured_summary["approval"]

    lines = [f"Incident {structured_summary['incident_id']}."]

    if triage:
        lines.append(
            f"Triage: severity={triage['severity']}, affected_service={triage['affected_service']}. "
            f"{triage['summary']} Suspected impact: {triage['suspected_impact']}."
        )
    else:
        lines.append("Triage did not produce a usable classification for this incident.")

    if structured_summary["findings"]:
        lines.append("Investigation findings:")
        for f in structured_summary["findings"]:
            lines.append(f"  - [{f['source']}] {f['summary']} (confidence {f['confidence']})")
    else:
        lines.append("No investigation findings were produced.")

    if structured_summary["hypotheses_considered"]:
        lines.append("Hypotheses considered:")
        for h in structured_summary["hypotheses_considered"]:
            marker = "PREFERRED" if h["preferred"] else "not preferred"
            lines.append(
                f"  - ({marker}, confidence {h['confidence']}) {h['description']} -- "
                f"{h['reasoning_summary']}"
            )
    else:
        lines.append("No hypotheses were formed.")

    if verification:
        lines.append(
            f"Verification: status={verification['status']}, confidence={verification['confidence']}. "
            f"{verification['summary']}"
        )
    else:
        lines.append("Verification did not run.")

    if action:
        lines.append(
            f"Recommended action: {action['action']} (risk={action['risk_level']}, "
            f"requires_human_approval={action['requires_human_approval']}). "
            f"Rationale: {action['rationale']}"
        )
    else:
        lines.append("No action was recommended.")

    lines.append(f"Human approval decision: {approval['decision']}.")
    if approval["rejection_reason"]:
        lines.append(f"Rejection reason: {approval['rejection_reason']}")

    return "\n".join(lines)


def _terminal_failure_report(
    *,
    incident_id: uuid.UUID,
    errors: list[str],
    structured_summary: dict,
    agent_executions: AgentExecutionRepository,
    reports: ReportRepository,
    execution_id: uuid.UUID,
) -> IncidentReportResult:
    """All investigation branches failed -- there is no finding, hypothesis,
    or verification for a model to reason about. Deterministically records
    why, exactly like `action_planner._escalate_without_calling_the_model`
    never calls the LLM when there is nothing real to reason about."""
    agent_executions.add_tool_call(
        agent_execution_id=execution_id,
        tool_name="report.terminal_failure",
        input={"error_count": len(errors)},
        output={"reason": "all investigation branches failed"},
    )
    narrative = (
        f"Investigation of incident {incident_id} could not proceed: "
        f"all investigation branches failed ({'; '.join(errors)})."
    )
    report_row = reports.create(
        incident_id=incident_id, narrative=narrative, structured_summary=structured_summary
    )
    return IncidentReportResult(
        report_id=report_row.id,
        incident_id=incident_id,
        narrative=narrative,
        structured_summary=structured_summary,
        generated_at=report_row.generated_at,
    )


def run_report_generation(
    *,
    incident_id: uuid.UUID,
    raw_trigger: dict,
    investigation_failed: bool,
    errors: list[str],
    triage_result: TriageResult | None,
    findings: list[Finding],
    hypotheses: list[RCAHypothesis],
    overall_confidence: float | None,
    disagreement: bool,
    disagreement_reason: str | None,
    verification_result: VerificationResult | None,
    recommended_action: RecommendedActionResult | None,
    approval_decision: ApprovalDecision | None,
    approval_id: uuid.UUID | None,
    approval_decided_at: datetime | None,
    rejection_reason: str | None,
    evidence_ids: list[uuid.UUID],
    agent_execution_ids: list[uuid.UUID],
    llm: LLMProvider,
    agent_executions: AgentExecutionRepository,
    reports: ReportRepository,
) -> ReportOutcome:
    """Run one report-generation pass for one incident and persist the
    AgentExecution and IncidentReport records.

    Raises (after recording the execution as FAILED):
    - LLMProviderError (or a subtype from app.llm.errors) on any provider
      failure, including a malformed structured response. Only possible on
      the normal path -- the terminal-investigation-failure path never
      calls the LLM.

    Any other exception (e.g. a persistence failure while creating the
    execution row itself) is not caught here -- the caller
    (app.graph.nodes.make_final_report_node) is the documented outer
    safety net for that, same as every other real agent in this codebase.
    """
    execution = agent_executions.create_execution(incident_id=incident_id, agent_name=AgentName.REPORT_GENERATION)

    structured_summary = build_structured_summary(
        incident_id=incident_id,
        raw_trigger=raw_trigger,
        triage_result=triage_result,
        findings=findings,
        hypotheses=hypotheses,
        overall_confidence=overall_confidence,
        disagreement=disagreement,
        disagreement_reason=disagreement_reason,
        verification_result=verification_result,
        recommended_action=recommended_action,
        approval_decision=approval_decision,
        approval_id=approval_id,
        approval_decided_at=approval_decided_at,
        rejection_reason=rejection_reason,
        evidence_ids=evidence_ids,
        agent_execution_ids=agent_execution_ids,
    )

    if investigation_failed:
        try:
            result = _terminal_failure_report(
                incident_id=incident_id,
                errors=errors,
                structured_summary=structured_summary,
                agent_executions=agent_executions,
                reports=reports,
                execution_id=execution.id,
            )
        except Exception as exc:
            agent_executions.mark_failed(execution.id, error_message=str(exc))
            raise
        agent_executions.mark_succeeded(execution.id)
        return ReportOutcome(execution_id=execution.id, result=result)

    try:
        prompt = build_report_prompt(structured_summary)
        started = time.monotonic()
        response = llm.generate_structured(prompt, ReportContent, system_prompt=REPORT_SYSTEM_PROMPT)
        duration_ms = int((time.monotonic() - started) * 1000)
    except LLMProviderError as exc:
        agent_executions.mark_failed(execution.id, error_message=str(exc))
        raise

    agent_executions.add_tool_call(
        agent_execution_id=execution.id,
        tool_name="llm.generate_structured",
        input={"prompt_version": REPORT_PROMPT_VERSION, "incident_id": str(incident_id)},
        output={
            "result": response.data.model_dump(mode="json"),
            "model": response.model,
            "usage": response.usage.model_dump() if response.usage else None,
        },
        duration_ms=duration_ms,
    )

    report_row = reports.create(
        incident_id=incident_id,
        narrative=response.data.narrative,
        structured_summary=structured_summary,
    )
    agent_executions.mark_succeeded(execution.id)

    result = IncidentReportResult(
        report_id=report_row.id,
        incident_id=incident_id,
        narrative=response.data.narrative,
        structured_summary=structured_summary,
        generated_at=report_row.generated_at,
    )
    return ReportOutcome(execution_id=execution.id, result=result)
