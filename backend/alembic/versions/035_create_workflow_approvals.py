"""create_workflow_approvals

Creates the workflow_approvals table for human-in-the-loop workflow steps.

Revision ID: 035
Revises: 034
Create Date: 2024-01-01 00:00:35

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect

revision: str = "035"
down_revision: Union[str, None] = "034"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(bind, name: str) -> bool:
    return sa_inspect(bind).has_table(name)


def upgrade() -> None:
    if _table_exists(op.get_bind(), "workflow_approvals"):
        return
    op.create_table(
        "workflow_approvals",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "workflow_id",
            sa.String(36),
            sa.ForeignKey("workflows.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "run_id",
            sa.String(36),
            sa.ForeignKey("workflow_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("step_id", sa.String(36), nullable=False),
        sa.Column("app_id", sa.String(36), nullable=True),
        sa.Column("record_id", sa.String(36), nullable=True),
        sa.Column("record_snapshot", sa.JSON, nullable=True),
        sa.Column("context_snapshot", sa.JSON, nullable=True),
        sa.Column("remaining_step_ids", sa.JSON, nullable=True),
        sa.Column("approver_user_id", sa.String(36), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("decision_note", sa.Text, nullable=True),
        sa.Column("decided_by", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column("decided_at", sa.DateTime, nullable=True),
    )
    op.create_index("ix_workflow_approvals_workflow_id", "workflow_approvals", ["workflow_id"])
    op.create_index("ix_workflow_approvals_run_id", "workflow_approvals", ["run_id"])
    op.create_index("ix_workflow_approvals_app_id", "workflow_approvals", ["app_id"])


def downgrade() -> None:
    op.drop_index("ix_workflow_approvals_app_id", table_name="workflow_approvals")
    op.drop_index("ix_workflow_approvals_run_id", table_name="workflow_approvals")
    op.drop_index("ix_workflow_approvals_workflow_id", table_name="workflow_approvals")
    op.drop_table("workflow_approvals")
