import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import IncidentReport


class ReportRepository:
    """Data access for the `incident_reports` table."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(
        self, *, incident_id: uuid.UUID, narrative: str, structured_summary: dict
    ) -> IncidentReport:
        report = IncidentReport(
            incident_id=incident_id, narrative=narrative, structured_summary=structured_summary
        )
        self._session.add(report)
        self._session.flush()
        return report

    def get_for_incident(self, incident_id: uuid.UUID) -> IncidentReport | None:
        stmt = select(IncidentReport).where(IncidentReport.incident_id == incident_id)
        return self._session.execute(stmt).scalar_one_or_none()
