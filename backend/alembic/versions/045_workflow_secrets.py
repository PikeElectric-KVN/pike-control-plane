"""create workflow_secrets table

Revision ID: 045
Revises: 044
Create Date: 2026-04-27
"""
from alembic import op
import sqlalchemy as sa

revision = "045"
down_revision = "044"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workflow_secrets",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("app_id", sa.String(36), sa.ForeignKey("apps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column("encrypted_value", sa.Text, nullable=False),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("app_id", "name", name="uq_workflow_secrets_app_name"),
    )
    op.create_index("ix_workflow_secrets_app_id", "workflow_secrets", ["app_id"])


def downgrade() -> None:
    op.drop_table("workflow_secrets")
