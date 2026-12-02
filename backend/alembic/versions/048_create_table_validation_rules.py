"""create table_validation_rules

Revision ID: 048
Revises: 047
Create Date: 2024-01-01 00:00:48

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "048"
down_revision: Union[str, None] = "047"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "table_validation_rules",
        sa.Column("id", sa.String, primary_key=True),
        sa.Column("table_id", sa.String, sa.ForeignKey("tables.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("field_name", sa.String, nullable=True),
        sa.Column("trigger", sa.String, nullable=False, server_default="all"),
        sa.Column("rule_type", sa.String, nullable=False),
        sa.Column("rule_config", sa.JSON, nullable=True),
        sa.Column("error_message", sa.Text, nullable=False),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default="1"),
    )


def downgrade() -> None:
    op.drop_table("table_validation_rules")
