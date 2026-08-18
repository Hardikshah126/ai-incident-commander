"""Unit tests for the Human Approval service
(app/services/approval_service.py) -- `submit_approval_decision` called
directly, not through the graph. Real Postgres (never mocked); no LLM
provider anywhere in this file at all -- this service makes zero LLM
calls, unlike every agent-level test file in this suite.
"""

import uuid

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.agents.verification import VerificationResult, VerificationStatus
from app.db.models import ApprovalDecision, RiskLevel
from app.repositories.action_repository import ActionRepository
from app.repositories.incident_repository import IncidentRepository
from app.services.approval_service import ApprovalDecisionRequest, submit_approval_decision


def _setup(db_session: Session):
    incident = IncidentRepository(db_session).create(title="t", raw_trigger={"service": "checkout-service"})
    return incident.id, ActionRepository(db_session)


def _action(actions: ActionRepository, incident_id: uuid.UUID, **overrides: object):
    defaults = dict(
        incident_id=incident_id,
        description="roll back deployment d-123",
        risk_level=RiskLevel.HIGH,
        rationale="confirmed root cause",
        expected_impact="error rate returns to baseline",
        rollback_plan="redeploy forward if this makes things worse",
        requires_human_approval=True,
        confidence=0.8,
    )
    defaults.update(overrides)
    return actions.create_action(**defaults)


def _confirmed_verification(**overrides: object) -> VerificationResult:
    defaults = dict(
        hypothesis_id=uuid.uuid4(),
        status=VerificationStatus.CONFIRMED,
        confirmed=True,
        unresolved=False,
        confidence=0.85,
        supporting_evidence_ids=[uuid.uuid4()],
        contradicting_evidence_ids=[],
        observation_ids=[uuid.uuid4()],
        reasoning_summary="confirmed",
        unresolved_questions=[],
        summary="confirmed",
    )
    defaults.update(overrides)
    return VerificationResult(**defaults)


class _FailingActionRepository:
    """Wraps a real ActionRepository but makes add_approval raise, to prove
    submit_approval_decision propagates a persistence failure rather than
    swallowing it into a fake successful approval."""

    def __init__(self, real: ActionRepository) -> None:
        self._real = real

    def get_action(self, action_id: uuid.UUID):
        return self._real.get_action(action_id)

    def list_approvals_for_action(self, action_id: uuid.UUID):
        return self._real.list_approvals_for_action(action_id)

    def add_approval(self, **kwargs: object):
        raise RuntimeError("database unreachable")


# --- 1. valid approve / reject ---------------------------------------------


def test_approved_decision_is_persisted_and_returned(db_session: Session) -> None:
    incident_id, actions = _setup(db_session)
    action = _action(actions, incident_id)
    verification = _confirmed_verification()

    outcome = submit_approval_decision(
        incident_id=incident_id,
        recommended_action_id=action.id,
        verification_result=verification,
        decision_request=ApprovalDecisionRequest(decision=ApprovalDecision.APPROVED),
        actions=actions,
    )

    assert outcome.error is None
    assert outcome.pending is False
    assert outcome.decision is ApprovalDecision.APPROVED
    assert outcome.approval_id is not None
    assert outcome.decided_at is not None
    assert outcome.incident_id == incident_id
    assert outcome.recommended_action_id == action.id

    # submit_approval_decision's own internal get_action call already
    # cached an (empty) `.approvals` collection on this identity-mapped
    # object -- expire it so this reload reflects the row just persisted.
    db_session.expire_all()
    reloaded = actions.get_action(action.id)
    assert len(reloaded.approvals) == 1
    assert reloaded.approvals[0].decision is ApprovalDecision.APPROVED
    assert reloaded.approvals[0].id == outcome.approval_id


def test_rejected_decision_is_persisted_with_reason(db_session: Session) -> None:
    incident_id, actions = _setup(db_session)
    action = _action(actions, incident_id)
    verification = _confirmed_verification()

    outcome = submit_approval_decision(
        incident_id=incident_id,
        recommended_action_id=action.id,
        verification_result=verification,
        decision_request=ApprovalDecisionRequest(
            decision=ApprovalDecision.REJECTED, rejection_reason="rollback is riskier than the outage"
        ),
        actions=actions,
    )

    assert outcome.decision is ApprovalDecision.REJECTED
    assert outcome.rejection_reason == "rollback is riskier than the outage"

    db_session.expire_all()
    reloaded = actions.get_action(action.id)
    assert reloaded.approvals[0].rejection_reason == "rollback is riskier than the outage"


