import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.repositories.runbook_repository import RunbookRepository


def test_pgvector_extension_is_installed(db_engine: Engine) -> None:
    with db_engine.connect() as conn:
        result = conn.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'"))
        assert result.first() is not None


def test_runbook_chunk_embedding_round_trips_and_is_searchable(db_session: Session) -> None:
    repo = RunbookRepository(db_session)
    embedding = [0.0] * 384
    embedding[0] = 1.0

    chunk = repo.create_chunk(
        content="Restart the affected pods.", embedding=embedding, source="runbook-1"
    )

    fetched = repo.get(chunk.id)
    assert fetched is not None
    assert fetched.content == "Restart the affected pods."
    assert len(fetched.embedding) == 384
    assert fetched.embedding[0] == pytest.approx(1.0)

    results = repo.search_similar(embedding, limit=1)
    assert results and results[0].id == chunk.id
