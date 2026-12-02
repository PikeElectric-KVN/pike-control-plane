"""create agent_chat_messages

Revision ID: 065
Revises: 064
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "065"
down_revision: Union[str, None] = "064"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "agent_chat_messages",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("agent_id", sa.String(36), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("content", sa.Text, nullable=False, server_default=""),
        sa.Column("tool_calls", sa.JSON, nullable=True),
        sa.Column("input_tokens", sa.Integer, nullable=True),
        sa.Column("output_tokens", sa.Integer, nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False),
    )
    op.create_index("ix_agent_chat_messages_agent_id", "agent_chat_messages", ["agent_id"])
    op.create_index("ix_agent_chat_messages_user_id", "agent_chat_messages", ["user_id"])
    op.create_index("ix_agent_chat_messages_created_at", "agent_chat_messages", ["created_at"])
    # Composite index for the typical "load this user's chat with this agent" query
    op.create_index(
        "ix_agent_chat_messages_agent_user_time",
        "agent_chat_messages",
        ["agent_id", "user_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_agent_chat_messages_agent_user_time", table_name="agent_chat_messages")
    op.drop_index("ix_agent_chat_messages_created_at", table_name="agent_chat_messages")
    op.drop_index("ix_agent_chat_messages_user_id", table_name="agent_chat_messages")
    op.drop_index("ix_agent_chat_messages_agent_id", table_name="agent_chat_messages")
    op.drop_table("agent_chat_messages")
