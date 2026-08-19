"""Read-only response schemas + the one write request schema for the
Phase 2 frontend API. Deliberately thin: every field here is either a
direct column/relationship already persisted by the existing repository
layer, or (for Triage/Verification, which CLAUDE.md/ADR-025 document as
having no dedicated "full fidelity" table -- the coarser columns are
correct on purpose) read back from the same real, persisted
`ToolCall.output` JSONB the graph itself wrote during the run. Nothing
here is computed, guessed, or fabricated -- see app/api/incidents.py for
where each field actually comes from.
"""

import uuid
from datetime import datetime

from pydantic import BaseModel

from app.db.models import ApprovalDecision


class IncidentListItem(BaseModel):
    incident_id: uuid.UUID
    title: str
    service: str | None
    severity: str | None
    status: str
    created_at: datetime


class AgentExecutionOut(BaseModel):
    agent_name: str
    status: str
    tool_call_count: int
    evidence_count: int


class TriageOut(BaseModel):
    severity: str | None
    affected_service: str | None
    summary: str | None
    suspected_impact: str | None
    investigation_plan: list[str]
    confidence: float | None
    reasoning_summary: str | None


class FindingOut(BaseModel):
    source: str
    summary: str
    confidence: float
    evidence_refs: list[str]
    reasoning_summary: str


class HypothesisOut(BaseModel):
    hypothesis_id: uuid.UUID
    description: str
    confidence: float
    reasoning_summary: str | None
    assumptions: list[str]
    supporting_evidence_count: int
    contradicting_evidence_count: int
    preferred: bool


class VerificationOut(BaseModel):
    hypothesis_id: uuid.UUID | None
    status: str
    confidence: float | None
    reasoning_summary: str
    unresolved_questions: list[str]
    supporting_evidence_refs: list[str]
    contradicting_evidence_refs: list[str]


class RecommendedActionOut(BaseModel):
    action_id: uuid.UUID
    action: str
    rationale: str
    risk_level: str
    expected_impact: str
    rollback_plan: str
    requires_human_approval: bool
    confidence: float


class ApprovalOut(BaseModel):
    approval_id: uuid.UUID | None
    decision: str
    decided_at: datetime | None
    rejection_reason: str | None


class ReportOut(BaseModel):
    report_id: uuid.UUID | None
    narrative: str
    structured_summary: dict
    generated_at: datetime | None


class EvidenceOut(BaseModel):
    id: uuid.UUID
    source: str
    raw_payload: dict
    collected_at: datetime | None


class IncidentDetailOut(BaseModel):
    incident_id: uuid.UUID
    title: str
    service: str | None
    severity: str | None
    status: str
    created_at: datetime

    triage: TriageOut | None
    findings: list[FindingOut]
    hypotheses: list[HypothesisOut]
    overall_confidence: float | None
    verification: VerificationOut | None
    recommended_actions: list[RecommendedActionOut]
    approval: ApprovalOut | None
    report: ReportOut | None
    evidence: list[EvidenceOut]
    agent_executions: list[AgentExecutionOut]


class ApprovalDecisionRequestIn(BaseModel):
    decision: ApprovalDecision
    rejection_reason: str | None = None
