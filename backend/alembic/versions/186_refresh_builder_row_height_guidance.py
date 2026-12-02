"""re-seed the App Builder agent + system tools: row_height guidance

`add_dashboard_widget`'s `row_height` parameter told the model to "use 'short'
on a row of KPI tiles for a compact strip". It is the opposite of compact: a
`count` tile sizes to its content, so the 320px floor `short` resolves to left
~130px of empty space under every number on every AI-built page.

The renderer now ignores row-height presets on the self-sized widget types
(count, stat_group, text, rich_text, progress, divider, spacer, image), which
repairs pages that already exist. This migration stops the model asking for it
again — tool text lives in the `tools` table and the agent's `system_prompt`
column, so the seed edit alone never reaches a database that was already
seeded.

Content-only, no schema change, safe to re-run.

Revision ID: 186
Revises: 185
Create Date: 2026-09-21
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "186"
down_revision = "185"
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

    # Upsert every tool rather than just the one that changed: the seeds are
    # the source of truth, and a targeted UPDATE drifts the moment another
    # tool's text changes.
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
            sa.text("SELECT id FROM tools WHERE id = :id"), {"id": tool["id"]}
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

    # The page-composition recipe lives in the agent's system prompt, so the
    # tool refresh above is not enough on its own.
    agent = {
        "id": SYSTEM_APP_BUILDER_AGENT_ID,
        "name": SYSTEM_APP_BUILDER_AGENT_NAME,
        "description": SYSTEM_APP_BUILDER_AGENT_DESCRIPTION,
        "system_prompt": SYSTEM_APP_BUILDER_AGENT_SYSTEM_PROMPT,
        "model": SYSTEM_APP_BUILDER_AGENT_MODEL,
        "max_tokens": SYSTEM_APP_BUILDER_AGENT_MAX_TOKENS,
        "now": now,
    }
    existing_agent = conn.execute(
        sa.text("SELECT id FROM agents WHERE id = :id"),
        {"id": SYSTEM_APP_BUILDER_AGENT_ID},
    ).fetchone()
    if existing_agent:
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
            agent,
        )
    else:
        conn.execute(
            sa.text(
                """
                INSERT INTO agents (
                    id, app_id, is_system, name, description, system_prompt,
                    model, max_tokens, runtime_id, created_at, updated_at
                )
                VALUES (
                    :id, NULL, TRUE, :name, :description, :system_prompt,
                    :model, :max_tokens, NULL, :now, :now
                )
                """
            ),
            agent,
        )


def downgrade() -> None:
    # Content-only migration: the previous text is not recoverable from here,
    # and re-running any later seed migration restores the current text.
    pass
