"""Add originating search query to user shortlists

Revision ID: i2c3d4e5f6a7
Revises: h1b2c3d4e5f6
Create Date: 2026-11-17
"""

from alembic import op
import sqlalchemy as sa


revision = "i2c3d4e5f6a7"
down_revision = "h1b2c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "user_shortlists",
        sa.Column("search_query", sa.String(length=500), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("user_shortlists", "search_query")
