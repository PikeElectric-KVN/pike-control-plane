"""add_missing_workflow_columns

Adds description, table_id, and cron_expression to the workflows table.
These columns exist in the Workflow ORM model but were omitted from the
original 007_create_workflows migration.

Revision ID: 026
Revises: 025
Create Date: 2024-01-01 00:00:26

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "026"
down_revision: Union[str, None] = "025"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("workflows", sa.Column("description", sa.Text, nullable=True))
    op.add_column("workflows", sa.Column("table_id", sa.String(36), nullable=True))
    op.add_column("workflows", sa.Column("cron_expression", sa.String(100), nullable=True))

    # Add FK constraint for table_id → tables.id
    op.create_foreign_key(
        "fk_workflows_table_id",
        "workflows", "tables",
        ["table_id"], ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_workflows_table_id", "workflows", ["table_id"])


def downgrade() -> None:
    op.drop_index("ix_workflows_table_id", table_name="workflows")
    op.drop_constraint("fk_workflows_table_id", "workflows", type_="foreignkey")
    op.drop_column("workflows", "cron_expression")
    op.drop_column("workflows", "table_id")
    op.drop_column("workflows", "description")
