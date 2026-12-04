"""Add admin proxy registry and bulk session authorization

Revision ID: s1t2u3v4w5x6
Revises: r0s1t2u3v4w5
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "s1t2u3v4w5x6"
down_revision: str | Sequence[str] | None = "r0s1t2u3v4w5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "admin_telegram_proxies",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("url_ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("url_nonce", sa.LargeBinary(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("display", sa.String(length=255), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("last_check_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("fingerprint"),
    )
    op.add_column("admin_telegram_sessions", sa.Column("telegram_proxy_id", sa.BigInteger(), nullable=True))
    op.add_column("admin_telegram_sessions", sa.Column("auth_status", sa.String(length=30), server_default="ok", nullable=False))
    op.add_column("admin_telegram_sessions", sa.Column("auth_phone_code_hash_ciphertext", sa.LargeBinary(), nullable=True))
    op.add_column("admin_telegram_sessions", sa.Column("auth_phone_code_hash_nonce", sa.LargeBinary(), nullable=True))
    op.add_column("admin_telegram_sessions", sa.Column("auth_code_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("admin_telegram_sessions", sa.Column("auth_retry_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("admin_telegram_sessions", sa.Column("last_auth_error", sa.String(length=100), nullable=True))
    op.create_foreign_key(
        "fk_admin_sessions_telegram_proxy_id",
        "admin_telegram_sessions",
        "admin_telegram_proxies",
        ["telegram_proxy_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("uq_admin_sessions_telegram_proxy_id", "admin_telegram_sessions", ["telegram_proxy_id"], unique=True)


def downgrade() -> None:
    op.drop_index("uq_admin_sessions_telegram_proxy_id", table_name="admin_telegram_sessions")
    op.drop_constraint("fk_admin_sessions_telegram_proxy_id", "admin_telegram_sessions", type_="foreignkey")
    for name in ("last_auth_error", "auth_retry_at", "auth_code_expires_at", "auth_phone_code_hash_nonce", "auth_phone_code_hash_ciphertext", "auth_status", "telegram_proxy_id"):
        op.drop_column("admin_telegram_sessions", name)
    op.drop_table("admin_telegram_proxies")
