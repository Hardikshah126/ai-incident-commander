"""SQLAlchemy ORM models for every table in docs/ARCHITECTURE.md §5.

Three join tables (FindingEvidenceLink, HypothesisEvidenceLink,
VerificationResultEvidenceLink) implement the "evidence refs" / "supporting
and contradicting evidence refs" relationships that §5 names but does not
give a concrete relational shape to — see docs/DECISIONS.md ADR-015.
"""

import enum
import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Numeric, Text
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.base import Base

# Embedding dimension for docs/DECISIONS.md ADR-011 (local sentence-transformers,
# all-MiniLM-L6-v2).
RUNBOOK_EMBEDDING_DIM = 384


class IncidentStatus(str, enum.Enum):
    NEW = "NEW"
    INVESTIGATING = "INVESTIGATING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    RESOLVED = "RESOLVED"
    CLOSED = "CLOSED"


class AgentName(str, enum.Enum):
    TRIAGE = "TRIAGE"
    LOGS_INVESTIGATION = "LOGS_INVESTIGATION"
    METRICS_INVESTIGATION = "METRICS_INVESTIGATION"
    DEPLOYMENT_INVESTIGATION = "DEPLOYMENT_INVESTIGATION"
    ROOT_CAUSE_ANALYSIS = "ROOT_CAUSE_ANALYSIS"
    VERIFICATION = "VERIFICATION"
    ACTION_PLANNING = "ACTION_PLANNING"
    REPORT_GENERATION = "REPORT_GENERATION"


class ExecutionStatus(str, enum.Enum):
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


class HypothesisStatus(str, enum.Enum):
    PROPOSED = "PROPOSED"
    VERIFIED = "VERIFIED"
    REFUTED = "REFUTED"


class EvidenceRelationship(str, enum.Enum):
    SUPPORTING = "SUPPORTING"
    CONTRADICTING = "CONTRADICTING"


class VerificationOutcome(str, enum.Enum):
    CONFIRMED = "CONFIRMED"
    REFUTED = "REFUTED"


class RiskLevel(str, enum.Enum):
    SAFE = "SAFE"
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class ApprovalDecision(str, enum.Enum):
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


class Incident(Base):
    __tablename__ = "incidents"

    id: Mapped[uuid.UUID] = _uuid_pk()
    title: Mapped[str] = mapped_column(Text, nullable=False)
    raw_trigger: Mapped[dict] = mapped_column(JSONB, nullable=False)
    status: Mapped[IncidentStatus] = mapped_column(
        SAEnum(IncidentStatus, name="incident_status"),
        nullable=False,
        default=IncidentStatus.NEW,
        index=True,
    )
    service: Mapped[str | None] = mapped_column(Text, nullable=True)
    severity: Mapped[str | None] = mapped_column(Text, nullable=True)
    detected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    agent_executions: Mapped[list["AgentExecution"]] = relationship(
        back_populates="incident", cascade="all, delete-orphan"
    )
    hypotheses: Mapped[list["Hypothesis"]] = relationship(
        back_populates="incident", cascade="all, delete-orphan"
    )
    recommended_actions: Mapped[list["RecommendedAction"]] = relationship(
        back_populates="incident", cascade="all, delete-orphan"
    )
    report: Mapped["IncidentReport | None"] = relationship(
        back_populates="incident", cascade="all, delete-orphan"
    )


class AgentExecution(Base):
    __tablename__ = "agent_executions"

    id: Mapped[uuid.UUID] = _uuid_pk()
    incident_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    agent_name: Mapped[AgentName] = mapped_column(
        SAEnum(AgentName, name="agent_name"), nullable=False
    )
    status: Mapped[ExecutionStatus] = mapped_column(
        SAEnum(ExecutionStatus, name="execution_status"),
        nullable=False,
        default=ExecutionStatus.RUNNING,
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    incident: Mapped["Incident"] = relationship(back_populates="agent_executions")
    tool_calls: Mapped[list["ToolCall"]] = relationship(
        back_populates="agent_execution", cascade="all, delete-orphan"
    )
    findings: Mapped[list["Finding"]] = relationship(
        back_populates="agent_execution", cascade="all, delete-orphan"
    )


class ToolCall(Base):
    __tablename__ = "tool_calls"

    id: Mapped[uuid.UUID] = _uuid_pk()
    agent_execution_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_executions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tool_name: Mapped[str] = mapped_column(Text, nullable=False)
    input: Mapped[dict] = mapped_column(JSONB, nullable=False)
    output: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    agent_execution: Mapped["AgentExecution"] = relationship(back_populates="tool_calls")
    evidence: Mapped[list["Evidence"]] = relationship(
        back_populates="tool_call", cascade="all, delete-orphan"
    )


class Evidence(Base):
    __tablename__ = "evidence"

    id: Mapped[uuid.UUID] = _uuid_pk()
    tool_call_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tool_calls.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source: Mapped[str] = mapped_column(Text, nullable=False)
    raw_payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    collected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    tool_call: Mapped["ToolCall"] = relationship(back_populates="evidence")
    finding_links: Mapped[list["FindingEvidenceLink"]] = relationship(
        back_populates="evidence", cascade="all, delete-orphan"
    )
    hypothesis_links: Mapped[list["HypothesisEvidenceLink"]] = relationship(
        back_populates="evidence", cascade="all, delete-orphan"
    )
    verification_result_links: Mapped[list["VerificationResultEvidenceLink"]] = relationship(
        back_populates="evidence", cascade="all, delete-orphan"
    )


class Finding(Base):
    __tablename__ = "findings"
    __table_args__ = (
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    agent_execution_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_executions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    finding_text: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_source: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float] = mapped_column(Numeric(3, 2), nullable=False)
    reasoning_summary: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    agent_execution: Mapped["AgentExecution"] = relationship(back_populates="findings")
    evidence_links: Mapped[list["FindingEvidenceLink"]] = relationship(
        back_populates="finding", cascade="all, delete-orphan"
    )


class FindingEvidenceLink(Base):
    __tablename__ = "finding_evidence_links"

    finding_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("findings.id", ondelete="CASCADE"), primary_key=True
    )
    evidence_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("evidence.id", ondelete="CASCADE"), primary_key=True
    )

    finding: Mapped["Finding"] = relationship(back_populates="evidence_links")
    evidence: Mapped["Evidence"] = relationship(back_populates="finding_links")


