"""create_ai_build_logs

Creates the ai_build_logs table.

Revision ID: 033
Revises: 032
Create Date: 2024-01-01 00:00:33

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect

revision: str = "033"
down_revision: Union[str, None] = "032"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(bind, name: str) -> bool:
    return sa_inspect(bind).has_table(name)


def upgrade() -> None:
    if _table_exists(op.get_bind(), "ai_build_logs"):
        return
    op.create_table(
        "ai_build_logs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "app_id",
            sa.String(36),
            sa.ForeignKey("apps.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("actor_id", sa.String(36), nullable=True),
        sa.Column("prompt", sa.Text, nullable=False),
        sa.Column("summary", sa.JSON, nullable=True),
        sa.Column("plan", sa.JSON, nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_ai_build_logs_app_id", "ai_build_logs", ["app_id"])


def downgrade() -> None:
    op.drop_index("ix_ai_build_logs_app_id", table_name="ai_build_logs")
    op.drop_table("ai_build_logs")
