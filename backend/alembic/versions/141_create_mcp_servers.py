"""create mcp_servers + agent_mcp_servers

Per-app remote MCP server configs (used via Anthropic's MCP connector) and the
agent↔server allow-list. Auth tokens are NOT stored here — `secret_name`
references a per-app WorkflowSecret resolved at run time.

Revision ID: 141
Revises: 140
Create Date: 2026-06-01
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "141"
down_revision = "140"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "mcp_servers",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("app_id", sa.String(36), sa.ForeignKey("apps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("url", sa.String(2048), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("secret_name", sa.String(255), nullable=True),
        sa.Column("allowed_tools", sa.JSON(), nullable=True),
        sa.Column("created_by_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_mcp_servers_app_id", "mcp_servers", ["app_id"])

    op.create_table(
        "agent_mcp_servers",
        sa.Column("agent_id", sa.String(36), sa.ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("mcp_server_id", sa.String(36), sa.ForeignKey("mcp_servers.id", ondelete="CASCADE"), primary_key=True),
    )


def downgrade() -> None:
    op.drop_table("agent_mcp_servers")
    op.drop_index("ix_mcp_servers_app_id", table_name="mcp_servers")
    op.drop_table("mcp_servers")
