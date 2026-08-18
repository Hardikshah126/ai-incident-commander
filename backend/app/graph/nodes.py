"""Nodes for the incident investigation graph.

`triage` (Milestone 6), the three investigation branches -- `logs`,
`metrics`, `deployment` (Milestone 7) -- `rca` (Milestone 8),
`verification` (Milestone 10), `action_planning` (Milestone 11), and
`final_report` (Milestone 13) are real, LLM-backed nodes; see
app.agents.triage / app.agents.logs_investigation /
app.agents.metrics_investigation / app.agents.deployment_investigation /
app.agents.rca / app.agents.verification / app.agents.action_planner /
app.agents.report. `human_approval` (Milestone 12) is also real, but
deliberately makes no LLM call at all -- see
app.services.approval_service's module docstring for why it's a
deterministic service rather than an agent. Every node is now real.
`disagreement_gate`/`route_after_disagreement_gate` are deterministic
stubs, but permanently so -- they are the bounded proceed-vs-loop-back
gate itself (docs/DECISIONS.md ADR-020), not a stand-in for a future real
agent (see docs/ROADMAP.md Milestone 9's verification note).
"""

import uuid
from collections.abc import Callable

from sqlalchemy.orm import Session

from app.agents.action_planner import RecommendedActionResult, run_action_planning
from app.agents.deployment_investigation import run_deployment_investigation
from app.agents.finding import Finding, InvestigationOutcome
from app.agents.logs_investigation import run_logs_investigation
from app.agents.metrics_investigation import run_metrics_investigation
from app.agents.rca import InvestigationBranchOutcome, run_rca_analysis
from app.agents.report import IncidentReportResult, run_report_generation
from app.agents.triage import run_triage
from app.agents.verification import VerificationResult, VerificationStatus, run_verification
from app.db.models import ApprovalDecision
from app.graph.state import (
    ApprovalStatus,
    BranchName,
    BranchResult,
    BranchStatus,
    IncidentState,
    WorkflowStatus,
)
from app.llm.base import LLMProvider
from app.repositories.action_repository import ActionRepository
from app.repositories.agent_execution_repository import AgentExecutionRepository
from app.repositories.evidence_repository import EvidenceRepository
from app.repositories.finding_repository import FindingRepository
from app.repositories.hypothesis_repository import HypothesisRepository
from app.repositories.report_repository import ReportRepository
from app.services.approval_service import submit_approval_decision
from app.spe.base import ScenarioEnvironment

# Tunable constants for the deterministic stub decisions below. Real
# thresholds (if any survive into later real agent logic) belong to
# Milestone 11+; these exist only to make the skeleton's control flow
# exercisable.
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


def _to_branch_outcome(result: BranchResult | None, branch: BranchName) -> InvestigationBranchOutcome:
    if result is None:
        return InvestigationBranchOutcome(branch=branch, succeeded=False, finding_id=None, error="branch did not run")
    return InvestigationBranchOutcome(
        branch=branch,
        succeeded=result.status is BranchStatus.SUCCEEDED,
        finding_id=result.finding_id,
        error=result.error,
    )


