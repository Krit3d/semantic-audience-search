"""Add real user name separately from login

Revision ID: k4e5f6a7b8c9
Revises: j3d4e5f6a7b8
Create Date: 2026-11-18
"""

from alembic import op
import sqlalchemy as sa


revision = "k4e5f6a7b8c9"
down_revision = "j3d4e5f6a7b8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("full_name", sa.String(length=100), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("users", "full_name")
