"""Connected AI apps: OAuth clients, grants, codes and tokens for MCP.

Every credential column is a SHA-256 hash. A grant is what the account page
lists under "Connected apps"; deleting or revoking it ends every token under it.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-27
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def _ts(name: str, *, nullable: bool = True, now: bool = False) -> sa.Column:
    return sa.Column(
        name, sa.DateTime(timezone=True), nullable=nullable,
        server_default=sa.func.now() if now else None,
    )


def upgrade() -> None:
    op.create_table(
        "oauth_clients",
        sa.Column("client_id", sa.String(64), primary_key=True),
        sa.Column("secret_hash", sa.Text(), nullable=True),
        sa.Column("name", sa.String(200), nullable=False, server_default=""),
        sa.Column("info", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        _ts("created_at", nullable=False, now=True),
    )
    op.create_table(
        "oauth_grants",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "user_id", UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column(
            "client_id", sa.String(64),
            sa.ForeignKey("oauth_clients.client_id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("scopes", sa.String(200), nullable=False, server_default=""),
        _ts("created_at", nullable=False, now=True),
        _ts("last_used_at"),
        _ts("revoked_at"),
    )
    op.create_index("ix_oauth_grants_user_id", "oauth_grants", ["user_id"])
    op.create_table(
        "oauth_requests",
        sa.Column("id_hash", sa.Text(), primary_key=True),
        sa.Column(
            "client_id", sa.String(64),
            sa.ForeignKey("oauth_clients.client_id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("params", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        _ts("expires_at", nullable=False),
        _ts("created_at", nullable=False, now=True),
    )
    op.create_table(
        "oauth_codes",
        sa.Column("code_hash", sa.Text(), primary_key=True),
        sa.Column(
            "grant_id", UUID(as_uuid=True),
            sa.ForeignKey("oauth_grants.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("client_id", sa.String(64), nullable=False),
        sa.Column("user_id", UUID(as_uuid=True), nullable=False),
        sa.Column("params", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        _ts("expires_at", nullable=False),
        _ts("used_at"),
    )
    op.create_table(
        "oauth_tokens",
        sa.Column("token_hash", sa.Text(), primary_key=True),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column(
            "grant_id", UUID(as_uuid=True),
            sa.ForeignKey("oauth_grants.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("client_id", sa.String(64), nullable=False),
        sa.Column("user_id", UUID(as_uuid=True), nullable=False),
        sa.Column("scopes", sa.String(200), nullable=False, server_default=""),
        sa.Column("resource", sa.String(300), nullable=True),
        _ts("expires_at", nullable=False),
        _ts("created_at", nullable=False, now=True),
        _ts("revoked_at"),
    )
    op.create_index("ix_oauth_tokens_grant_id", "oauth_tokens", ["grant_id"])


def downgrade() -> None:
    op.drop_index("ix_oauth_tokens_grant_id", table_name="oauth_tokens")
    op.drop_table("oauth_tokens")
    op.drop_table("oauth_codes")
    op.drop_table("oauth_requests")
    op.drop_index("ix_oauth_grants_user_id", table_name="oauth_grants")
    op.drop_table("oauth_grants")
    op.drop_table("oauth_clients")