def make_rca_node(llm: LLMProvider, session_factory: Callable[[], Session]) -> Callable[[IncidentState], dict]:
    """Factory, not a plain function -- same reasoning as `make_triage_node`
    / `make_investigation_node`: the real RCA node needs an `LLMProvider`
    and a DB session, neither of which belongs in `IncidentState` or a
    LangGraph node's fixed `(state) -> dict` signature.

    `force_low_confidence_until_iteration` (IncidentState, test-only
    control, ADR-020) is still honored here -- but unlike
    `force_branch_failures` (which skips the real investigation call
    entirely), RCA always actually runs for real; the override only
    replaces the *routing* confidence afterward, so tests can still
    deterministically drive the disagreement gate without the real
    hypotheses/evidence-linking behavior going untested on every run.
    """

    def rca_node(state: IncidentState) -> dict:
        branch_outcomes = [
            _to_branch_outcome(state.logs_result, "logs"),
            _to_branch_outcome(state.metrics_result, "metrics"),
            _to_branch_outcome(state.deployment_result, "deployment"),
        ]

        with session_factory() as session:
            agent_executions = AgentExecutionRepository(session)
            findings_repo = FindingRepository(session)
            evidence_repo = EvidenceRepository(session)
            hypotheses_repo = HypothesisRepository(session)
            try:
                outcome = run_rca_analysis(
                    incident_id=state.incident_id,
                    triage_result=state.incident_context,
                    branch_outcomes=branch_outcomes,
                    llm=llm,
                    agent_executions=agent_executions,
                    findings=findings_repo,
                    evidence=evidence_repo,
                    hypotheses=hypotheses_repo,
                )
            except Exception as exc:
                # Broad on purpose -- same documented outer safety net as
                # make_triage_node / make_investigation_node: an RCA
                # failure (LLM, malformed response, or persistence) must
                # not crash the graph. A low, explicit confidence (rather
                # than leaving the prior pass's stale value in place)
                # keeps the disagreement gate's behavior predictable: a
                # failed RCA pass never looks more confident than it is.
                try:
                    session.commit()
                except Exception:
                    session.rollback()
                return {"rca_error": f"rca: {exc}", "overall_confidence": 0.0}
            session.commit()

        force_low = state.investigation_iteration < state.force_low_confidence_until_iteration
        confidence = STUB_LOW_CONFIDENCE if force_low else outcome.overall_confidence

        return {
            "hypotheses": [*state.hypotheses, *outcome.hypotheses],
            "overall_confidence": confidence,
            "rca_error": None,
            "agent_execution_ids": [outcome.execution_id],
        }

    return rca_node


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


def make_verification_node(
    llm: LLMProvider, scenario: ScenarioEnvironment, session_factory: Callable[[], Session]
) -> Callable[[IncidentState], dict]:
    """Factory, not a plain function -- same reasoning as
    `make_triage_node`/`make_investigation_node`/`make_rca_node`: the real
    verification node needs an `LLMProvider`, a `ScenarioEnvironment` (it
    re-queries the SPE directly for a targeted verification check -- unlike
    RCA, which only reads already-persisted findings/evidence), and a DB
    session.

    The `state.disagreement` short-circuit below is unchanged from the
    Milestone 5 stub and is the literal mechanism behind "verification
    should only execute once the gate routes forward" (this milestone's
    own instruction): `disagreement_gate`/`route_after_disagreement_gate`
    (untouched by this milestone) route to `verification` in two cases --
    disagreement resolved, or the bound was reached with disagreement
    still unresolved. Only the first case runs the real agent; the second
    produces the same explicit unresolved result the stub always did,
    without ever calling the LLM or the SPE for a hypothesis the gate
    itself has already said isn't confidently established.
    """

    def verification_node(state: IncidentState) -> dict:
        if state.disagreement:
            result = VerificationResult(
                hypothesis_id=None,
                status=VerificationStatus.INCONCLUSIVE,
                confirmed=False,
                unresolved=True,
                confidence=0.0,
                reasoning_summary=(
                    f"insufficient confidence / unresolved disagreement after "
                    f"{state.investigation_iteration + 1} investigation pass(es): "
                    f"{state.disagreement_reason}"
                ),
                unresolved_questions=[state.disagreement_reason] if state.disagreement_reason else [],
                summary=(
                    f"insufficient confidence / unresolved disagreement after "
                    f"{state.investigation_iteration + 1} investigation pass(es): "
                    f"{state.disagreement_reason}"
                ),
            )
            return {"status": WorkflowStatus.PLANNING_ACTION, "verification_result": result, "verification_error": None}

        with session_factory() as session:
            agent_executions = AgentExecutionRepository(session)
            evidence_repo = EvidenceRepository(session)
            hypotheses_repo = HypothesisRepository(session)
            try:
                outcome = run_verification(
                    incident_id=state.incident_id,
                    triage_result=state.incident_context,
                    hypotheses=state.hypotheses,
                    scenario=scenario,
                    llm=llm,
                    agent_executions=agent_executions,
                    evidence=evidence_repo,
                    hypotheses_repo=hypotheses_repo,
                )
            except Exception as exc:
                # Broad on purpose -- same documented outer safety net as
                # make_triage_node / make_investigation_node / make_rca_node:
                # a verification failure (tool, LLM, malformed response, or
                # persistence) must not crash the graph, and must never be
                # allowed to look like a successful verification.
                try:
                    session.commit()
                except Exception:
                    session.rollback()
                fallback = VerificationResult(
                    hypothesis_id=None,
                    status=VerificationStatus.INCONCLUSIVE,
                    confirmed=False,
                    unresolved=True,
                    confidence=0.0,
                    reasoning_summary=f"verification failed: {exc}",
                    summary=f"verification failed: {exc}",
                )
                return {
                    "status": WorkflowStatus.PLANNING_ACTION,
                    "verification_result": fallback,
                    "verification_error": f"verification: {exc}",
                }
            session.commit()

        return {
            "status": WorkflowStatus.PLANNING_ACTION,
            "verification_result": outcome.result,
            "verification_error": None,
            "agent_execution_ids": [outcome.execution_id],
        }

    return verification_node


