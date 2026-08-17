"""Nodes for the incident investigation graph.

`triage` (via `make_triage_node`) is the first real, LLM-backed node
(Milestone 6) -- see app.agents.triage. Every other node below remains a
deterministic stub: no LLM calls, no database access, no
simulated-production-environment access, a pure function of
`IncidentState` that returns a predictable partial update. Real agent
reasoning (Milestone 7+) will replace these bodies one at a time without
changing the graph shape or state contract.
"""

import uuid
from collections.abc import Callable

from sqlalchemy.orm import Session

from app.agents.triage import run_triage
from app.graph.state import (
    ActionStub,
    ApprovalStatus,
    BranchName,
    BranchResult,
    BranchStatus,
    FindingStub,
    HypothesisStub,
    IncidentState,
    ReportStub,
    VerificationResultStub,
    WorkflowStatus,
)
from app.llm.base import LLMProvider
from app.repositories.agent_execution_repository import AgentExecutionRepository

# Tunable constants for the deterministic stub decisions below. Real
# thresholds (if any survive into real RCA logic) belong to Milestone 8+;
# these exist only to make the skeleton's control flow exercisable.
CONFIDENCE_THRESHOLD = 0.7
MIN_FINDINGS_FOR_AGREEMENT = 3
STUB_BRANCH_CONFIDENCE = 0.85
STUB_LOW_CONFIDENCE = 0.4

_BRANCH_ORDER: tuple[BranchName, ...] = ("logs", "metrics", "deployment")


def make_triage_node(
    llm: LLMProvider, session_factory: Callable[[], Session]
) -> Callable[[IncidentState], dict]:
    """Factory, not a plain function: the real triage node needs an
    `LLMProvider` and a DB session, and neither belongs in `IncidentState`
    (infrastructure, not workflow state) or in a LangGraph node's fixed
    `(state) -> dict` signature. `app.graph.graph.build_graph` closes over
    these at graph-construction time -- this is the one place in the
    graph package that wires infrastructure, everything else stays pure.
    """

    def triage_node(state: IncidentState) -> dict:
        with session_factory() as session:
            repo = AgentExecutionRepository(session)
            try:
                outcome = run_triage(
                    incident_id=state.incident_id,
                    raw_trigger=state.raw_trigger,
                    llm=llm,
                    agent_executions=repo,
                )
            except Exception as exc:
                # Broad on purpose: this is the documented outer safety
                # net for every triage failure mode (LLM failure,
                # malformed response, missing input, or a persistence
                # failure such as incident_id not referencing a real
                # Incident row, or the database being unreachable at all
                # -- see app.agents.triage.run_triage's docstring). The
                # workflow must not look silently successful after this.
                try:
                    # Persist whatever mark_failed already wrote, if
                    # anything did (e.g. an LLM failure after the
                    # execution row was created successfully).
                    session.commit()
                except Exception:
                    # The transaction itself is unusable (e.g. the DB was
                    # unreachable before any row could even be created) --
                    # nothing to persist, just clean up the session.
                    session.rollback()
                return {
                    "status": WorkflowStatus.INVESTIGATING,
                    "triage_error": f"triage: {exc}",
                    "investigation_plan": list(_BRANCH_ORDER),
                }
            session.commit()

        return {
            "status": WorkflowStatus.INVESTIGATING,
            "incident_context": outcome.result,
            "triage_error": None,
            "investigation_plan": list(_BRANCH_ORDER),
            "agent_execution_ids": [outcome.execution_id],
        }

    return triage_node


def _investigation_branch(branch: BranchName, state: IncidentState) -> dict:
    execution_id = uuid.uuid4()
    if branch in state.force_branch_failures:
        result = BranchResult(
            branch=branch,
            status=BranchStatus.FAILED,
            error=f"{branch} investigation tool call failed (stub-forced failure)",
        )
    else:
        result = BranchResult(
            branch=branch,
            status=BranchStatus.SUCCEEDED,
            finding=FindingStub(
                source=branch,
                confidence=STUB_BRANCH_CONFIDENCE,
                summary=f"stub {branch} finding for {state.incident_context.affected_service if state.incident_context else 'unknown-service'}",
            ),
            evidence_id=uuid.uuid4(),
        )
    return {
        f"{branch}_result": result,
        "agent_execution_ids": [execution_id],
    }


def logs_investigation_node(state: IncidentState) -> dict:
    return _investigation_branch("logs", state)


def metrics_investigation_node(state: IncidentState) -> dict:
    return _investigation_branch("metrics", state)


def deployment_investigation_node(state: IncidentState) -> dict:
    return _investigation_branch("deployment", state)