# --- 2. missing action / missing or non-confirmed verification -------------


def test_missing_recommended_action_cannot_be_approved(db_session: Session) -> None:
    incident_id, actions = _setup(db_session)

    outcome = submit_approval_decision(
        incident_id=incident_id,
        recommended_action_id=None,
        verification_result=_confirmed_verification(),
        decision_request=ApprovalDecisionRequest(decision=ApprovalDecision.APPROVED),
        actions=actions,
    )

    assert outcome.error is not None
    assert "no recommended action" in outcome.error
    assert outcome.decision is None
    assert outcome.approval_id is None


def test_nonexistent_recommended_action_id_cannot_be_approved(db_session: Session) -> None:
    incident_id, actions = _setup(db_session)

    outcome = submit_approval_decision(
        incident_id=incident_id,
        recommended_action_id=uuid.uuid4(),
        verification_result=_confirmed_verification(),
        decision_request=ApprovalDecisionRequest(decision=ApprovalDecision.APPROVED),
        actions=actions,
    )

    assert outcome.error is not None
    assert "not found" in outcome.error


def test_missing_verification_cannot_be_approved(db_session: Session) -> None:
    incident_id, actions = _setup(db_session)
    action = _action(actions, incident_id)

    outcome = submit_approval_decision(
        incident_id=incident_id,
        recommended_action_id=action.id,
        verification_result=None,
        decision_request=ApprovalDecisionRequest(decision=ApprovalDecision.APPROVED),
        actions=actions,
    )

    assert outcome.error is not None
    assert "no verification result" in outcome.error
    assert actions.list_approvals_for_action(action.id) == []


def test_rejected_verification_cannot_be_approved(db_session: Session) -> None:
    incident_id, actions = _setup(db_session)
    action = _action(actions, incident_id)
    verification = _confirmed_verification(status=VerificationStatus.REJECTED, confirmed=False)

    outcome = submit_approval_decision(
        incident_id=incident_id,
        recommended_action_id=action.id,
        verification_result=verification,
        decision_request=ApprovalDecisionRequest(decision=ApprovalDecision.APPROVED),
        actions=actions,
    )

    assert outcome.error is not None
    assert "did not confirm" in outcome.error
    assert actions.list_approvals_for_action(action.id) == []


def test_inconclusive_verification_cannot_be_approved(db_session: Session) -> None:
    incident_id, actions = _setup(db_session)
    action = _action(actions, incident_id)
    verification = _confirmed_verification(status=VerificationStatus.INCONCLUSIVE, confirmed=False, unresolved=True)

    outcome = submit_approval_decision(
        incident_id=incident_id,
        recommended_action_id=action.id,
        verification_result=verification,
        decision_request=ApprovalDecisionRequest(decision=ApprovalDecision.APPROVED),
        actions=actions,
    )

    assert outcome.error is not None
    assert actions.list_approvals_for_action(action.id) == []


# --- 3. no explicit decision -> pending, never auto-approved ---------------


def test_no_decision_supplied_produces_pending_not_auto_approval(db_session: Session) -> None:
    incident_id, actions = _setup(db_session)
    action = _action(actions, incident_id, risk_level=RiskLevel.LOW)

    outcome = submit_approval_decision(
        incident_id=incident_id,
        recommended_action_id=action.id,
        verification_result=_confirmed_verification(),
        decision_request=None,
        actions=actions,
    )

    assert outcome.pending is True
    assert outcome.error is None
    assert outcome.decision is None
    assert actions.list_approvals_for_action(action.id) == []


def test_high_risk_action_requires_an_explicit_decision(db_session: Session) -> None:
    incident_id, actions = _setup(db_session)
    action = _action(actions, incident_id, risk_level=RiskLevel.HIGH)

    outcome = submit_approval_decision(
        incident_id=incident_id,
        recommended_action_id=action.id,
        verification_result=_confirmed_verification(),
        decision_request=None,
        actions=actions,
    )

    assert outcome.pending is True
    assert actions.list_approvals_for_action(action.id) == []


# --- 4. incident/action reference correctness -------------------------------


def test_approval_references_the_actual_incident_and_action(db_session: Session) -> None:
    incident_id, actions = _setup(db_session)
    action = _action(actions, incident_id)

    outcome = submit_approval_decision(
        incident_id=incident_id,
        recommended_action_id=action.id,
        verification_result=_confirmed_verification(),
        decision_request=ApprovalDecisionRequest(decision=ApprovalDecision.APPROVED),
        actions=actions,
    )

    assert outcome.incident_id == incident_id
    assert outcome.recommended_action_id == action.id