class Hypothesis(Base):
    __tablename__ = "hypotheses"
    __table_args__ = (
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    incident_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    description: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float] = mapped_column(Numeric(3, 2), nullable=False)
    status: Mapped[HypothesisStatus] = mapped_column(
        SAEnum(HypothesisStatus, name="hypothesis_status"),
        nullable=False,
        default=HypothesisStatus.PROPOSED,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    incident: Mapped["Incident"] = relationship(back_populates="hypotheses")
    evidence_links: Mapped[list["HypothesisEvidenceLink"]] = relationship(
        back_populates="hypothesis", cascade="all, delete-orphan"
    )
    verification_results: Mapped[list["VerificationResult"]] = relationship(
        back_populates="hypothesis", cascade="all, delete-orphan"
    )


class HypothesisEvidenceLink(Base):
    __tablename__ = "hypothesis_evidence_links"

    hypothesis_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("hypotheses.id", ondelete="CASCADE"), primary_key=True
    )
    evidence_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("evidence.id", ondelete="CASCADE"), primary_key=True
    )
    relationship_type: Mapped[EvidenceRelationship] = mapped_column(
        SAEnum(EvidenceRelationship, name="evidence_relationship"), nullable=False
    )

    hypothesis: Mapped["Hypothesis"] = relationship(back_populates="evidence_links")
    evidence: Mapped["Evidence"] = relationship(back_populates="hypothesis_links")


class VerificationResult(Base):
    __tablename__ = "verification_results"

    id: Mapped[uuid.UUID] = _uuid_pk()
    hypothesis_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("hypotheses.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    outcome: Mapped[VerificationOutcome] = mapped_column(
        SAEnum(VerificationOutcome, name="verification_outcome"), nullable=False
    )
    reasoning: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    hypothesis: Mapped["Hypothesis"] = relationship(back_populates="verification_results")
    evidence_links: Mapped[list["VerificationResultEvidenceLink"]] = relationship(
        back_populates="verification_result", cascade="all, delete-orphan"
    )


class VerificationResultEvidenceLink(Base):
    __tablename__ = "verification_result_evidence_links"

    verification_result_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("verification_results.id", ondelete="CASCADE"),
        primary_key=True,
    )
    evidence_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("evidence.id", ondelete="CASCADE"), primary_key=True
    )

    verification_result: Mapped["VerificationResult"] = relationship(
        back_populates="evidence_links"
    )
    evidence: Mapped["Evidence"] = relationship(back_populates="verification_result_links")


class RecommendedAction(Base):
    __tablename__ = "recommended_actions"
    __table_args__ = (
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    incident_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    description: Mapped[str] = mapped_column(Text, nullable=False)
    risk_level: Mapped[RiskLevel] = mapped_column(
        SAEnum(RiskLevel, name="risk_level"), nullable=False
    )
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    # Added Milestone 11 (Action Planner) -- see docs/DECISIONS.md ADR-026 for why
    # this milestone's structured RecommendedAction fields genuinely needed new
    # columns rather than fitting into the existing ones.
    expected_impact: Mapped[str] = mapped_column(Text, nullable=False)
    rollback_plan: Mapped[str] = mapped_column(Text, nullable=False)
    requires_human_approval: Mapped[bool] = mapped_column(Boolean, nullable=False)
    confidence: Mapped[float] = mapped_column(Numeric(3, 2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    incident: Mapped["Incident"] = relationship(back_populates="recommended_actions")
    approvals: Mapped[list["Approval"]] = relationship(
        back_populates="action", cascade="all, delete-orphan"
    )


class Approval(Base):
    __tablename__ = "approvals"

    id: Mapped[uuid.UUID] = _uuid_pk()
    action_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("recommended_actions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    approver: Mapped[str] = mapped_column(Text, nullable=False)
    decision: Mapped[ApprovalDecision] = mapped_column(
        SAEnum(ApprovalDecision, name="approval_decision"), nullable=False
    )
    # Added Milestone 12 (Human Approval Workflow) -- see docs/DECISIONS.md
    # ADR-027. Only meaningful when decision is REJECTED; nullable because an
    # APPROVED decision has no reason to record.
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    action: Mapped["RecommendedAction"] = relationship(back_populates="approvals")


class IncidentReport(Base):
    __tablename__ = "incident_reports"

    id: Mapped[uuid.UUID] = _uuid_pk()
    incident_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    narrative: Mapped[str] = mapped_column(Text, nullable=False)
    structured_summary: Mapped[dict] = mapped_column(JSONB, nullable=False)
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    incident: Mapped["Incident"] = relationship(back_populates="report")


class RunbookChunk(Base):
    __tablename__ = "runbook_chunks"

    id: Mapped[uuid.UUID] = _uuid_pk()
    content: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(RUNBOOK_EMBEDDING_DIM), nullable=False)
    source: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
