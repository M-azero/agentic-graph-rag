"""Let a shelf use the operator's outside tools.

One boolean on `shelves`, off for every existing shelf: answers that may draw
on a third-party service instead of only the user's own documents are a
change each owner makes deliberately, never one a migration makes for them.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-27
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "shelves",
        sa.Column(
            "external_tools", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
    )


def downgrade() -> None:
    op.drop_column("shelves", "external_tools")
