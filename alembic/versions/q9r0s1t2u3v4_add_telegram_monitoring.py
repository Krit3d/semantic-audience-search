"""Store actual Telegram delivery time for account monitoring

Revision ID: q9r0s1t2u3v4
Revises: p8q9r0s1t2u3
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "q9r0s1t2u3v4"
down_revision: str | Sequence[str] | None = "p8q9r0s1t2u3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "creator_messages",
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
    )
    # Historical rows use created_at through COALESCE in monitoring queries.
    # Avoid a large backfill and allow writes while PostgreSQL builds the index.
    with op.get_context().autocommit_block():
        op.execute(
            """
            CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_creator_messages_telegram_sender_sent
            ON creator_messages (sender_account_id, COALESCE(sent_at, created_at))
            WHERE channel_type = 'telegram' AND sender_type = 'user'
            """
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_creator_messages_telegram_sender_sent")
    op.drop_column("creator_messages", "sent_at")