def evidence_aggregation_node(state: IncidentState) -> dict:
    findings: list[FindingStub] = []
    evidence_ids: list[uuid.UUID] = []
    errors: list[str] = []

    for result in (state.logs_result, state.metrics_result, state.deployment_result):
        if result is None:
            continue
        if result.status is BranchStatus.SUCCEEDED:
            if result.finding is not None:
                findings.append(result.finding)
            if result.evidence_id is not None:
                evidence_ids.append(result.evidence_id)
        else:
            errors.append(f"{result.branch}: {result.error}")

    status = WorkflowStatus.FAILED if not findings else WorkflowStatus.ANALYZING
    return {
        "findings": findings,
        "evidence_ids": evidence_ids,
        "errors": errors,
        "status": status,
    }


def route_after_aggregation(state: IncidentState) -> str:
    return "terminal_failure" if state.status is WorkflowStatus.FAILED else "rca"


def rca_node(state: IncidentState) -> dict:
    force_low = state.investigation_iteration < state.force_low_confidence_until_iteration
    if force_low:
        confidence = STUB_LOW_CONFIDENCE
    else:
        confidence = sum(f.confidence for f in state.findings) / len(state.findings)

    hypothesis = HypothesisStub(
        summary=f"stub hypothesis from {len(state.findings)} finding(s)", confidence=confidence
    )
    return {
        "hypotheses": [*state.hypotheses, hypothesis],
        "overall_confidence": confidence,
    }


def disagreement_gate_node(state: IncidentState) -> dict:
    sufficient_evidence = len(state.findings) >= MIN_FINDINGS_FOR_AGREEMENT
    confident_enough = (state.overall_confidence or 0.0) >= CONFIDENCE_THRESHOLD
    disagreement = not (sufficient_evidence and confident_enough)

    reason = None
    if disagreement:
        reasons = []
        if not sufficient_evidence:
            reasons.append(f"only {len(state.findings)} of {MIN_FINDINGS_FOR_AGREEMENT} expected findings")
        if not confident_enough:
            reasons.append(
                f"confidence {state.overall_confidence!r} below threshold {CONFIDENCE_THRESHOLD}"
            )
        reason = "; ".join(reasons)

    return {"disagreement": disagreement, "disagreement_reason": reason}


def route_after_disagreement_gate(state: IncidentState) -> str:
    if not state.disagreement:
        return "verification"
    if state.investigation_iteration >= state.max_investigation_iterations:
        return "verification"  # bounded: force proceed with unresolved disagreement
    return "reinvestigate"


def prepare_reinvestigation_node(state: IncidentState) -> dict:
    return {
        "status": WorkflowStatus.INVESTIGATING,
        "investigation_iteration": state.investigation_iteration + 1,
    }


def verification_node(state: IncidentState) -> dict:
    if state.disagreement:
        result = VerificationResultStub(
            confirmed=False,
            unresolved=True,
            summary=(
                f"insufficient confidence / unresolved disagreement after "
                f"{state.investigation_iteration + 1} investigation pass(es): "
                f"{state.disagreement_reason}"
            ),
        )
    else:
        leading = state.hypotheses[-1] if state.hypotheses else None
        result = VerificationResultStub(
            confirmed=True,
            summary=f"stub verification confirmed: {leading.summary if leading else 'no hypothesis'}",
        )
    return {"status": WorkflowStatus.PLANNING_ACTION, "verification_result": result}


def action_planning_node(state: IncidentState) -> dict:
    if state.verification_result and state.verification_result.unresolved:
        action = ActionStub(summary="escalate to on-call engineer for manual investigation", risk="SAFE")
    else:
        action = ActionStub(summary="stub recommended remediation action", risk="LOW")
    return {"status": WorkflowStatus.AWAITING_APPROVAL, "recommended_actions": [*state.recommended_actions, action]}


def human_approval_node(state: IncidentState) -> dict:
    # Deterministic auto-approval stub -- the real human-in-the-loop gate
    # (persisted Approval records, an actual pause for external input) is
    # Milestone 12. This milestone only proves the node exists in the
    # right place in the graph.
    return {"status": WorkflowStatus.REPORTING, "approval_status": ApprovalStatus.APPROVED}


def final_report_node(state: IncidentState) -> dict:
    if state.status is WorkflowStatus.FAILED:
        summary = (
            f"Investigation of incident {state.incident_id} could not proceed: "
            f"all investigation branches failed ({'; '.join(state.errors)})."
        )
        return {"final_report": ReportStub(summary=summary)}

    summary = (
        f"Incident {state.incident_id}: "
        f"{state.verification_result.summary if state.verification_result else 'no verification result'}. "
        f"{len(state.recommended_actions)} action(s) recommended, approval={state.approval_status}."
    )
    return {"status": WorkflowStatus.COMPLETE, "final_report": ReportStub(summary=summary)}
