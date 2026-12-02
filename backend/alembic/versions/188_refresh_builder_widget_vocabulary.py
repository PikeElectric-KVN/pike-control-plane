"""re-seed the App Builder agent + system tools: widget vocabulary

The AI builder could not reach several things the renderer had always been able
to draw, because the vocabulary it is handed never named them:

  * drill-downs — `drill_page` / `drill_grid` / `record_page`. Fully implemented
    on charts, boards, KPI tiles and lists; a grep of the seeds for "drill"
    returned nothing, so no generated page has ever had one.
  * aggregate and filtered KPIs — `aggregate` / `measure` / `filters` on `count`,
    `stat_group` entries and `progress` bars, so "Total Pipeline" is one widget
    rather than a saved view somebody has to build first.
  * `filter_bar` — a row of dropdowns that narrows every widget over the same
    table. Previously a page could only be filtered by clicking a chart slice.
  * `tabs` — panels of widgets, one level deep, so a long page stays one screen.
  * `funnel` and `gauge` chart shapes, and `target` for the gauge.

The `frame` guidance also changed meaning: visualisations, list / activity /
progress and `count` tiles now sit on the card surface by DEFAULT (they used to
be bare next to a stat_group's self-drawn tiles), so the text that told the model
to frame things "sparingly" now describes the opposite of what happens.

Tool text lives in the `tools` table and the agent's `system_prompt` column, so
editing builder_tool_seeds.py alone never reaches a database that was already
seeded. Body copied from 186: it upserts every row of SYSTEM_TOOLS plus the
agent, because a targeted UPDATE drifts the moment another tool's text changes.

Content-only, no schema change, safe to re-run.

Revision ID: 188
Revises: 187
Create Date: 2026-09-21
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "188"
down_revision = "187"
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
