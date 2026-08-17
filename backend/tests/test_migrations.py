from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect
from sqlalchemy.engine import Engine

EXPECTED_TABLES = {
    "incidents",
    "agent_executions",
    "tool_calls",
    "evidence",
    "findings",
    "finding_evidence_links",
    "hypotheses",
    "hypothesis_evidence_links",
    "verification_results",
    "verification_result_evidence_links",
    "recommended_actions",
    "approvals",
    "incident_reports",
    "runbook_chunks",
}


def _alembic_config() -> Config:
    backend_dir = Path(__file__).resolve().parent.parent
    return Config(str(backend_dir / "alembic.ini"))


def test_migrations_apply_cleanly_from_a_clean_database(db_engine: Engine) -> None:
    """Proves `alembic upgrade head` works against a database with none of
    this project's tables in it -- not just "works because it already ran
    once". Leaves the database at head for every other test.
    """
    cfg = _alembic_config()

    command.downgrade(cfg, "base")
    inspector = inspect(db_engine)
    assert not (EXPECTED_TABLES & set(inspector.get_table_names()))

    command.upgrade(cfg, "head")
    inspector = inspect(db_engine)
    assert EXPECTED_TABLES <= set(inspector.get_table_names())
