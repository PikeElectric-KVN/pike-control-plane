"""Add agent_chat_messages.visibility for app-level (shared) App Builder history.

The App Builder is a single fixed-UUID system agent, but its chat history was
keyed per user — so the record of how an app was built was scattered across
individual accounts and vanished when someone left the team. Reads now return
everyone's `shared` rows for the App Builder.

Existing rows were written under the expectation that they were private, so the
column's server_default backfills them all to 'private': they stay visible only
to their original author. Only messages written after this migration are
'shared'. No data migration.

The composite index backs the new shared read, which no longer narrows by the
(individually indexed) user_id column.
"""
import sqlalchemy as sa
from alembic import op

revision = "180"
down_revision = "179"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "agent_chat_messages",
        sa.Column("visibility", sa.String(16), nullable=False, server_default="private"),
    )
    op.create_index(
        "ix_agent_chat_shared_lookup",
        "agent_chat_messages",
        ["agent_id", "app_id", "session_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_agent_chat_shared_lookup", table_name="agent_chat_messages")
    op.drop_column("agent_chat_messages", "visibility")
