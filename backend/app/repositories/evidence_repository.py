import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Evidence


class EvidenceRepository:
    """Data access for the `evidence` table."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(
        self,
        *,
        tool_call_id: uuid.UUID,
        source: str,
        raw_payload: dict,
        collected_at: datetime | None = None,
    ) -> Evidence:
        kwargs = {"tool_call_id": tool_call_id, "source": source, "raw_payload": raw_payload}
        if collected_at is not None:
            kwargs["collected_at"] = collected_at
        evidence = Evidence(**kwargs)
        self._session.add(evidence)
        self._session.flush()
        return evidence

    def get(self, evidence_id: uuid.UUID) -> Evidence | None:
        return self._session.get(Evidence, evidence_id)

    def list_for_tool_call(self, tool_call_id: uuid.UUID) -> list[Evidence]:
        stmt = select(Evidence).where(Evidence.tool_call_id == tool_call_id)
        return list(self._session.execute(stmt).scalars().all())
