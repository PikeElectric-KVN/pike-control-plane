"""seed the ai_builder.search_knowledge_base system tool

Upserts every system tool row from builder_tool_seeds (idempotent), which adds
the new `ai_builder.search_knowledge_base` tool. Unlike the App Builder refresh
migrations, this does NOT touch agent_tools — the search tool is attached to
Q&A / support agents on demand (via create_agent tool_names or the agent-tools
UI), not auto-wired to the App Builder agent.

Revision ID: 139
Revises: 138
Create Date: 2026-06-01
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "139"
down_revision = "138"
branch_labels = None
depends_on = None


def upgrade() -> None:
    from app.system_tools.builder_tool_seeds import SYSTEM_TOOLS

    conn = op.get_bind()
    now = datetime.utcnow()
    for tool in SYSTEM_TOOLS:
        existing = conn.execute(
            sa.text("SELECT id FROM tools WHERE id = :id"), {"id": tool["id"]}
        ).fetchone()
        params = {
            "id": tool["id"],
            "name": tool["name"],
            "description": tool["description"],
            "code": tool["code"],
            "input_schema": json.dumps(tool["input_schema"]),
            "now": now,
        }
        if existing:
            conn.execute(
                sa.text(
                    "UPDATE tools SET name=:name, description=:description, code=:code, "
                    "input_schema=CAST(:input_schema AS json), is_system=TRUE, app_id=NULL, "
                    "updated_at=:now WHERE id=:id"
                ),
                params,
            )
        else:
            conn.execute(
                sa.text(
                    "INSERT INTO tools (id, app_id, is_system, name, description, code, "
                    "input_schema, runtime_id, created_at, updated_at) VALUES "
                    "(:id, NULL, TRUE, :name, :description, :code, CAST(:input_schema AS json), "
                    "NULL, :now, :now)"
                ),
                params,
            )


def downgrade() -> None:
    op.get_bind().execute(
        sa.text("DELETE FROM tools WHERE name = 'ai_builder.search_knowledge_base'")
    )
