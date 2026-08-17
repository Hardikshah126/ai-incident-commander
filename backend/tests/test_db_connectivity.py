from sqlalchemy import text
from sqlalchemy.engine import Engine


def test_can_connect_and_query(db_engine: Engine) -> None:
    with db_engine.connect() as conn:
        result = conn.execute(text("SELECT 1"))
        assert result.scalar_one() == 1
