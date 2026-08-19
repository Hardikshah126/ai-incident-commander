"""Minimal read API + one approval-decision endpoint for the Phase 2
frontend. Route Handler -> validation (Pydantic) -> service
(submit_approval_decision, already real) -> repository -> database --
the same layering every other real entry point in this codebase uses
(app.graph.nodes). No new persistence, no new business logic: every
field returned here is either a real column/relationship the existing
repository layer already exposes, or (Triage/Verification only -- see
docs/DECISIONS.md ADR-025 for why those two have no dedicated
"full-fidelity" table) read back from the same persisted
`ToolCall.output` JSONB the graph itself already wrote during the real
run. Never computed by guessing, never fabricated.
"""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.agents.verification import VerificationResult as VerificationResultDomain
from app.agents.verification import VerificationStatus
from app.api.schemas import (
    AgentExecutionOut,
    ApprovalDecisionRequestIn,
    ApprovalOut,
    EvidenceOut,
    FindingOut,
    HypothesisOut,
    IncidentDetailOut,
    IncidentListItem,
    RecommendedActionOut,
    ReportOut,
    TriageOut,
    VerificationOut,
)
from app.db.models import (
    AgentExecution,
    AgentName,
    EvidenceRelationship,
    Incident,
    VerificationOutcome,
)
from app.db.session import get_db
from app.repositories.action_repository import ActionRepository
from app.repositories.agent_execution_repository import AgentExecutionRepository
from app.repositories.hypothesis_repository import HypothesisRepository
from app.repositories.incident_repository import IncidentRepository
from app.repositories.report_repository import ReportRepository
from app.services.approval_service import ApprovalDecisionRequest, submit_approval_decision

router = APIRouter(prefix="/incidents", tags=["incidents"])

_SOURCE_BY_AGENT: dict[AgentName, str] = {
    AgentName.LOGS_INVESTIGATION: "logs",
    AgentName.METRICS_INVESTIGATION: "metrics",
    AgentName.DEPLOYMENT_INVESTIGATION: "deployment",
}


def _llm_result(execution: AgentExecution) -> dict[str, Any] | None:
    """The exact structured LLM response persisted for this execution's
    `llm.generate_structured` call, if it made one -- same shape every
    real agent already writes (see e.g. app/agents/triage.py)."""
    for tc in execution.tool_calls:
        if tc.tool_name == "llm.generate_structured" and tc.output:
            result = tc.output.get("result")
            if isinstance(result, dict):
                return result
    return None


def _build_triage(incident: Incident, execution: AgentExecution | None) -> TriageOut | None:
    if execution is None:
        return None
    data = _llm_result(execution)
    return TriageOut(
        severity=(data or {}).get("severity", incident.severity),
        affected_service=(data or {}).get("affected_service", incident.service),
        summary=(data or {}).get("summary"),
        suspected_impact=(data or {}).get("suspected_impact"),
        investigation_plan=(data or {}).get("investigation_plan", []),
        confidence=(data or {}).get("confidence"),
        reasoning_summary=(data or {}).get("reasoning_summary"),
    )


def _build_verification(
    hypotheses: list, verification_execution: AgentExecution | None
) -> VerificationOut | None:
    """`hypotheses` must already have `.verification_results` accessible
    (lazy-loaded within the current session is fine -- see callers). At
    most one hypothesis per incident is ever actually verified in the
    current topology, so the first one found is authoritative."""
    for h in hypotheses:
        if not h.verification_results:
            continue
        vr = h.verification_results[0]
        data = _llm_result(verification_execution) if verification_execution is not None else None
        status = (data or {}).get("status") or (
            "CONFIRMED" if vr.outcome is VerificationOutcome.CONFIRMED else "REJECTED"
        )
        return VerificationOut(
            hypothesis_id=vr.hypothesis_id,
            status=status,
            confidence=(data or {}).get("confidence"),
            reasoning_summary=(data or {}).get("reasoning_summary", vr.reasoning),
            unresolved_questions=(data or {}).get("unresolved_questions", []),
            supporting_evidence_refs=(data or {}).get("supporting_evidence_refs", []),
            contradicting_evidence_refs=(data or {}).get("contradicting_evidence_refs", []),
        )
    return None


