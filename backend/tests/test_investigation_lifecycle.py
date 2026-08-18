"""Round-trip tests across the full investigation lifecycle:

Incident -> Agent Runs -> Findings -> Evidence
Incident -> Hypotheses -> Verification Results
Incident -> Actions -> Approvals

Each test creates real rows via the repository layer against the real
Postgres container and reads them back through ORM relationships to prove
the schema wiring (FKs, join tables) is correct end to end.
"""

from sqlalchemy.orm import Session

from app.db.models import (
    AgentName,
    ApprovalDecision,
    EvidenceRelationship,
    ExecutionStatus,
    RiskLevel,
    VerificationOutcome,
)
from app.repositories.action_repository import ActionRepository
from app.repositories.agent_execution_repository import AgentExecutionRepository
from app.repositories.evidence_repository import EvidenceRepository
from app.repositories.finding_repository import FindingRepository
from app.repositories.hypothesis_repository import HypothesisRepository
from app.repositories.incident_repository import IncidentRepository
from app.repositories.report_repository import ReportRepository


def test_incident_agent_run_finding_evidence_chain(db_session: Session) -> None:
    incidents = IncidentRepository(db_session)
    executions = AgentExecutionRepository(db_session)
    evidence_repo = EvidenceRepository(db_session)
    findings = FindingRepository(db_session)

    incident = incidents.create(title="N+1 query incident", raw_trigger={"scenario": "n_plus_1"})

    execution = executions.create_execution(
        incident_id=incident.id, agent_name=AgentName.LOGS_INVESTIGATION
    )
    tool_call = executions.add_tool_call(
        agent_execution_id=execution.id,
        tool_name="query_logs",
        input={"service": "checkout-service", "window_minutes": 15},
        output={"matched_lines": 42},
        duration_ms=120,
    )
    evidence = evidence_repo.create(
        tool_call_id=tool_call.id,
        source="logs",
        raw_payload={"line": "42 duplicate SELECT queries in one request"},
    )
    finding = findings.create(
        agent_execution_id=execution.id,
        finding_text="Checkout endpoint issues 42 duplicate queries per request",
        evidence_source="logs",
        confidence=0.85,
        reasoning_summary="Repeated identical SELECT statements within one request span",
        evidence_ids=[evidence.id],
    )
    executions.mark_succeeded(execution.id)

    # Traverse: incident -> agent_executions -> findings, and finding -> evidence
    reloaded_incident = incidents.get_with_relations(incident.id)
    assert reloaded_incident is not None
    assert len(reloaded_incident.agent_executions) == 1
    reloaded_execution = reloaded_incident.agent_executions[0]
    assert reloaded_execution.id == execution.id
    assert reloaded_execution.status == ExecutionStatus.SUCCEEDED
    assert reloaded_execution.tool_calls[0].id == tool_call.id
    assert reloaded_execution.tool_calls[0].evidence[0].id == evidence.id

    reloaded_finding = findings.get(finding.id)
    assert reloaded_finding is not None
    assert len(reloaded_finding.evidence_links) == 1
    assert reloaded_finding.evidence_links[0].evidence_id == evidence.id


def test_incident_hypothesis_verification_chain(db_session: Session) -> None:
    incidents = IncidentRepository(db_session)
    executions = AgentExecutionRepository(db_session)
    evidence_repo = EvidenceRepository(db_session)
    hypotheses = HypothesisRepository(db_session)

    incident = incidents.create(title="Memory leak incident", raw_trigger={"scenario": "memory_leak"})
    execution = executions.create_execution(
        incident_id=incident.id, agent_name=AgentName.METRICS_INVESTIGATION
    )
    tool_call = executions.add_tool_call(
        agent_execution_id=execution.id, tool_name="query_metrics", input={"metric": "heap_used"}
    )
    supporting = evidence_repo.create(
        tool_call_id=tool_call.id, source="metrics", raw_payload={"trend": "monotonic_increase"}
    )
    contradicting = evidence_repo.create(
        tool_call_id=tool_call.id, source="metrics", raw_payload={"gc_runs": "normal_frequency"}
    )

    hypothesis = hypotheses.create(
        incident_id=incident.id, description="Unbounded cache growth causes OOM", confidence=0.7
    )
    hypotheses.link_evidence(hypothesis.id, supporting.id, EvidenceRelationship.SUPPORTING)
    hypotheses.link_evidence(hypothesis.id, contradicting.id, EvidenceRelationship.CONTRADICTING)

    verification = hypotheses.add_verification_result(
        hypothesis_id=hypothesis.id,
        outcome=VerificationOutcome.CONFIRMED,
        reasoning="Heap growth correlates with cache size with no matching GC pressure",
        evidence_ids=[supporting.id],
    )

    reloaded_incident = incidents.get_with_relations(incident.id)
    assert reloaded_incident is not None
    assert len(reloaded_incident.hypotheses) == 1
    reloaded_hypothesis = reloaded_incident.hypotheses[0]
    assert {link.evidence_id for link in reloaded_hypothesis.evidence_links} == {
        supporting.id,
        contradicting.id,
    }
    supporting_link = next(
        link for link in reloaded_hypothesis.evidence_links if link.evidence_id == supporting.id
    )
    assert supporting_link.relationship_type == EvidenceRelationship.SUPPORTING

    reloaded_verification = hypotheses.get_verification_result(verification.id)
    assert reloaded_verification is not None
    assert reloaded_verification.outcome == VerificationOutcome.CONFIRMED
    assert reloaded_verification.hypothesis_id == hypothesis.id


def test_incident_action_approval_and_report_chain(db_session: Session) -> None:
    incidents = IncidentRepository(db_session)
    actions = ActionRepository(db_session)
    reports = ReportRepository(db_session)

    incident = incidents.create(title="Bad config incident", raw_trigger={"scenario": "bad_config"})

    action = actions.create_action(
        incident_id=incident.id,
        description="Roll back config change to previous known-good version",
        risk_level=RiskLevel.MEDIUM,
        rationale="Config diff directly precedes error spike onset",
        expected_impact="Error rate returns to baseline within one deploy cycle",
        rollback_plan="Redeploy the previous known-good config version",
        requires_human_approval=True,
        confidence=0.7,
    )
    approval = actions.add_approval(
        action_id=action.id, approver="oncall-engineer", decision=ApprovalDecision.APPROVED
    )

    reloaded_incident = incidents.get_with_relations(incident.id)
    assert reloaded_incident is not None
    assert len(reloaded_incident.recommended_actions) == 1
    reloaded_action = reloaded_incident.recommended_actions[0]
    assert reloaded_action.risk_level == RiskLevel.MEDIUM
    assert reloaded_action.approvals[0].id == approval.id
    assert reloaded_action.approvals[0].decision == ApprovalDecision.APPROVED

    report = reports.create(
        incident_id=incident.id,
        narrative="Checkout latency spike traced to a config rollout; rolled back and approved.",
        structured_summary={"root_cause": "bad_config", "confidence": 0.9},
    )

    reloaded_incident = incidents.get_with_relations(incident.id)
    assert reloaded_incident.report is not None
    assert reloaded_incident.report.id == report.id
