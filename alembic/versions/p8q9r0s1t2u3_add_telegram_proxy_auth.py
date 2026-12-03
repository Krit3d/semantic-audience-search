"""Add Telegram proxy assignments and persistent authorization state

Revision ID: p8q9r0s1t2u3
Revises: n7o8p9q0r1s2
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "p8q9r0s1t2u3"
down_revision: str | Sequence[str] | None = "n7o8p9q0r1s2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "telegram_proxy_endpoints",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("url_ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("url_nonce", sa.LargeBinary(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("region", sa.String(length=64), nullable=True),
        sa.Column("enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("fingerprint"),
    )
    op.add_column("sender_accounts", sa.Column("telegram_proxy_id", sa.BigInteger(), nullable=True))
    op.add_column("sender_accounts", sa.Column("auth_phone_code_hash_ciphertext", sa.LargeBinary(), nullable=True))
    op.add_column("sender_accounts", sa.Column("auth_phone_code_hash_nonce", sa.LargeBinary(), nullable=True))
    op.add_column("sender_accounts", sa.Column("auth_code_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("sender_accounts", sa.Column("auth_retry_at", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(
        "fk_sender_accounts_telegram_proxy_id",
        "sender_accounts",
        "telegram_proxy_endpoints",
        ["telegram_proxy_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "uq_sender_accounts_telegram_proxy_id",
        "sender_accounts",
        ["telegram_proxy_id"],
        unique=True,
    )
    op.create_index(
        "ix_sender_accounts_telegram_auth_queue",
        "sender_accounts",
        ["user_id", "status"],
        unique=False,
        postgresql_where=sa.text("platform = 'telegram' AND deleted_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_sender_accounts_telegram_auth_queue", table_name="sender_accounts")
    op.drop_index("uq_sender_accounts_telegram_proxy_id", table_name="sender_accounts")
    op.drop_constraint("fk_sender_accounts_telegram_proxy_id", "sender_accounts", type_="foreignkey")
    op.drop_column("sender_accounts", "auth_retry_at")
    op.drop_column("sender_accounts", "auth_code_expires_at")
    op.drop_column("sender_accounts", "auth_phone_code_hash_nonce")
    op.drop_column("sender_accounts", "auth_phone_code_hash_ciphertext")
    op.drop_column("sender_accounts", "telegram_proxy_id")
    op.drop_table("telegram_proxy_endpoints")
