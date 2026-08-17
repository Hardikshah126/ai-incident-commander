import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db.models import (
    EvidenceRelationship,
    Hypothesis,
    HypothesisEvidenceLink,
    HypothesisStatus,
    VerificationOutcome,
    VerificationResult,
    VerificationResultEvidenceLink,
)


class HypothesisRepository:
    """Data access for `hypotheses` and their `verification_results`."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(
        self,
        *,
        incident_id: uuid.UUID,
        description: str,
        confidence: float,
        status: HypothesisStatus = HypothesisStatus.PROPOSED,
    ) -> Hypothesis:
        hypothesis = Hypothesis(
            incident_id=incident_id, description=description, confidence=confidence, status=status
        )
        self._session.add(hypothesis)
        self._session.flush()
        return hypothesis

    def link_evidence(
        self,
        hypothesis_id: uuid.UUID,
        evidence_id: uuid.UUID,
        relationship_type: EvidenceRelationship,
    ) -> HypothesisEvidenceLink:
        link = HypothesisEvidenceLink(
            hypothesis_id=hypothesis_id,
            evidence_id=evidence_id,
            relationship_type=relationship_type,
        )
        self._session.add(link)
        self._session.flush()
        return link

    def get(self, hypothesis_id: uuid.UUID) -> Hypothesis | None:
        stmt = (
            select(Hypothesis)
            .where(Hypothesis.id == hypothesis_id)
            .options(selectinload(Hypothesis.evidence_links))
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def list_for_incident(self, incident_id: uuid.UUID) -> list[Hypothesis]:
        stmt = select(Hypothesis).where(Hypothesis.incident_id == incident_id)
        return list(self._session.execute(stmt).scalars().all())

    def update_status(
        self, hypothesis_id: uuid.UUID, status: HypothesisStatus
    ) -> Hypothesis | None:
        hypothesis = self._session.get(Hypothesis, hypothesis_id)
        if hypothesis is None:
            return None
        hypothesis.status = status
        self._session.flush()
        return hypothesis

    def add_verification_result(
        self,
        *,
        hypothesis_id: uuid.UUID,
        outcome: VerificationOutcome,
        reasoning: str,
        evidence_ids: Sequence[uuid.UUID] = (),
    ) -> VerificationResult:
        result = VerificationResult(hypothesis_id=hypothesis_id, outcome=outcome, reasoning=reasoning)
        self._session.add(result)
        self._session.flush()
        for evidence_id in evidence_ids:
            link = VerificationResultEvidenceLink(
                verification_result_id=result.id, evidence_id=evidence_id
            )
            self._session.add(link)
        self._session.flush()
        return result

    def get_verification_result(self, verification_result_id: uuid.UUID) -> VerificationResult | None:
        return self._session.get(VerificationResult, verification_result_id)
