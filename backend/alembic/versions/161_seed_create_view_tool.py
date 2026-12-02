"""seed create_view system tool + refresh create_rule (view_name)

Adds the ai_builder.create_view tool (create a saved SQL View) and refreshes
ai_builder.create_rule (now accepts `view_name` to back a rule with a view).
Re-seeds all SYSTEM_TOOLS + refreshes the App Builder prompt + re-attaches
tools — same pattern as 159.

Revision ID: 161
Revises: 160
Create Date: 2026-06-25
"""
from __future__ import annotations

import json
from datetime import datetime

import sqlalchemy as sa
from alembic import op

revision = "161"
down_revision = "160"
branch_labels = None
depends_on = None


def _now() -> datetime:
    return datetime.utcnow()


def upgrade() -> None:
    from app.system_tools.builder_tool_seeds import (
        SYSTEM_APP_BUILDER_AGENT_DESCRIPTION,
        SYSTEM_APP_BUILDER_AGENT_ID,
        SYSTEM_APP_BUILDER_AGENT_MAX_TOKENS,
        SYSTEM_APP_BUILDER_AGENT_MODEL,
        SYSTEM_APP_BUILDER_AGENT_NAME,
        SYSTEM_APP_BUILDER_AGENT_SYSTEM_PROMPT,
        SYSTEM_TOOLS,
    )

    conn = op.get_bind()
    now = _now()

    # Upsert every system tool (creates create_view + updates create_rule;
    # others are no-ops).
    for tool in SYSTEM_TOOLS:
        existing = conn.execute(
            sa.text("SELECT id FROM tools WHERE id = :id"), {"id": tool["id"]}
        ).fetchone()
        if existing:
            conn.execute(
                sa.text(
                    """
                    UPDATE tools
                       SET name = :name, description = :description, code = :code,
                           input_schema = CAST(:input_schema AS json),
                           is_system = TRUE, app_id = NULL, updated_at = :now
                     WHERE id = :id
                    """
                ),
                {
                    "id": tool["id"], "name": tool["name"], "description": tool["description"],
                    "code": tool["code"], "input_schema": json.dumps(tool["input_schema"]), "now": now,
                },
            )
        else:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO tools (
                        id, app_id, is_system, name, description, code,
                        input_schema, created_at, updated_at
                    ) VALUES (
                        :id, NULL, TRUE, :name, :description, :code,
                        CAST(:input_schema AS json), :now, :now
                    )
                    """
                ),
                {
                    "id": tool["id"], "name": tool["name"], "description": tool["description"],
                    "code": tool["code"], "input_schema": json.dumps(tool["input_schema"]), "now": now,
                },
            )

    # Refresh the agent prompt (unchanged content; keeps it in lock-step).
    conn.execute(
        sa.text(
            """
            UPDATE agents
               SET name = :name, description = :description, system_prompt = :system_prompt,
                   model = :model, max_tokens = :max_tokens, is_system = TRUE,
                   app_id = NULL, updated_at = :now
             WHERE id = :id
            """
        ),
        {
            "id": SYSTEM_APP_BUILDER_AGENT_ID,
            "name": SYSTEM_APP_BUILDER_AGENT_NAME,
            "description": SYSTEM_APP_BUILDER_AGENT_DESCRIPTION,
            "system_prompt": SYSTEM_APP_BUILDER_AGENT_SYSTEM_PROMPT,
            "model": SYSTEM_APP_BUILDER_AGENT_MODEL,
            "max_tokens": SYSTEM_APP_BUILDER_AGENT_MAX_TOKENS,
            "now": now,
        },
    )

    # Re-attach every system tool so create_view is wired to the agent.
    conn.execute(
        sa.text("DELETE FROM agent_tools WHERE agent_id = :aid"),
        {"aid": SYSTEM_APP_BUILDER_AGENT_ID},
    )
    for idx, tool in enumerate(SYSTEM_TOOLS):
        conn.execute(
            sa.text(
                "INSERT INTO agent_tools (agent_id, tool_id, sort_order) VALUES (:aid, :tid, :ord)"
            ),
            {"aid": SYSTEM_APP_BUILDER_AGENT_ID, "tid": tool["id"], "ord": idx},
        )


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text("DELETE FROM agent_tools WHERE tool_id = :id"),
        {"id": "00000000-0000-4000-8001-000000000042"},
    )
    conn.execute(
        sa.text("DELETE FROM tools WHERE id = :id"),
        {"id": "00000000-0000-4000-8001-000000000042"},
    )
