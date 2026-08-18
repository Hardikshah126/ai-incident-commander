"""LangGraph state schema for the incident investigation workflow.

This is workflow-execution state, not a copy of the persistence schema
(backend/app/db/models.py). `incident_context` (Milestone 6, `TriageResult`),
`findings`/`*_result.finding` (Milestone 7, `Finding`), `hypotheses`
(Milestone 8, `RCAHypothesis`), `verification_result` (Milestone 10,
`VerificationResult`), and `recommended_actions` (Milestone 11,
`RecommendedActionResult`) now hold real agent output, each backed by real
persisted rows (`AgentExecution`, `ToolCall`, `Evidence`, `Finding`,
`Hypothesis`, `HypothesisEvidenceLink`, `VerificationResult`,
`VerificationResultEvidenceLink`, `RecommendedAction`, `Approval` --
backend/app/db/models.py) referenced by id (`agent_execution_ids`,
`BranchResult.finding_id`, `BranchResult.evidence_ids`,
`RCAHypothesis.hypothesis_id`,
`RCAHypothesis.supporting_evidence_ids`/`contradicting_evidence_ids`,
`VerificationResult.hypothesis_id`,
`VerificationResult.supporting_evidence_ids`/`contradicting_evidence_ids`/
`observation_ids`, `RecommendedActionResult.action_id`, `approval_id`).
`approval_status`/`approval_id`/`approval_timestamp`/`rejection_reason`
(Milestone 12, `app.services.approval_service`) now hold a real, persisted
human decision -- see that module's docstring for why it is a deterministic
*service*, not an agent. `final_report` (Milestone 13, `IncidentReportResult`,
`app.agents.report`) now holds a real, persisted `IncidentReport` row,
completing every stage of the graph -- see that module's docstring for why
its narrative can never corrupt the audited record even though it is
LLM-generated.
"""

import enum
import operator
import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agents.action_planner import RecommendedActionResult
from app.agents.finding import Finding
from app.agents.rca import RCAHypothesis
from app.agents.report import IncidentReportResult
from app.agents.triage import TriageResult
from app.agents.verification import VerificationResult
from app.services.approval_service import ApprovalDecisionRequest


class WorkflowStatus(str, enum.Enum):
    TRIAGE = "TRIAGE"
    INVESTIGATING = "INVESTIGATING"
    ANALYZING = "ANALYZING"
    VERIFYING = "VERIFYING"
    PLANNING_ACTION = "PLANNING_ACTION"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    REPORTING = "REPORTING"
    COMPLETE = "COMPLETE"
    FAILED = "FAILED"


class BranchStatus(str, enum.Enum):
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


