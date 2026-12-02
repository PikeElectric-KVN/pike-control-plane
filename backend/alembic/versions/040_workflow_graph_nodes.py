"""workflow_graph_nodes

Replace linear step_order/condition workflow steps with graph-based nodes.

Revision ID: 040
Revises: 039
Create Date: 2026-04-17
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "040"
down_revision: Union[str, None] = "039"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Add flow_graph column to workflows
    op.add_column("workflows", sa.Column("flow_graph", sa.JSON(), nullable=True))

    # Add new graph fields to workflow_steps
    op.add_column("workflow_steps", sa.Column("node_type", sa.String(50), nullable=False, server_default="action"))
    op.add_column("workflow_steps", sa.Column("label", sa.String(255), nullable=True))
    op.add_column("workflow_steps", sa.Column("next_step_id", sa.String(36), nullable=True))
    op.add_column("workflow_steps", sa.Column("branches", sa.JSON(), nullable=True))
    op.add_column("workflow_steps", sa.Column("loop_config", sa.JSON(), nullable=True))
    op.add_column("workflow_steps", sa.Column("position_x", sa.Float(), nullable=False, server_default="0"))
    op.add_column("workflow_steps", sa.Column("position_y", sa.Float(), nullable=False, server_default="0"))

    # Make action_type nullable (trigger/end nodes don't have an action_type)
    op.alter_column("workflow_steps", "action_type", nullable=True)

    # Drop old linear-model columns
    op.drop_column("workflow_steps", "step_order")
    op.drop_column("workflow_steps", "condition")


def downgrade() -> None:
    op.add_column("workflow_steps", sa.Column("step_order", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("workflow_steps", sa.Column("condition", sa.JSON(), nullable=True))
    op.alter_column("workflow_steps", "action_type", nullable=False, server_default="send_email")
    op.drop_column("workflow_steps", "node_type")
    op.drop_column("workflow_steps", "label")
    op.drop_column("workflow_steps", "next_step_id")
    op.drop_column("workflow_steps", "branches")
    op.drop_column("workflow_steps", "loop_config")
    op.drop_column("workflow_steps", "position_x")
    op.drop_column("workflow_steps", "position_y")
    op.drop_column("workflows", "flow_graph")
