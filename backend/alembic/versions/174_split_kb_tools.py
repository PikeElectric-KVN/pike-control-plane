"""split the KB tool: seed ai_builder.list_knowledge_bases + require a KB name on search

`ai_builder.search_knowledge_base` used to search every KB in the app with an
optional name filter. The new flow is list-then-search: the new
`ai_builder.list_knowledge_bases` tool returns the searchable KBs, and
`search_knowledge_base` now requires `knowledge_base_name`. Re-seeds all
SYSTEM_TOOLS + refreshes the prompt + re-attaches tools — same pattern as 163.

Extra data step: every non-system agent that has the search tool attached also
gets the list tool, so existing Q&A agents can discover KB names under the new
required-name contract.

Revision ID: 174
Revises: 173
Create Date: 2026-07-30
"""
from __future__ import annotations

import json
from datetime import datetime

import sqlalchemy as sa
from alembic import op

revision = "174"
down_revision = "173"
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
        TOOL_ID_LIST_KNOWLEDGE_BASES,
        TOOL_ID_SEARCH_KNOWLEDGE_BASE,
    )

    conn = op.get_bind()
    now = _now()

    # Upsert every system tool (creates list_knowledge_bases; refreshes the
    # search tool's schema/description in place; others are no-ops).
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

    # Refresh the agent row (prompt unchanged, but keep the full upsert pattern).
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

    # Re-attach every system tool so list_knowledge_bases is wired to the agent.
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

    # User agents that could search the KB must also be able to list it, or the
    # now-required `knowledge_base_name` leaves them unable to discover names.
    conn.execute(
        sa.text(
            """
            INSERT INTO agent_tools (agent_id, tool_id, sort_order)
            SELECT at.agent_id, :list_tid, at.sort_order
              FROM agent_tools at
             WHERE at.tool_id = :search_tid
               AND at.agent_id != :aid
               AND NOT EXISTS (
                   SELECT 1 FROM agent_tools x
                    WHERE x.agent_id = at.agent_id AND x.tool_id = :list_tid
               )
            """
        ),
        {
            "list_tid": TOOL_ID_LIST_KNOWLEDGE_BASES,
            "search_tid": TOOL_ID_SEARCH_KNOWLEDGE_BASE,
            "aid": SYSTEM_APP_BUILDER_AGENT_ID,
        },
    )


def downgrade() -> None:
    conn = op.get_bind()
    tid = "00000000-0000-4000-8001-000000000045"  # ai_builder.list_knowledge_bases
    conn.execute(sa.text("DELETE FROM agent_tools WHERE tool_id = :id"), {"id": tid})
    conn.execute(sa.text("DELETE FROM tools WHERE id = :id"), {"id": tid})
