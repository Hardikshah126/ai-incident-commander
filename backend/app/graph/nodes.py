"""Nodes for the incident investigation graph.

`triage` (Milestone 6) and the three investigation branches -- `logs`,
`metrics`, `deployment` (Milestone 7) -- are real, LLM-backed nodes; see
app.agents.triage / app.agents.logs_investigation /
app.agents.metrics_investigation / app.agents.deployment_investigation.
Every node from `evidence_aggregation` onward remains a deterministic
stub: no LLM calls, no database access, a pure function of
`IncidentState` that returns a predictable partial update. Real agent
reasoning (Milestone 8+) will replace these bodies one at a time without
changing the graph shape or state contract.
"""

import uuid
from collections.abc import Callable

from sqlalchemy.orm import Session

from app.agents.deployment_investigation import run_deployment_investigation
from app.agents.finding import Finding, InvestigationOutcome
from app.agents.logs_investigation import run_logs_investigation
from app.agents.metrics_investigation import run_metrics_investigation
from app.agents.triage import run_triage
from app.graph.state import (
    ActionStub,
    ApprovalStatus,
    BranchName,
    BranchResult,
    BranchStatus,
    HypothesisStub,
    IncidentState,
    ReportStub,
    VerificationResultStub,
    WorkflowStatus,
)
from app.llm.base import LLMProvider
from app.repositories.agent_execution_repository import AgentExecutionRepository
from app.repositories.evidence_repository import EvidenceRepository
from app.repositories.finding_repository import FindingRepository
from app.spe.base import ScenarioEnvironment

# Tunable constants for the deterministic stub decisions below. Real
# thresholds (if any survive into real RCA logic) belong to Milestone 8+;
# these exist only to make the skeleton's control flow exercisable.
CONFIDENCE_THRESHOLD = 0.7
MIN_FINDINGS_FOR_AGREEMENT = 3
STUB_LOW_CONFIDENCE = 0.4

_BRANCH_ORDER: tuple[BranchName, ...] = ("logs", "metrics", "deployment")

_INVESTIGATION_RUN_FUNCTIONS: dict[BranchName, Callable[..., InvestigationOutcome]] = {
    "logs": run_logs_investigation,
    "metrics": run_metrics_investigation,
    "deployment": run_deployment_investigation,
}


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


def make_investigation_node(
    branch: BranchName,
    *,
    llm: LLMProvider,
    scenario: ScenarioEnvironment,
    session_factory: Callable[[], Session],
) -> Callable[[IncidentState], dict]:
    """Factory, not a plain function -- same reasoning as `make_triage_node`:
    the real investigation nodes need an `LLMProvider`, a `ScenarioEnvironment`,
    and a DB session, none of which belong in `IncidentState` or a LangGraph
    node's fixed `(state) -> dict` signature. Shared across all three
    branches (only `run_fn` differs) since the wiring -- persist the
    execution, catch the branch's own failure, build a `BranchResult`,
    never corrupt the other branches -- is identical; each agent's actual
    reasoning (which tool to call, what prompt to build) lives entirely in
    its own module in app/agents/.
    """
    run_fn = _INVESTIGATION_RUN_FUNCTIONS[branch]

    def node(state: IncidentState) -> dict:
        if branch in state.force_branch_failures:
            # Test-only control (IncidentState.force_branch_failures,
            # ADR-020) -- deliberately checked here, in the graph/node
            # layer, and never read by app.agents code, so a real agent
            # implementation never has to know this exists.
            result = BranchResult(
                branch=branch,
                status=BranchStatus.FAILED,
                error=f"{branch} investigation forced failure for testing",
            )
            return {f"{branch}_result": result, "agent_execution_ids": []}

        with session_factory() as session:
            agent_executions = AgentExecutionRepository(session)
            evidence_repo = EvidenceRepository(session)
            findings_repo = FindingRepository(session)
            try:
                outcome = run_fn(
                    incident_id=state.incident_id,
                    triage_result=state.incident_context,
                    scenario=scenario,
                    llm=llm,
                    agent_executions=agent_executions,
                    evidence=evidence_repo,
                    findings=findings_repo,
                )
            except Exception as exc:
                # Broad on purpose -- same documented outer safety net as
                # make_triage_node: this branch's own failure (LLM,
                # malformed response, or persistence) must not corrupt the
                # other two branches or crash the graph.
                try:
                    session.commit()
                except Exception:
                    session.rollback()
                result = BranchResult(branch=branch, status=BranchStatus.FAILED, error=f"{branch}: {exc}")
                return {f"{branch}_result": result, "agent_execution_ids": []}
            session.commit()

        result = BranchResult(
            branch=branch,
            status=BranchStatus.SUCCEEDED,
            finding=outcome.finding,
            finding_id=outcome.finding_id,
            evidence_ids=outcome.evidence_ids,
        )
        return {f"{branch}_result": result, "agent_execution_ids": [outcome.execution_id]}

    return node


def evidence_aggregation_node(state: IncidentState) -> dict:
    findings: list[Finding] = []
    evidence_ids: list[uuid.UUID] = []
    errors: list[str] = []

    for result in (state.logs_result, state.metrics_result, state.deployment_result):
        if result is None:
            continue
        if result.status is BranchStatus.SUCCEEDED:
            if result.finding is not None:
                findings.append(result.finding)
            evidence_ids.extend(result.evidence_ids)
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
