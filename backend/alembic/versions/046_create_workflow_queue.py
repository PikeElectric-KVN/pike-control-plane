"""create workflow_queue table

Revision ID: 046
Revises: 045
Create Date: 2026-04-28
"""
from alembic import op
import sqlalchemy as sa

revision = "046"
down_revision = "045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workflow_queue",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("table_id", sa.String(36), nullable=False),
        sa.Column("trigger_type", sa.String(50), nullable=False),
        sa.Column("record", sa.JSON, nullable=False),
        sa.Column("before_record", sa.JSON, nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("attempt", sa.Integer, nullable=False, server_default="0"),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("run_after", sa.DateTime, nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column("started_at", sa.DateTime, nullable=True),
        sa.Column("finished_at", sa.DateTime, nullable=True),
    )
    op.create_index("ix_workflow_queue_status", "workflow_queue", ["status"])
    op.create_index("ix_workflow_queue_table_id", "workflow_queue", ["table_id"])


def downgrade() -> None:
    op.drop_table("workflow_queue")
