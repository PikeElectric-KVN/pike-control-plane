"""seed App Builder system tools for saved views (kanban/calendar/etc) and extra workflow triggers

Adds two new tools to the App Builder agent and re-attaches the full set.
Also flips trigger_type 'schedule' → 'scheduled' on the create_workflow tool
input schema to match the value the codebase actually uses (scheduler.py
queries for `trigger_type == 'scheduled'`).

Revision ID: 080
Revises: 079
Create Date: 2026-05-14
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "080"
down_revision = "079"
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

    # Upsert every tool — picks up the new rows AND refreshes the
    # create_workflow enum (schedule → scheduled).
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

    # Refresh agent meta (system prompt mentions the new tools)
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

    # Re-attach every system tool to the App Builder agent (covers the 2 new ones)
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
    new_ids = [
        "00000000-0000-4000-8001-00000000000b",  # create_saved_view
        "00000000-0000-4000-8001-00000000000c",  # add_workflow_trigger
    ]
    conn = op.get_bind()
    for tid in new_ids:
        conn.execute(sa.text("DELETE FROM tools WHERE id = :id"), {"id": tid})
