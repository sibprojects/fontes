"""demo_usage: questions answered per day, for the public demo's daily cap

Revision ID: 0005_demo_usage
Revises: 0004_follow_ups
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_demo_usage"
down_revision: str | None = "0004_follow_ups"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "demo_usage",
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("questions", sa.Integer(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("demo_usage")
