"""Human Approval -- Milestone 12.

Not an LLM agent, and not part of CLAUDE.md §4's fixed agent roster (Action
Planner is the roster's one documented "deterministic service" exception;
Human Approval is not even that -- it never reasons about anything). This
module makes ZERO LLM calls and lives in `app/services/`, not
`app/agents/`, specifically to keep that distinction visible in the
codebase layout, not just in prose.

`submit_approval_decision` only ever records a human's decision about an
already-persisted `RecommendedAction` -- it never executes it. No
execution tool exists anywhere in this codebase (CLAUDE.md §5,
human-in-the-loop safety); there is no path from this module to one.

Boundaries (same layering as every agent -- see app.agents.triage's module
docstring): only imports repositories from `app.repositories`, never opens
a SQLAlchemy `Session` itself. No `app.graph` import -- the adapter
between this service and the graph is
`app.graph.nodes.make_human_approval_node`, which owns the session,
commits/rolls back, and translates the result into `IncidentState` fields.
"""

import uuid
from datetime import datetime

from pydantic import BaseModel

from app.agents.verification import VerificationResult, VerificationStatus
from app.db.models import ApprovalDecision
from app.repositories.action_repository import ActionRepository

# Not a real identity/auth system (CLAUDE.md's own constraint for this
# milestone) -- just the fixed value that fills the existing NOT NULL
# `approvals.approver` column until a real actor concept exists.
DEFAULT_APPROVER = "local-operator"


class ApprovalDecisionRequest(BaseModel):
    """The human's decision. Constructing one always requires an explicit
    `decision` (a bounded `ApprovalDecision`, so an invalid value fails
    Pydantic validation before this ever reaches the service) -- there is
    no default-approve value. `decision_request=None` (not an instance of
    this class with some default) is how "no decision has been made yet"
    is represented; see submit_approval_decision.
    """

    decision: ApprovalDecision
    rejection_reason: str | None = None
    approver: str = DEFAULT_APPROVER


class ApprovalResult(BaseModel):
    """Typed outcome of one submit_approval_decision call. `approval_id`/
    `decision`/`decided_at`/`rejection_reason` are only set once a real
    Approval row exists -- never fabricated to make a pending or failed
    call look decided.
    """

    incident_id: uuid.UUID
    recommended_action_id: uuid.UUID | None
    approval_id: uuid.UUID | None = None
    decision: ApprovalDecision | None = None
    decided_at: datetime | None = None
    rejection_reason: str | None = None
    pending: bool = False
    error: str | None = None


def submit_approval_decision(
    *,
    incident_id: uuid.UUID,
    recommended_action_id: uuid.UUID | None,
    verification_result: VerificationResult | None,
    decision_request: ApprovalDecisionRequest | None,
    actions: ActionRepository,
) -> ApprovalResult:
    """Record a human APPROVED/REJECTED decision about an already-planned
    RecommendedAction. Never executes the action.

    Eligibility (checked in order, first failure wins -- except idempotency,
    which short-circuits everything below it):
    1. A recommended_action_id must be given.
    2. The RecommendedAction it names must exist.
    3. It must belong to `incident_id`.
    4. [idempotency] If it already has a persisted Approval, that decision
       is immutable and is returned as-is -- a second call, whether it
       repeats or contradicts the first, never creates a second row and
       never overwrites the first (docs/DECISIONS.md ADR-027).
    5. Verification must have CONFIRMED a hypothesis -- a REJECTED,
       INCONCLUSIVE, or missing verification can never be approved.
    6. An explicit `decision_request` must be given -- with none, this
       returns a `pending` result, never a silent approval.

    Only step 6 (persisting the Approval via `actions.add_approval`) can
    raise -- a repository/DB failure there is not caught here; it
    propagates to the caller (app.graph.nodes.make_human_approval_node),
    the same outer safety net used by every other real node, so a
    persistence failure can never be mistaken for a successful approval.
    """
    if recommended_action_id is None:
        return ApprovalResult(
            incident_id=incident_id,
            recommended_action_id=None,
            error="no recommended action to approve",
        )

    action = actions.get_action(recommended_action_id)
    if action is None:
        return ApprovalResult(
            incident_id=incident_id,
            recommended_action_id=recommended_action_id,
            error="recommended action not found",
        )
    if action.incident_id != incident_id:
        return ApprovalResult(
            incident_id=incident_id,
            recommended_action_id=recommended_action_id,
            error="recommended action does not belong to this incident",
        )

    existing = actions.list_approvals_for_action(recommended_action_id)
    if existing:
        first = existing[0]
        return ApprovalResult(
            incident_id=incident_id,
            recommended_action_id=recommended_action_id,
            approval_id=first.id,
            decision=first.decision,
            decided_at=first.decided_at,
            rejection_reason=first.rejection_reason,
        )

    if verification_result is None:
        return ApprovalResult(
            incident_id=incident_id,
            recommended_action_id=recommended_action_id,
            error="no verification result is available; this action cannot be approved",
        )
    if verification_result.status is not VerificationStatus.CONFIRMED:
        return ApprovalResult(
            incident_id=incident_id,
            recommended_action_id=recommended_action_id,
            error=(
                f"verification did not confirm a hypothesis "
                f"(status={verification_result.status.value}); this action cannot be approved"
            ),
        )

    if decision_request is None:
        return ApprovalResult(
            incident_id=incident_id,
            recommended_action_id=recommended_action_id,
            pending=True,
        )

    approval = actions.add_approval(
        action_id=recommended_action_id,
        approver=decision_request.approver,
        decision=decision_request.decision,
        rejection_reason=decision_request.rejection_reason,
    )

    return ApprovalResult(
        incident_id=incident_id,
        recommended_action_id=recommended_action_id,
        approval_id=approval.id,
        decision=approval.decision,
        decided_at=approval.decided_at,
        rejection_reason=approval.rejection_reason,
    )
