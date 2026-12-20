"""documents.published_at: when the broker confirmed the document's message

Revision ID: 0006_published_at
Revises: 0005_demo_usage
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_published_at"
down_revision: str | None = "0005_demo_usage"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("published_at", sa.DateTime(timezone=True), nullable=True))
    # Anything past `queued` was necessarily delivered; queued rows stay null for the relay.
    op.execute(
        "UPDATE documents SET published_at = created_at"
        " WHERE status IN ('processing', 'ready', 'failed')"
    )


def downgrade() -> None:
    op.drop_column("documents", "published_at")
