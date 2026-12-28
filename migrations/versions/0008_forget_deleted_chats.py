"""Remove what earlier deletions left behind.

Until now, deleting a chat only hid it: the row stayed, with every message, and
the assistant's saved memory of it stayed in the checkpoint tables. Throwaway
runs (questions asked from a connected app, runs opened in the inspector) left
their memory behind too. The code now deletes all of that as it happens; this
removes what was left before.

Memory keys are `{corpus}:{thread}`, and a corpus name never holds a colon
(see `sanitize_user`), so the part after the colon is the thread: a chat's
UUID, or `mcp-…` / `trace-…` for a throwaway run.

The checkpoint tables exist only where agent memory runs on Postgres, so each
is checked first. There is no downgrade: deleted data does not come back.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-28
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

# Writes and blobs first: they reference a checkpoint by thread, not by key.
_CHECKPOINT_TABLES = ("checkpoint_writes", "checkpoint_blobs", "checkpoints")


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for table in _CHECKPOINT_TABLES:
        if not inspector.has_table(table):
            continue
        bind.execute(
            sa.text(
                f"DELETE FROM {table} c USING threads t "  # noqa: S608 - fixed names
                "WHERE t.deleted_at IS NOT NULL "
                "AND right(c.thread_id, 37) = ':' || t.id::text"
            )
        )
        bind.execute(
            sa.text(
                f"DELETE FROM {table} "  # noqa: S608 - fixed names
                "WHERE split_part(thread_id, ':', 2) LIKE 'mcp-%' "
                "OR split_part(thread_id, ':', 2) LIKE 'trace-%'"
            )
        )
    # Messages go with their thread (ON DELETE CASCADE).
    bind.execute(sa.text("DELETE FROM threads WHERE deleted_at IS NOT NULL"))


def downgrade() -> None:
    pass