def test_action_belonging_to_another_incident_is_rejected(db_session: Session) -> None:
    incident_id, actions = _setup(db_session)
    other_incident_id, _ = _setup(db_session)
    action = _action(actions, other_incident_id)

    outcome = submit_approval_decision(
        incident_id=incident_id,
        recommended_action_id=action.id,
        verification_result=_confirmed_verification(),
        decision_request=ApprovalDecisionRequest(decision=ApprovalDecision.APPROVED),
        actions=actions,
    )

    assert outcome.error is not None
    assert "does not belong" in outcome.error
    assert actions.list_approvals_for_action(action.id) == []


# --- 5. invalid decision -----------------------------------------------------


def test_invalid_decision_value_fails_validation() -> None:
    with pytest.raises(ValidationError):
        ApprovalDecisionRequest(decision="MAYBE")


# --- 6. idempotency / immutability ------------------------------------------


def test_duplicate_approval_call_returns_the_existing_decision(db_session: Session) -> None:
    incident_id, actions = _setup(db_session)
    action = _action(actions, incident_id)
    verification = _confirmed_verification()
    request = ApprovalDecisionRequest(decision=ApprovalDecision.APPROVED)

    first = submit_approval_decision(
        incident_id=incident_id,
        recommended_action_id=action.id,
        verification_result=verification,
        decision_request=request,
        actions=actions,
    )
    second = submit_approval_decision(
        incident_id=incident_id,
        recommended_action_id=action.id,
        verification_result=verification,
        decision_request=request,
        actions=actions,
    )

    assert second.approval_id == first.approval_id
    assert len(actions.list_approvals_for_action(action.id)) == 1


def test_conflicting_second_decision_does_not_overwrite_the_first(db_session: Session) -> None:
    incident_id, actions = _setup(db_session)
    action = _action(actions, incident_id)
    verification = _confirmed_verification()

    first = submit_approval_decision(
        incident_id=incident_id,
        recommended_action_id=action.id,
        verification_result=verification,
        decision_request=ApprovalDecisionRequest(decision=ApprovalDecision.APPROVED),
        actions=actions,
    )
    second = submit_approval_decision(
        incident_id=incident_id,
        recommended_action_id=action.id,
        verification_result=verification,
        decision_request=ApprovalDecisionRequest(
            decision=ApprovalDecision.REJECTED, rejection_reason="changed my mind"
        ),
        actions=actions,
    )

    assert first.decision is ApprovalDecision.APPROVED
    assert second.decision is ApprovalDecision.APPROVED  # first decision wins, immutable
    assert second.approval_id == first.approval_id
    persisted = actions.list_approvals_for_action(action.id)
    assert len(persisted) == 1
    assert persisted[0].decision is ApprovalDecision.APPROVED


# --- 7. repository / persistence failure ------------------------------------


def test_repository_failure_raises_and_persists_nothing(db_session: Session) -> None:
    incident_id, actions = _setup(db_session)
    action = _action(actions, incident_id)
    failing_actions = _FailingActionRepository(actions)

    with pytest.raises(RuntimeError):
        submit_approval_decision(
            incident_id=incident_id,
            recommended_action_id=action.id,
            verification_result=_confirmed_verification(),
            decision_request=ApprovalDecisionRequest(decision=ApprovalDecision.APPROVED),
            actions=failing_actions,
        )

    assert actions.list_approvals_for_action(action.id) == []


# --- 8. no execution concept / zero LLM calls -------------------------------


def test_approval_result_has_no_execution_concept(db_session: Session) -> None:
    incident_id, actions = _setup(db_session)
    action = _action(actions, incident_id)

    outcome = submit_approval_decision(
        incident_id=incident_id,
        recommended_action_id=action.id,
        verification_result=_confirmed_verification(),
        decision_request=ApprovalDecisionRequest(decision=ApprovalDecision.APPROVED),
        actions=actions,
    )

    # Recording a decision never changes the RecommendedAction itself --
    # there is no "executed" state anywhere in this codebase to transition to.
    assert not hasattr(outcome, "executed")
    reloaded = actions.get_action(action.id)
    assert reloaded.description == action.description
    assert reloaded.risk_level == action.risk_level


def test_submit_approval_decision_takes_no_llm_provider() -> None:
    import inspect

    params = inspect.signature(submit_approval_decision).parameters
    assert "llm" not in params
    assert "llm_provider" not in params
