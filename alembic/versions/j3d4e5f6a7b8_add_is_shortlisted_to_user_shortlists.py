"""Add persistent shortlist selection flag

Revision ID: j3d4e5f6a7b8
Revises: i2c3d4e5f6a7
Create Date: 2026-11-18
"""

from alembic import op
import sqlalchemy as sa


revision = "j3d4e5f6a7b8"
down_revision = "i2c3d4e5f6a7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "user_shortlists",
        sa.Column("is_shortlisted", sa.Boolean(), nullable=False, server_default=sa.true()),
    )


def downgrade() -> None:
    op.drop_column("user_shortlists", "is_shortlisted")
