"""add session_id + token columns to ai_chat_history

Brings the app-level AI Chat to parity with the agent chat: a fresh chat starts
empty with a new session_id, and past sessions can be listed and reloaded.
Existing rows keep session_id = NULL (one implicit legacy conversation). Also
records per-turn token usage (input/output) and the max_tokens cap so the chat
UI can render a live token counter.

Revision ID: 155
Revises: 154
Create Date: 2026-06-23
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "155"
down_revision = "154"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent: a column/index may already exist (e.g. a dev DB that ran an
    # earlier build of this migration, or one stamped back to 154). Guard each
    # DDL on the live schema so re-applying is a no-op instead of an error.
    bind = op.get_bind()
    insp = sa.inspect(bind)
    columns = {c["name"] for c in insp.get_columns("ai_chat_history")}
    if "session_id" not in columns:
        op.add_column(
            "ai_chat_history",
            sa.Column("session_id", sa.String(length=36), nullable=True),
        )
    if "input_tokens" not in columns:
        op.add_column(
            "ai_chat_history",
            sa.Column("input_tokens", sa.Integer(), nullable=True),
        )
    if "output_tokens" not in columns:
        op.add_column(
            "ai_chat_history",
            sa.Column("output_tokens", sa.Integer(), nullable=True),
        )
    if "max_tokens" not in columns:
        op.add_column(
            "ai_chat_history",
            sa.Column("max_tokens", sa.Integer(), nullable=True),
        )
    indexes = {i["name"] for i in insp.get_indexes("ai_chat_history")}
    if "ix_ai_chat_history_session_id" not in indexes:
        op.create_index(
            "ix_ai_chat_history_session_id",
            "ai_chat_history",
            ["session_id"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    indexes = {i["name"] for i in insp.get_indexes("ai_chat_history")}
    if "ix_ai_chat_history_session_id" in indexes:
        op.drop_index("ix_ai_chat_history_session_id", table_name="ai_chat_history")
    columns = {c["name"] for c in insp.get_columns("ai_chat_history")}
    for col in ("max_tokens", "output_tokens", "input_tokens", "session_id"):
        if col in columns:
            op.drop_column("ai_chat_history", col)
