import uuid
from collections.abc import Generator

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import Incident
from app.repositories.incident_repository import IncidentRepository


@pytest.fixture(scope="session")
def db_engine() -> Engine:
    """Engine for the real Postgres container from docker-compose.yml.

    Assumes `alembic upgrade head` has already been run against this
    database (see docs/DEVELOPMENT.md) -- these tests exercise the schema,
    not migration application itself (that's tests/test_migrations.py).
    """
    return create_engine(get_settings().database_url, pool_pre_ping=True)


@pytest.fixture
def db_session(db_engine: Engine) -> Generator[Session, None, None]:
    """A Session bound to a connection whose outer transaction is always
    rolled back, so every test starts from a clean slate and no test
    leaves data behind -- no separate test database required.
    """
    connection = db_engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture
def real_incident_id(db_engine: Engine) -> Generator[uuid.UUID, None, None]:
    """A real, committed Incident row, for tests that exercise code which
    opens its own session per call (e.g. the real triage graph node --
    see app.graph.nodes.make_triage_node) and therefore can't participate
    in `db_session`'s rolled-back transaction. Deletes the incident
    (cascading to anything created under it) after the test.
    """
    with Session(bind=db_engine) as session:
        incident = IncidentRepository(session).create(title="graph integration test incident", raw_trigger={})
        session.commit()
        incident_id = incident.id

    yield incident_id

    with Session(bind=db_engine) as session:
        incident = session.get(Incident, incident_id)
        if incident is not None:
            session.delete(incident)
            session.commit()
