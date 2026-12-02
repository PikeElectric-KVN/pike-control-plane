"""seed ai_builder.run_workflow + refresh App Builder prompt with dedupe / tool->workflow guidance

Two additions this migration carries:

1. New system tool `ai_builder.run_workflow` — lets user-defined agents fire an
   existing workflow by name during conversation, closing the gap that today
   leaves orphan workflows that nothing can trigger from inside the agent loop.

2. Refreshed App Builder system prompt — tells Claude how to react to the new
   server-side `warning: duplicate_name` payload that every create_* / add_*
   handler now returns when a same-name resource already exists, and documents
   the "wrap side-effects in a workflow, attach run_workflow to the agent"
   pattern.

Same upsert-all + relink pattern as 105.

Revision ID: 108
Revises: 107
Create Date: 2026-05-18
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "108"
down_revision = "107"
branch_labels = None
depends_on = None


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
    now = datetime.utcnow()

    for tool in SYSTEM_TOOLS:
        existing = conn.execute(
            sa.text("SELECT id FROM tools WHERE id = :id"),
            {"id": tool["id"]},
        ).fetchone()
        if existing:
            conn.execute(
                sa.text(
                    """
                    UPDATE tools
                       SET name = :name,
                           description = :description,
                           code = :code,
                           input_schema = CAST(:input_schema AS json),
                           is_system = TRUE,
                           app_id = NULL,
                           updated_at = :now
                     WHERE id = :id
                    """
                ),
                {
                    "id": tool["id"],
                    "name": tool["name"],
                    "description": tool["description"],
                    "code": tool["code"],
                    "input_schema": json.dumps(tool["input_schema"]),
                    "now": now,
                },
            )
        else:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO tools (
                        id, app_id, is_system, name, description, code,
                        input_schema, runtime_id, created_at, updated_at
                    )
                    VALUES (
                        :id, NULL, TRUE, :name, :description, :code,
                        CAST(:input_schema AS json), NULL, :now, :now
                    )
                    """
                ),
                {
                    "id": tool["id"],
                    "name": tool["name"],
                    "description": tool["description"],
                    "code": tool["code"],
                    "input_schema": json.dumps(tool["input_schema"]),
                    "now": now,
                },
            )

    conn.execute(
        sa.text(
            """
            UPDATE agents
               SET name = :name,
                   description = :description,
                   system_prompt = :system_prompt,
                   model = :model,
                   max_tokens = :max_tokens,
                   is_system = TRUE,
                   app_id = NULL,
                   updated_at = :now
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

    conn.execute(
        sa.text("DELETE FROM agent_tools WHERE agent_id = :aid"),
        {"aid": SYSTEM_APP_BUILDER_AGENT_ID},
    )
    for idx, tool in enumerate(SYSTEM_TOOLS):
        conn.execute(
            sa.text(
                """
                INSERT INTO agent_tools (agent_id, tool_id, sort_order)
                VALUES (:aid, :tid, :ord)
                """
            ),
            {"aid": SYSTEM_APP_BUILDER_AGENT_ID, "tid": tool["id"], "ord": idx},
        )


def downgrade() -> None:
    pass
