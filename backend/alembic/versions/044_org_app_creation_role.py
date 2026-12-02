"""add app_creation_role to orgs

Revision ID: 044
Revises: 043
Create Date: 2026-04-27
"""
from alembic import op
import sqlalchemy as sa

revision = "044"
down_revision = "043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "orgs",
        sa.Column("app_creation_role", sa.String(50), nullable=False, server_default="admin"),
    )


def downgrade() -> None:
    op.drop_column("orgs", "app_creation_role")
