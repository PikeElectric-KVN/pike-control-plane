"""add session_id to agent_chat_messages (per-conversation grouping)

Lets an agent chat hold multiple conversations: a fresh chat starts empty with
a new session_id, and past sessions can be listed and reloaded. Existing rows
keep session_id = NULL (one implicit legacy conversation).

Revision ID: 154
Revises: 153
Create Date: 2026-06-16
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "154"
down_revision = "153"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent: the column/index may already exist (e.g. a dev DB that ran an
    # earlier build of this migration, or one stamped back to 153). Guard each
    # DDL on the live schema so re-applying is a no-op instead of an error.
    bind = op.get_bind()
    insp = sa.inspect(bind)
    columns = {c["name"] for c in insp.get_columns("agent_chat_messages")}
    if "session_id" not in columns:
        op.add_column(
            "agent_chat_messages",
            sa.Column("session_id", sa.String(length=36), nullable=True),
        )
    indexes = {i["name"] for i in insp.get_indexes("agent_chat_messages")}
    if "ix_agent_chat_messages_session_id" not in indexes:
        op.create_index(
            "ix_agent_chat_messages_session_id",
            "agent_chat_messages",
            ["session_id"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    indexes = {i["name"] for i in insp.get_indexes("agent_chat_messages")}
    if "ix_agent_chat_messages_session_id" in indexes:
        op.drop_index("ix_agent_chat_messages_session_id", table_name="agent_chat_messages")
    columns = {c["name"] for c in insp.get_columns("agent_chat_messages")}
    if "session_id" in columns:
        op.drop_column("agent_chat_messages", "session_id")
