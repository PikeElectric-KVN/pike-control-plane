"""create_ai_chat_history

Creates the ai_chat_history table.

Revision ID: 034
Revises: 033
Create Date: 2024-01-01 00:00:34

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect

revision: str = "034"
down_revision: Union[str, None] = "033"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(bind, name: str) -> bool:
    return sa_inspect(bind).has_table(name)


def upgrade() -> None:
    if _table_exists(op.get_bind(), "ai_chat_history"):
        return
    op.create_table(
        "ai_chat_history",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "app_id",
            sa.String(36),
            sa.ForeignKey("apps.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.String(36),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_message", sa.Text, nullable=False),
        sa.Column("ai_response", sa.JSON, nullable=False),
        sa.Column("execution_result", sa.JSON, nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_ai_chat_history_app_id", "ai_chat_history", ["app_id"])
    op.create_index("ix_ai_chat_history_user_id", "ai_chat_history", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_ai_chat_history_user_id", table_name="ai_chat_history")
    op.drop_index("ix_ai_chat_history_app_id", table_name="ai_chat_history")
    op.drop_table("ai_chat_history")
