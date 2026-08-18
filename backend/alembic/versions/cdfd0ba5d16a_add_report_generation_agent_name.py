"""add report generation agent name

Revision ID: cdfd0ba5d16a
Revises: e39461b36ee7
Create Date: 2026-08-18 16:22:06.894958

Milestone 13 (Final Report) needs a new `AgentName.REPORT_GENERATION` value so the
real report agent can persist an `AgentExecution` like every other real agent -- see
docs/DECISIONS.md ADR-028. No new columns or tables: `IncidentReport` (narrative,
structured_summary JSONB) already had everything the report needed.

Adding a Postgres enum value cannot be reversed by `DROP VALUE` (Postgres has no such
operation short of recreating the whole type) -- `downgrade()` intentionally leaves
`REPORT_GENERATION` in place rather than faking reversibility; same precedent as
`defa7817b599` (ACTION_PLANNING).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'cdfd0ba5d16a'
down_revision: Union[str, None] = 'e39461b36ee7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TYPE agent_name ADD VALUE IF NOT EXISTS 'REPORT_GENERATION'")


def downgrade() -> None:
    # REPORT_GENERATION enum value intentionally left in place -- see module
    # docstring.
    pass
