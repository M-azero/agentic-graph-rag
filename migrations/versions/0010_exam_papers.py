"""Exam mode: past papers read into cards, and exam shelves on the exam preset.

`exam_papers` holds one card per file on an exam shelf (see graphrag/exams):
who set the paper, when, what kind, and its questions with format, topic and
marks. It goes with its file and its account (ON DELETE CASCADE).

Shelves already named like an exam shelf ("Exams", "Past papers", "Midterm",
"امتحانات") and still on the neutral preset move to the new exam preset, the
one new shelves with such names now start on. A shelf whose owner chose any
other preset keeps it.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-28
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "exam_papers",
        sa.Column("file_id", sa.String(16), sa.ForeignKey("files.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("is_exam", sa.Boolean(), nullable=False),
        sa.Column("course", sa.String(120), nullable=False),
        sa.Column("lecturer", sa.String(80), nullable=False),
        sa.Column("year", sa.String(20), nullable=False),
        sa.Column("term", sa.String(30), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("total_marks", sa.Float(), nullable=True),
        sa.Column("duration", sa.String(30), nullable=False),
        sa.Column("questions", postgresql.JSONB(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
    )
    op.create_index("ix_exam_papers_user_id", "exam_papers", ["user_id"])
    op.execute(
        "UPDATE shelves SET preset = 'exam' WHERE preset = 'general' AND ("
        r"name ~* '\m(exams?|midterms?|finals?|past[ _-]*papers?|quiz(zes)?|test[ _-]*banks?)\M'"
        " OR name ~ '(امتحان|اختبار|نماذج)')"
    )


def downgrade() -> None:
    op.execute("UPDATE shelves SET preset = 'general' WHERE preset = 'exam'")
    op.drop_index("ix_exam_papers_user_id", table_name="exam_papers")
    op.drop_table("exam_papers")
