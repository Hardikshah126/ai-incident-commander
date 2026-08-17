import uuid

from sqlalchemy.orm import Session

from app.db.models import IncidentStatus
from app.repositories.incident_repository import IncidentRepository


def test_create_and_retrieve_incident(db_session: Session) -> None:
    repo = IncidentRepository(db_session)

    incident = repo.create(
        title="High latency on checkout-service",
        raw_trigger={"alert": "p99_latency_high", "service": "checkout-service"},
    )

    assert incident.id is not None
    assert incident.status == IncidentStatus.NEW
    assert incident.created_at is not None
    assert incident.updated_at is not None

    fetched = repo.get(incident.id)
    assert fetched is not None
    assert fetched.id == incident.id
    assert fetched.title == "High latency on checkout-service"
    assert fetched.raw_trigger == {"alert": "p99_latency_high", "service": "checkout-service"}


def test_get_missing_incident_returns_none(db_session: Session) -> None:
    repo = IncidentRepository(db_session)
    assert repo.get(uuid.uuid4()) is None


def test_update_status(db_session: Session) -> None:
    repo = IncidentRepository(db_session)
    incident = repo.create(title="Memory leak", raw_trigger={"alert": "oom_kill"})

    updated = repo.update_status(incident.id, IncidentStatus.INVESTIGATING)

    assert updated is not None
    assert updated.status == IncidentStatus.INVESTIGATING
    assert repo.get(incident.id).status == IncidentStatus.INVESTIGATING


def test_list_all_returns_created_incidents(db_session: Session) -> None:
    # Note: not asserting exact ordering here -- Postgres `now()` (used for
    # created_at's server_default) returns the same value for every
    # statement within one transaction, and tests run inside a single
    # rolled-back transaction (see conftest.py), so timestamp-based
    # ordering isn't meaningfully distinguishable within a single test.
    repo = IncidentRepository(db_session)
    first = repo.create(title="First incident", raw_trigger={})
    second = repo.create(title="Second incident", raw_trigger={})

    ids = {i.id for i in repo.list_all()}
    assert {first.id, second.id} <= ids
