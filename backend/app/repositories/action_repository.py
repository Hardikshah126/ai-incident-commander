import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db.models import Approval, ApprovalDecision, RecommendedAction, RiskLevel


class ActionRepository:
    """Data access for `recommended_actions` and their `approvals`."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create_action(
        self,
        *,
        incident_id: uuid.UUID,
        description: str,
        risk_level: RiskLevel,
        rationale: str,
        expected_impact: str,
        rollback_plan: str,
        requires_human_approval: bool,
        confidence: float,
    ) -> RecommendedAction:
        action = RecommendedAction(
            incident_id=incident_id,
            description=description,
            risk_level=risk_level,
            rationale=rationale,
            expected_impact=expected_impact,
            rollback_plan=rollback_plan,
            requires_human_approval=requires_human_approval,
            confidence=confidence,
        )
        self._session.add(action)
        self._session.flush()
        return action

    def get_action(self, action_id: uuid.UUID) -> RecommendedAction | None:
        stmt = (
            select(RecommendedAction)
            .where(RecommendedAction.id == action_id)
            .options(selectinload(RecommendedAction.approvals))
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def list_actions_for_incident(self, incident_id: uuid.UUID) -> list[RecommendedAction]:
        stmt = select(RecommendedAction).where(RecommendedAction.incident_id == incident_id)
        return list(self._session.execute(stmt).scalars().all())

    def add_approval(
        self,
        *,
        action_id: uuid.UUID,
        approver: str,
        decision: ApprovalDecision,
        rejection_reason: str | None = None,
    ) -> Approval:
        approval = Approval(
            action_id=action_id,
            approver=approver,
            decision=decision,
            rejection_reason=rejection_reason,
        )
        self._session.add(approval)
        self._session.flush()
        return approval

    def list_approvals_for_action(self, action_id: uuid.UUID) -> list[Approval]:
        stmt = select(Approval).where(Approval.action_id == action_id)
        return list(self._session.execute(stmt).scalars().all())
