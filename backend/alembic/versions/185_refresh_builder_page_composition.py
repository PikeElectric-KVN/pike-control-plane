"""re-seed the App Builder agent + system tools: richer page-widget vocabulary

Tool text lives in the `tools` table and the agent's `system_prompt` column, so
a code change alone never reaches a database that was already seeded. The
builder's whole page-composition vocabulary changed:

  * the page-composition recipe no longer opens a page with a `text` title
    widget (the shell prints the page name and `description`, so it printed
    twice),
  * chart / map / kanban / schedule / timesheet widgets now render a title bar
    by default, so the model is told to title them after the measure,
  * chart `config` gained value_format / value_currency / x_label / y_label,
    and `show_data_labels` is now three-state,
  * new widget types the model can compose a page from — `stat_group` (a whole
    KPI strip in one call), `progress`, `list`, `activity` and `rich_text` —
    plus an inline `chart_spec` so a chart no longer needs a Report row, and a
    real period-over-period delta on `count`,
  * the recipe now opens with a `stat_group`, and `create_section` /
    `create_custom_page` are described as the exception rather than a shortcut,
    now that the standard components cover far more ground.

Content-only, no schema change, safe to re-run.

Revision ID: 185
Revises: 184
Create Date: 2026-09-21
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "185"
down_revision = "184"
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

    # Upsert every tool rather than just the ones that changed: the seeds are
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
