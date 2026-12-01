"""Add per-user dialog overrides and persistent outreach jobs

Revision ID: m6n7o8p9q0r1
Revises: l5f6a7b8c9d0
Create Date: 2026-11-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "m6n7o8p9q0r1"
down_revision: str | Sequence[str] | None = "l5f6a7b8c9d0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("dialogs_monthly_limit_override", sa.Integer(), nullable=True))
    op.create_table(
        "auto_outreach_jobs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("brand_id", sa.BigInteger(), nullable=False),
        sa.Column("deal_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("message_keys", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("status", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column("position", sa.Integer(), server_default="0", nullable=False),
        sa.Column("total_count", sa.Integer(), nullable=False),
        sa.Column("queued_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("skipped_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("failed_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('pending', 'running', 'completed', 'failed')", name="ck_auto_outreach_jobs_status"),
        sa.ForeignKeyConstraint(["brand_id"], ["brands.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_auto_outreach_jobs_status_created", "auto_outreach_jobs", ["status", "created_at"])
    op.create_index("ix_auto_outreach_jobs_user_created", "auto_outreach_jobs", ["user_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_auto_outreach_jobs_user_created", table_name="auto_outreach_jobs")
    op.drop_index("ix_auto_outreach_jobs_status_created", table_name="auto_outreach_jobs")
    op.drop_table("auto_outreach_jobs")
    op.drop_column("users", "dialogs_monthly_limit_override")
