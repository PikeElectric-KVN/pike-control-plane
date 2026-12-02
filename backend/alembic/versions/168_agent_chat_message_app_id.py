"""agent_chat_messages: add app_id to scope system-agent sessions per app

Revision ID: 168
Revises: 167
Create Date: 2026-07-07
"""
from alembic import op
import sqlalchemy as sa

revision = "168"
down_revision = "167"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "agent_chat_messages",
        sa.Column("app_id", sa.String(36), sa.ForeignKey("apps.id", ondelete="SET NULL"), nullable=True, index=True),
    )


def downgrade() -> None:
    op.drop_column("agent_chat_messages", "app_id")
