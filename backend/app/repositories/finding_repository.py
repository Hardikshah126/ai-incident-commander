import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db.models import Finding, FindingEvidenceLink


class FindingRepository:
    """Data access for `findings` and their evidence links."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(
        self,
        *,
        agent_execution_id: uuid.UUID,
        finding_text: str,
        evidence_source: str,
        confidence: float,
        reasoning_summary: str,
        evidence_ids: Sequence[uuid.UUID] = (),
    ) -> Finding:
        finding = Finding(
            agent_execution_id=agent_execution_id,
            finding_text=finding_text,
            evidence_source=evidence_source,
            confidence=confidence,
            reasoning_summary=reasoning_summary,
        )
        self._session.add(finding)
        self._session.flush()
        for evidence_id in evidence_ids:
            self.link_evidence(finding.id, evidence_id)
        self._session.flush()
        return finding

    def link_evidence(self, finding_id: uuid.UUID, evidence_id: uuid.UUID) -> FindingEvidenceLink:
        link = FindingEvidenceLink(finding_id=finding_id, evidence_id=evidence_id)
        self._session.add(link)
        self._session.flush()
        return link

    def get(self, finding_id: uuid.UUID) -> Finding | None:
        stmt = (
            select(Finding)
            .where(Finding.id == finding_id)
            .options(selectinload(Finding.evidence_links))
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def list_for_agent_execution(self, agent_execution_id: uuid.UUID) -> list[Finding]:
        stmt = select(Finding).where(Finding.agent_execution_id == agent_execution_id)
        return list(self._session.execute(stmt).scalars().all())