def make_action_planning_node(
    llm: LLMProvider, session_factory: Callable[[], Session]
) -> Callable[[IncidentState], dict]:
    """Factory, not a plain function -- same reasoning as every other real
    node: the real Action Planner needs an `LLMProvider` and a DB session.

    Unlike RCA/verification, this node needs no `ScenarioEnvironment` --
    the planner reasons only over the already-produced hypothesis and
    verification result (see app.agents.action_planner's module
    docstring), never the SPE.
    """

    def action_planning_node(state: IncidentState) -> dict:
        verification_result = state.verification_result
        if verification_result is None:
            # Defensive only -- the graph topology guarantees verification
            # always runs before action_planning, so this should be
            # unreachable in practice. Treat identically to a non-CONFIRMED
            # verification rather than crashing or inventing a result.
            verification_result = VerificationResult(
                hypothesis_id=None,
                status=VerificationStatus.INCONCLUSIVE,
                confirmed=False,
                unresolved=True,
                confidence=0.0,
                reasoning_summary="no verification result was available",
                summary="no verification result was available",
            )
        hypothesis = next(
            (h for h in state.hypotheses if h.hypothesis_id == verification_result.hypothesis_id), None
        )

        with session_factory() as session:
            agent_executions = AgentExecutionRepository(session)
            actions_repo = ActionRepository(session)
            try:
                outcome = run_action_planning(
                    incident_id=state.incident_id,
                    hypothesis=hypothesis,
                    verification_result=verification_result,
                    llm=llm,
                    agent_executions=agent_executions,
                    actions=actions_repo,
                )
            except Exception as exc:
                # Broad on purpose -- same documented outer safety net as
                # every other real node: an action-planning failure (LLM,
                # malformed response, or persistence) must not crash the
                # graph, and must never leave a recommended action looking
                # successfully planned when it wasn't.
                try:
                    session.commit()
                except Exception:
                    session.rollback()
                return {
                    "status": WorkflowStatus.AWAITING_APPROVAL,
                    "action_planning_error": f"action_planning: {exc}",
                }
            session.commit()

        return {
            "status": WorkflowStatus.AWAITING_APPROVAL,
            "recommended_actions": [*state.recommended_actions, outcome.result],
            "action_planning_error": None,
            "agent_execution_ids": [outcome.execution_id],
        }

    return action_planning_node


def make_human_approval_node(session_factory: Callable[[], Session]) -> Callable[[IncidentState], dict]:
    """Factory, not a plain function -- same reasoning as every other real
    node: the real Human Approval service needs a DB session. No
    `LLMProvider` at all -- see app.services.approval_service's module
    docstring for why this is a deterministic service, not an agent.

    `state.recommended_actions[-1]` is "the action currently awaiting a
    decision" -- the topology never loops back through `action_planning`
    after it runs once, so there is always exactly zero or one entries by
    the time this node runs. `state.approval_decision_request` is the only
    way a real decision reaches this node (there is no UI/API yet) --
    `None` always means "no decision yet", never an implicit approval.
    """

    def human_approval_node(state: IncidentState) -> dict:
        recommended_action_id = (
            state.recommended_actions[-1].action_id if state.recommended_actions else None
        )

        with session_factory() as session:
            actions_repo = ActionRepository(session)
            try:
                outcome = submit_approval_decision(
                    incident_id=state.incident_id,
                    recommended_action_id=recommended_action_id,
                    verification_result=state.verification_result,
                    decision_request=state.approval_decision_request,
                    actions=actions_repo,
                )
            except Exception as exc:
                # Broad on purpose -- same documented outer safety net as
                # every other real node: a persistence failure while
                # recording a decision must never be mistaken for a
                # successful approval (see submit_approval_decision's
                # docstring).
                try:
                    session.commit()
                except Exception:
                    session.rollback()
                return {
                    "status": WorkflowStatus.REPORTING,
                    "approval_status": ApprovalStatus.PENDING,
                    "approval_error": f"human_approval: {exc}",
                }
            session.commit()

        if outcome.error is not None:
            return {
                "status": WorkflowStatus.REPORTING,
                "approval_status": ApprovalStatus.PENDING,
                "approval_error": outcome.error,
            }
        if outcome.pending:
            return {
                "status": WorkflowStatus.REPORTING,
                "approval_status": ApprovalStatus.PENDING,
                "approval_error": None,
            }

        return {
            "status": WorkflowStatus.REPORTING,
            "approval_status": ApprovalStatus(outcome.decision.value),
            "approval_id": outcome.approval_id,
            "approval_timestamp": outcome.decided_at,
            "rejection_reason": outcome.rejection_reason,
            "approval_error": None,
        }

    return human_approval_node


