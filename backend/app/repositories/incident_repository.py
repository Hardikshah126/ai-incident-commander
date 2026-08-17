import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db.models import Incident, IncidentStatus


class IncidentRepository:
    """Data access for the `incidents` table. No agent/orchestration logic here."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(
        self,
        *,
        title: str,
        raw_trigger: dict,
        status: IncidentStatus = IncidentStatus.NEW,
        service: str | None = None,
        severity: str | None = None,
        detected_at: datetime | None = None,
    ) -> Incident:
        incident = Incident(
            title=title,
            raw_trigger=raw_trigger,
            status=status,
            service=service,
            severity=severity,
            detected_at=detected_at,
        )
        self._session.add(incident)
        self._session.flush()
        return incident

    def get(self, incident_id: uuid.UUID) -> Incident | None:
        return self._session.get(Incident, incident_id)

    def get_with_relations(self, incident_id: uuid.UUID) -> Incident | None:
        # populate_existing: always reflect current DB state, even if this
        # Incident (or a relationship on it) is already in the session's
        # identity map from an earlier, now-stale load.
        stmt = (
            select(Incident)
            .where(Incident.id == incident_id)
            .options(
                selectinload(Incident.agent_executions),
                selectinload(Incident.hypotheses),
                selectinload(Incident.recommended_actions),
                selectinload(Incident.report),
            )
            .execution_options(populate_existing=True)
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def list_all(self, limit: int = 100) -> list[Incident]:
        stmt = select(Incident).order_by(Incident.created_at.desc()).limit(limit)
        return list(self._session.execute(stmt).scalars().all())

    def update_status(self, incident_id: uuid.UUID, status: IncidentStatus) -> Incident | None:
        incident = self.get(incident_id)
        if incident is None:
            return None
        incident.status = status
        self._session.flush()
        return incident
