from collections.abc import Generator

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.config import get_settings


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