class ApprovalStatus(str, enum.Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


BranchName = Literal["logs", "metrics", "deployment"]


class BranchResult(BaseModel):
    branch: BranchName
    status: BranchStatus
    finding: Finding | None = None
    finding_id: uuid.UUID | None = None
    evidence_ids: list[uuid.UUID] = Field(default_factory=list)
    error: str | None = None


class IncidentState(BaseModel):
    """The full state threaded through the graph. Every node receives this
    and returns a partial-update dict of only the fields it changes."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    # --- incident identifier/context ---
    incident_id: uuid.UUID
    raw_trigger: dict = Field(default_factory=dict)
    # Real Triage Agent output (Milestone 6) -- classification and
    # investigation planning, never a root cause (see app.agents.triage).
    incident_context: TriageResult | None = None
    # Set when triage itself failed (LLM/persistence/missing-input) so the
    # workflow can complete without silently looking like triage
    # succeeded. Distinct from `errors` (owned entirely by
    # evidence_aggregation_node, overwritten each pass) so a triage
    # failure is never clobbered by a later aggregation update.
    triage_error: str | None = None
    # Set when the RCA Agent itself failed (LLM/persistence failure) so
    # the workflow can complete without silently looking like RCA
    # succeeded -- same reasoning and pattern as `triage_error`. Distinct
    # from `errors` (owned entirely by evidence_aggregation_node) for the
    # same reason: an RCA failure must never be clobbered by a later
    # aggregation pass in the reinvestigation loop.
    rca_error: str | None = None
    # Set when the Verification Agent itself failed (tool/LLM/persistence
    # failure) -- same reasoning and pattern as `triage_error`/`rca_error`.
    # Never set for the "disagreement bound forced proceed, no real
    # verification attempted" case (see verification_node) -- that is an
    # orchestration decision, not a verification failure.
    verification_error: str | None = None
    # Set when the Action Planner itself failed (LLM/persistence failure)
    # -- same reasoning and pattern as `triage_error`/`rca_error`/
    # `verification_error`. Never set for the "verification did not
    # confirm, escalate deterministically" case (see
    # make_action_planning_node) -- that is a real, successful escalation
    # decision, not a failure.
    action_planning_error: str | None = None
    # Set whenever no decision could be recorded -- either the service
    # determined the action is not eligible for approval yet (missing
    # action, action from another incident, verification did not confirm a
    # hypothesis) or the service itself failed (repository/persistence
    # failure; see app.services.approval_service.submit_approval_decision's
    # docstring). Never set merely because no decision has been *submitted*
    # yet -- that is the ordinary `approval_status == PENDING` case, not an
    # error. Same reasoning and pattern as
    # `triage_error`/`rca_error`/`verification_error`/`action_planning_error`.
    approval_error: str | None = None
    # Set when the Final Report agent's own LLM call failed (after
    # everything upstream already succeeded) -- same reasoning and pattern
    # as every other `<stage>_error` field. Never set on the terminal-
    # investigation-failure path (see app.agents.report -- that path
    # deterministically persists a real report explaining the failure, no
    # LLM call is even attempted, so there is nothing to fail).
    final_report_error: str | None = None

    # --- workflow status ---
    status: WorkflowStatus = WorkflowStatus.TRIAGE

    # --- investigation plan & agent execution references ---
    investigation_plan: list[BranchName] = Field(default_factory=list)
    # Annotated with a reducer: triage and all 3 parallel investigation
    # branches each append their own execution id to this same field in
    # the same superstep, which needs a merge strategy (not "last write
    # wins") -- every other list field below is written by exactly one
    # node, so none of them need one.
    agent_execution_ids: Annotated[list[uuid.UUID], operator.add] = Field(default_factory=list)

    # --- per-branch results (each branch owns its own field -- no
    # concurrent-write conflicts during the parallel fan-out, no reducers
    # needed) ---
    logs_result: BranchResult | None = None
    metrics_result: BranchResult | None = None
    deployment_result: BranchResult | None = None

    # --- aggregated evidence (written only by evidence_aggregation_node) ---
    findings: list[Finding] = Field(default_factory=list)
    evidence_ids: list[uuid.UUID] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)

    # --- hypotheses / confidence / disagreement ---
    hypotheses: list[RCAHypothesis] = Field(default_factory=list)
    overall_confidence: float | None = None
    disagreement: bool = False
    disagreement_reason: str | None = None

    # --- bounded disagreement loop ---
    investigation_iteration: int = 0
    max_investigation_iterations: int = 2

    # --- verification / action / approval / report ---
    verification_result: VerificationResult | None = None
    recommended_actions: list[RecommendedActionResult] = Field(default_factory=list)
    # The human's decision, if any has been supplied -- set explicitly
    # before/at graph invocation (there is no UI/API yet to set it
    # mid-run). None is "no decision yet", never an implicit approval --
    # see app.services.approval_service.ApprovalDecisionRequest.
    approval_decision_request: ApprovalDecisionRequest | None = None
    # Real, persisted-decision-backed fields (Milestone 12) -- previously
    # always auto-set to APPROVED by the human_approval stub; now driven by
    # app.services.approval_service.submit_approval_decision's real result.
    approval_status: ApprovalStatus = ApprovalStatus.PENDING
    approval_id: uuid.UUID | None = None
    approval_timestamp: datetime | None = None
    rejection_reason: str | None = None
    final_report: IncidentReportResult | None = None

    # --- test-only deterministic controls ---
    # Real branch failure/confidence conditions don't exist yet (no real
    # agents until Milestone 6+); these let tests exercise every routing
    # path deterministically without inventing fake "intelligence."
    force_branch_failures: list[BranchName] = Field(default_factory=list)
    force_low_confidence_until_iteration: int = 0
