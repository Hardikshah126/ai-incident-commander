"""add action planner fields

Revision ID: defa7817b599
Revises: 227ab4ca473c
Create Date: 2026-08-18 11:30:19.701667

Milestone 11 (Action Planner) needs `RecommendedAction` fields the initial
schema has no room for (expected_impact, rollback_plan,
requires_human_approval, confidence), and a new `AgentName.ACTION_PLANNING`
value so the Action Planner can persist an `AgentExecution` like every
other real agent -- see docs/DECISIONS.md ADR-026. `server_default`s below
only exist to make this migration valid against a non-empty table; the
application always supplies real values explicitly going forward
(app/repositories/action_repository.py).

Adding a Postgres enum value cannot be reversed by `DROP VALUE` (Postgres
has no such operation short of recreating the whole type) -- `downgrade()`
intentionally leaves `ACTION_PLANNING` in place rather than faking
reversibility; this is documented, not an oversight.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'defa7817b599'
down_revision: Union[str, None] = '227ab4ca473c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TYPE agent_name ADD VALUE IF NOT EXISTS 'ACTION_PLANNING'")
    op.add_column(
        'recommended_actions', sa.Column('expected_impact', sa.Text(), nullable=False, server_default='')
    )
    op.add_column(
        'recommended_actions', sa.Column('rollback_plan', sa.Text(), nullable=False, server_default='')
    )
    op.add_column(
        'recommended_actions',
        sa.Column('requires_human_approval', sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        'recommended_actions',
        sa.Column('confidence', sa.Numeric(precision=3, scale=2), nullable=False, server_default='0'),
    )
    op.create_check_constraint(
        op.f('ck_recommended_actions_confidence_range'),
        'recommended_actions',
        'confidence >= 0 AND confidence <= 1',
    )


def downgrade() -> None:
    op.drop_constraint(op.f('ck_recommended_actions_confidence_range'), 'recommended_actions', type_='check')
    op.drop_column('recommended_actions', 'confidence')
    op.drop_column('recommended_actions', 'requires_human_approval')
    op.drop_column('recommended_actions', 'rollback_plan')
    op.drop_column('recommended_actions', 'expected_impact')
    # ACTION_PLANNING enum value intentionally left in place -- see module
    # docstring.