def make_final_report_node(
    llm: LLMProvider, session_factory: Callable[[], Session]
) -> Callable[[IncidentState], dict]:
    """Factory, not a plain function -- same reasoning as every other real
    node: the real Final Report agent needs an `LLMProvider` and a DB
    session. See app.agents.report's module docstring for why its
    LLM-generated narrative can never corrupt the audited
    `structured_summary`, which is built entirely by application code.

    Reachable from two edges (see app.graph.graph.build_graph): the normal
    `human_approval -> final_report` edge (everything upstream ran), and
    `evidence_aggregation`'s `terminal_failure` edge directly (all
    investigation branches failed, nothing downstream of them ever ran) --
    `run_report_generation`'s own `investigation_failed` flag is what
    distinguishes the two without duplicating that branching here.
    """

    def final_report_node(state: IncidentState) -> dict:
        recommended_action = state.recommended_actions[-1] if state.recommended_actions else None
        approval_decision = (
            ApprovalDecision(state.approval_status.value)
            if state.approval_status is not ApprovalStatus.PENDING
            else None
        )

        with session_factory() as session:
            agent_executions = AgentExecutionRepository(session)
            reports_repo = ReportRepository(session)
            try:
                outcome = run_report_generation(
                    incident_id=state.incident_id,
                    raw_trigger=state.raw_trigger,
                    investigation_failed=state.status is WorkflowStatus.FAILED,
                    errors=state.errors,
                    triage_result=state.incident_context,
                    findings=state.findings,
                    hypotheses=state.hypotheses,
                    overall_confidence=state.overall_confidence,
                    disagreement=state.disagreement,
                    disagreement_reason=state.disagreement_reason,
                    verification_result=state.verification_result,
                    recommended_action=recommended_action,
                    approval_decision=approval_decision,
                    approval_id=state.approval_id,
                    approval_decided_at=state.approval_timestamp,
                    rejection_reason=state.rejection_reason,
                    evidence_ids=state.evidence_ids,
                    agent_execution_ids=state.agent_execution_ids,
                    llm=llm,
                    agent_executions=agent_executions,
                    reports=reports_repo,
                )
            except Exception as exc:
                # Broad on purpose -- same documented outer safety net as
                # every other real node: a report-generation failure (LLM,
                # malformed response, or persistence) must not crash the
                # graph, and must never leave the workflow looking
                # incomplete. The fallback narrative is in-memory only
                # (report_id=None) -- never a fabricated persisted row.
                try:
                    session.commit()
                except Exception:
                    session.rollback()
                fallback = IncidentReportResult(
                    report_id=None,
                    incident_id=state.incident_id,
                    narrative=f"Report generation failed: {exc}",
                    structured_summary={},
                    generated_at=None,
                )
                return {
                    "status": WorkflowStatus.FAILED if state.status is WorkflowStatus.FAILED else WorkflowStatus.COMPLETE,
                    "final_report": fallback,
                    "final_report_error": f"final_report: {exc}",
                }
            session.commit()

        return {
            "status": WorkflowStatus.FAILED if state.status is WorkflowStatus.FAILED else WorkflowStatus.COMPLETE,
            "final_report": outcome.result,
            "final_report_error": None,
            "agent_execution_ids": [outcome.execution_id],
        }

    return final_report_node
