"""create_workflow_runs

Revision ID: 013
Revises: 012
Create Date: 2024-01-01 00:00:13

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "013"
down_revision: Union[str, None] = "012"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "workflow_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("workflow_id", sa.String(36), sa.ForeignKey("workflows.id", ondelete="CASCADE"), nullable=False),
        sa.Column("triggered_at", sa.DateTime, nullable=False),
        sa.Column("trigger_type", sa.String(50), nullable=False),
        sa.Column("record_id", sa.String(36), nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("steps_total", sa.Integer, nullable=False, default=0),
        sa.Column("steps_succeeded", sa.Integer, nullable=False, default=0),
        sa.Column("error", sa.Text, nullable=True),
    )
    op.create_index("ix_workflow_runs_workflow_id", "workflow_runs", ["workflow_id"])
    op.create_index("ix_workflow_runs_triggered_at", "workflow_runs", ["triggered_at"])


def downgrade() -> None:
    op.drop_table("workflow_runs")
