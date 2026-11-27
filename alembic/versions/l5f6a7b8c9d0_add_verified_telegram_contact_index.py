"""Add index for verified Telegram contact lookups

Revision ID: l5f6a7b8c9d0
Revises: k4e5f6a7b8c9
Create Date: 2026-11-25

The verified contacts remain inside accounts.raw_metadata. No column or data
backfill is required; this index supports JSONB containment by username or id.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "l5f6a7b8c9d0"
down_revision: str | Sequence[str] | None = "k4e5f6a7b8c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_accounts_verified_telegram_contacts_gin "
        "ON accounts USING gin ("
        "(raw_metadata #> '{telegram_verified_contacts,contacts}') jsonb_path_ops"
        ")"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_accounts_verified_telegram_contacts_gin")
