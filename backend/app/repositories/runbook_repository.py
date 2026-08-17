import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import RunbookChunk


class RunbookRepository:
    """Data access for `runbook_chunks` (pgvector-backed RAG store)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create_chunk(
        self, *, content: str, embedding: list[float], source: str | None = None
    ) -> RunbookChunk:
        chunk = RunbookChunk(content=content, embedding=embedding, source=source)
        self._session.add(chunk)
        self._session.flush()
        return chunk

    def get(self, chunk_id: uuid.UUID) -> RunbookChunk | None:
        return self._session.get(RunbookChunk, chunk_id)

    def search_similar(self, embedding: list[float], limit: int = 5) -> list[RunbookChunk]:
        stmt = (
            select(RunbookChunk)
            .order_by(RunbookChunk.embedding.cosine_distance(embedding))
            .limit(limit)
        )
        return list(self._session.execute(stmt).scalars().all())
