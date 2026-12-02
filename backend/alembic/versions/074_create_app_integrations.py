"""create app_integrations table

Revision ID: 074
Revises: 073
Create Date: 2026-05-14
"""
from alembic import op
import sqlalchemy as sa

revision = "074"
down_revision = "073"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "app_integrations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("app_id", sa.String(36), sa.ForeignKey("apps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("integration_type", sa.String(32), nullable=False),
        sa.Column("encrypted_value", sa.Text, nullable=False),
        sa.Column("metadata_json", sa.JSON, nullable=True),
        sa.Column("created_by_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("app_id", "integration_type", name="uq_app_integrations_app_type"),
        sa.CheckConstraint(
            "integration_type IN ('sendgrid', 'anthropic')",
            name="ck_app_integrations_type",
        ),
    )
    op.create_index("ix_app_integrations_app_id", "app_integrations", ["app_id"])


def downgrade() -> None:
    op.drop_index("ix_app_integrations_app_id", table_name="app_integrations")
    op.drop_table("app_integrations")
