"""Add independent admin Telegram session pool

Revision ID: r0s1t2u3v4w5
Revises: q9r0s1t2u3v4
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "r0s1t2u3v4w5"
down_revision: str | Sequence[str] | None = "q9r0s1t2u3v4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "admin_telegram_sessions",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("alias", sa.String(length=100), nullable=False),
        sa.Column("storage_name", sa.String(length=255), nullable=False),
        sa.Column("phone_ciphertext", sa.LargeBinary(), nullable=True),
        sa.Column("phone_nonce", sa.LargeBinary(), nullable=True),
        sa.Column("phone_prefix", sa.String(length=8), nullable=True),
        sa.Column("phone_last4", sa.String(length=4), nullable=True),
        sa.Column("phone_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("session_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("proxy_ciphertext", sa.LargeBinary(), nullable=True),
        sa.Column("proxy_nonce", sa.LargeBinary(), nullable=True),
        sa.Column("proxy_display", sa.String(length=255), nullable=True),
        sa.Column("location", sa.String(length=30), server_default="pool", nullable=False),
        sa.Column("status", sa.String(length=30), server_default="available", nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("restart_required", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(length=100), nullable=True),
        sa.Column("processed_total", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("validations_total", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.CheckConstraint("location IN ('pool', 'contact', 'crawler', 'parser')", name="ck_admin_telegram_sessions_location"),
        sa.CheckConstraint("status IN ('available', 'assigned', 'paused', 'maintenance', 'error')", name="ck_admin_telegram_sessions_status"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("phone_fingerprint"),
        sa.UniqueConstraint("session_fingerprint"),
        sa.UniqueConstraint("location", "storage_name", name="uq_admin_telegram_sessions_storage"),
    )
    op.create_index("ix_admin_telegram_sessions_location_status", "admin_telegram_sessions", ["location", "status"])
    op.create_index("ix_admin_telegram_sessions_heartbeat", "admin_telegram_sessions", ["last_heartbeat_at"])

    op.create_table(
        "admin_telegram_session_operations",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("idempotency_key", sa.String(length=100), nullable=False),
        sa.Column("session_id", sa.BigInteger(), nullable=False),
        sa.Column("type", sa.String(length=30), nullable=False),
        sa.Column("destination", sa.String(length=30), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="running", nullable=False),
        sa.Column("error_code", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["session_id"], ["admin_telegram_sessions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
    )
    op.create_index(
        "ix_admin_session_operations_session",
        "admin_telegram_session_operations",
        ["session_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_admin_session_operations_session", table_name="admin_telegram_session_operations")
    op.drop_table("admin_telegram_session_operations")
    op.drop_index("ix_admin_telegram_sessions_heartbeat", table_name="admin_telegram_sessions")
    op.drop_index("ix_admin_telegram_sessions_location_status", table_name="admin_telegram_sessions")
    op.drop_table("admin_telegram_sessions")
