"""Web search on by default.

0007 added the per-shelf switch, off everywhere. Outside tools are now offered
to the agent the way current assistants offer search: always available, used
only when a question needs it, and only for questions on the shelf's subject
(the router still declines unrelated requests). So the switch defaults to on,
for new shelves and existing ones; an owner can still turn it off per shelf.

The switch was a day old when this ran, and off everywhere by default, so no
owner's deliberate choice is being overwritten.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-28
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("shelves", "external_tools", server_default=sa.text("true"))
    op.execute("UPDATE shelves SET external_tools = true")


def downgrade() -> None:
    op.alter_column("shelves", "external_tools", server_default=sa.text("false"))