def _assemble_incident_detail(
    session: Session,
    incident: Incident,
) -> IncidentDetailOut:
    executions = AgentExecutionRepository(session).list_for_incident(incident.id)
    executions_by_agent = {e.agent_name: e for e in executions}
    hypotheses_repo = HypothesisRepository(session)
    actions_repo = ActionRepository(session)
    reports_repo = ReportRepository(session)

    agent_executions_out: list[AgentExecutionOut] = []
    findings_out: list[FindingOut] = []
    evidence_out: list[EvidenceOut] = []

    for execution in executions:
        tool_call_count = len(execution.tool_calls)
        evidence_count = 0
        for tc in execution.tool_calls:
            evidence_count += len(tc.evidence)
            for ev in tc.evidence:
                evidence_out.append(
                    EvidenceOut(id=ev.id, source=ev.source, raw_payload=ev.raw_payload, collected_at=ev.collected_at)
                )
        agent_executions_out.append(
            AgentExecutionOut(
                agent_name=execution.agent_name.value,
                status=execution.status.value,
                tool_call_count=tool_call_count,
                evidence_count=evidence_count,
            )
        )
        source = _SOURCE_BY_AGENT.get(execution.agent_name)
        if source is not None:
            for f in execution.findings:
                findings_out.append(
                    FindingOut(
                        source=source,
                        summary=f.finding_text,
                        confidence=float(f.confidence),
                        evidence_refs=[],
                        reasoning_summary=f.reasoning_summary,
                    )
                )

    triage_execution = executions_by_agent.get(AgentName.TRIAGE)
    triage_out = _build_triage(incident, triage_execution)

    hypotheses = hypotheses_repo.list_for_incident(incident.id)
    verification_out = _build_verification(hypotheses, executions_by_agent.get(AgentName.VERIFICATION))

    hypotheses_out: list[HypothesisOut] = []
    for h in hypotheses:
        supporting = sum(1 for link in h.evidence_links if link.relationship_type is EvidenceRelationship.SUPPORTING)
        contradicting = sum(
            1 for link in h.evidence_links if link.relationship_type is EvidenceRelationship.CONTRADICTING
        )
        hypotheses_out.append(
            HypothesisOut(
                hypothesis_id=h.id,
                description=h.description,
                confidence=float(h.confidence),
                reasoning_summary=None,
                assumptions=[],
                supporting_evidence_count=supporting,
                contradicting_evidence_count=contradicting,
                preferred=verification_out is not None and verification_out.hypothesis_id == h.id,
            )
        )
    overall_confidence = max((float(h.confidence) for h in hypotheses), default=None)

    actions = actions_repo.list_actions_for_incident(incident.id)
    actions_out = [
        RecommendedActionOut(
            action_id=a.id,
            action=a.description,
            rationale=a.rationale,
            risk_level=a.risk_level.value,
            expected_impact=a.expected_impact,
            rollback_plan=a.rollback_plan,
            requires_human_approval=a.requires_human_approval,
            confidence=float(a.confidence),
        )
        for a in actions
    ]

    approval_out: ApprovalOut | None = None
    latest_action = actions[-1] if actions else None
    if latest_action is not None:
        approvals = actions_repo.list_approvals_for_action(latest_action.id)
        if approvals:
            ap = approvals[0]
            approval_out = ApprovalOut(
                approval_id=ap.id,
                decision=ap.decision.value,
                decided_at=ap.decided_at,
                rejection_reason=ap.rejection_reason,
            )
        else:
            approval_out = ApprovalOut(approval_id=None, decision="PENDING", decided_at=None, rejection_reason=None)

    report_row = reports_repo.get_for_incident(incident.id)
    report_out = (
        ReportOut(
            report_id=report_row.id,
            narrative=report_row.narrative,
            structured_summary=report_row.structured_summary,
            generated_at=report_row.generated_at,
        )
        if report_row
        else None
    )

    return IncidentDetailOut(
        incident_id=incident.id,
        title=incident.title,
        service=incident.service,
        severity=incident.severity,
        status=incident.status.value,
        created_at=incident.created_at,
        triage=triage_out,
        findings=findings_out,
        hypotheses=hypotheses_out,
        overall_confidence=overall_confidence,
        verification=verification_out,
        recommended_actions=actions_out,
        approval=approval_out,
        report=report_out,
        evidence=evidence_out,
        agent_executions=agent_executions_out,
    )


@router.get("", response_model=list[IncidentListItem])
def list_incidents(db: Session = Depends(get_db)) -> list[IncidentListItem]:
    rows = IncidentRepository(db).list_all()
    return [
        IncidentListItem(
            incident_id=i.id,
            title=i.title,
            service=i.service,
            severity=i.severity,
            status=i.status.value,
            created_at=i.created_at,
        )
        for i in rows
    ]


@router.get("/{incident_id}", response_model=IncidentDetailOut)
def get_incident(incident_id: uuid.UUID, db: Session = Depends(get_db)) -> IncidentDetailOut:
    incident = IncidentRepository(db).get(incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    return _assemble_incident_detail(db, incident)


@router.post("/{incident_id}/approval", response_model=ApprovalOut)
def submit_approval(
    incident_id: uuid.UUID, body: ApprovalDecisionRequestIn, db: Session = Depends(get_db)
) -> ApprovalOut:
    incident = IncidentRepository(db).get(incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")

    actions_repo = ActionRepository(db)
    hypotheses_repo = HypothesisRepository(db)
    actions = actions_repo.list_actions_for_incident(incident_id)
    if not actions:
        raise HTTPException(status_code=409, detail="No recommended action exists for this incident yet")
    action = actions[-1]

    hypotheses = hypotheses_repo.list_for_incident(incident_id)
    verification_out = _build_verification(hypotheses, None)
    verification_domain: VerificationResultDomain | None = None
    if verification_out is not None:
        verification_domain = VerificationResultDomain(
            hypothesis_id=verification_out.hypothesis_id,
            status=VerificationStatus(verification_out.status),
            confirmed=verification_out.status == "CONFIRMED",
            unresolved=verification_out.status != "CONFIRMED",
            confidence=verification_out.confidence or 0.0,
            reasoning_summary=verification_out.reasoning_summary,
            summary=verification_out.reasoning_summary,
        )

    try:
        outcome = submit_approval_decision(
            incident_id=incident_id,
            recommended_action_id=action.id,
            verification_result=verification_domain,
            decision_request=ApprovalDecisionRequest(
                decision=body.decision, rejection_reason=body.rejection_reason
            ),
            actions=actions_repo,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    if outcome.error:
        raise HTTPException(status_code=409, detail=outcome.error)

    return ApprovalOut(
        approval_id=outcome.approval_id,
        decision=(outcome.decision.value if outcome.decision else "PENDING"),
        decided_at=outcome.decided_at,
        rejection_reason=outcome.rejection_reason,
    )
