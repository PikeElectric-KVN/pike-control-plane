"""refresh widget row_height guidance for the exact-height presets

`row_height: 'short' | 'tall'` used to render as a MIN-height, which meant the
control could only ever make a widget taller: "Short" on a long table did
nothing, and on a short one it opened dead space under the content. The
renderer now gives the card that exact height and scrolls its body, so the
presets shrink as readily as they grow.

The seeded `add_page_widget` / `add_page_widgets` schemas describe the old
behaviour and told the agent to reach for these presets only to let a widget
"grow into" the page. Tool text lives in the `tools` table, so editing
builder_tool_seeds.py alone never reaches an already-seeded database.

Following 199-201: upserts EVERY row of SYSTEM_TOOLS, refreshes the App Builder
agent and relinks agent_tools. Idempotent, safe to re-run. No schema changes.

Revision ID: 202
Revises: 201
Create Date: 2026-09-28
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "202"
down_revision = "201"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Late import — keeps Alembic env.py from importing app code at config time.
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
        params = {
            "id": tool["id"],
            "name": tool["name"],
            "description": tool["description"],
            "code": tool["code"],
            "input_schema": json.dumps(tool["input_schema"]),
            "now": now,
        }
        existing = conn.execute(
            sa.text("SELECT id FROM tools WHERE id = :id"), {"id": tool["id"]},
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
                params,
            )
        else:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO tools (
                        id, app_id, is_system, name, description, code,
                        input_schema, created_at, updated_at
                    )
                    VALUES (
                        :id, NULL, TRUE, :name, :description, :code,
                        CAST(:input_schema AS json), :now, :now
                    )
                    """
                ),
                params,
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
    # Seed text only — nothing here to undo, and the previous wording isn't
    # stored anywhere to restore. No layout data changes either way: the
    # meaning of a saved `row_height` is decided by the renderer, not the row.
    pass
