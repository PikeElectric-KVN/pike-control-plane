"""create org_integrations table

Revision ID: 075
Revises: 074
Create Date: 2026-05-14
"""
from alembic import op
import sqlalchemy as sa

revision = "075"
down_revision = "074"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "org_integrations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), sa.ForeignKey("orgs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("integration_type", sa.String(32), nullable=False),
        sa.Column("encrypted_value", sa.Text, nullable=False),
        sa.Column("metadata_json", sa.JSON, nullable=True),
        sa.Column("created_by_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("org_id", "integration_type", name="uq_org_integrations_org_type"),
        sa.CheckConstraint(
            "integration_type IN ('sendgrid')",
            name="ck_org_integrations_type",
        ),
    )
    op.create_index("ix_org_integrations_org_id", "org_integrations", ["org_id"])


def downgrade() -> None:
    op.drop_index("ix_org_integrations_org_id", table_name="org_integrations")
    op.drop_table("org_integrations")
