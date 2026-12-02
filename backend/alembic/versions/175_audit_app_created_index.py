"""add composite index audit_events(app_id, created_at)

Revision ID: 175
Revises: 174
Create Date: 2026-07-13

"""
from alembic import op

revision = "175"
down_revision = "174"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_audit_events_app_created",
        "audit_events",
        ["app_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_audit_events_app_created", table_name="audit_events")
