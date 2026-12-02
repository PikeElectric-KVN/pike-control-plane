"""the app-wide audit tool, an app-level portal theme, and a current model

Three changes to the App Builder that all land through the same seed path, so
they travel as one revision rather than three near-identical re-seeds:

1. A new tool, `ai_builder.audit_app`. The one quality mechanism that has
   actually worked is `unwidgeted_count` — a server-computed todo list the
   model cannot talk its way past — and it covers a single page. `audit_app`
   is the same idea for the whole app: it reads the rows and reports what a
   user opening the app would find broken (a table no page shows, a chart
   grouping by a column that was renamed out from under it, a workflow with no
   steps or no trigger), each finding carrying the tool call that fixes it. The
   system prompt gains a FINISHING section making `ready` a stop condition.

2. `configure_portal` gains a `theme`. Themes were a per-user preference in
   localStorage, so a published app opened in whatever palette the viewer last
   picked somewhere else and the builder could not give an app a look of its
   own. The value lands in `app.config.portal.theme` — a JSON column, so there
   is nothing to migrate; what DOES need migrating is the seeded input schema,
   since the agent cannot send a property the schema does not name.

3. The App Builder's model moves off the legacy `claude-sonnet-4-6` to
   `claude-sonnet-5-5` — same price tier, two generations newer. Per-app
   overrides on retired ids need no backfill: `builder_model.get_override`
   already treats a stored value that is no longer offered as absent, which
   turns a stale setting into a silent fallback rather than a 404 mid-build.

Following 199-203: upserts EVERY row of SYSTEM_TOOLS, refreshes the App Builder
agent and relinks agent_tools. Idempotent, safe to re-run. No schema changes.

Revision ID: 204
Revises: 203
Create Date: 2026-10-05
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "204"
down_revision = "203"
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
    # Seed text and one model string; the previous wording is not stored
    # anywhere to restore, and re-running 203's upgrade is how you get it back.
    # No app config is touched: an app that set `portal.theme` keeps it, and a
    # portal built before this reads it as absent and renders as it always did.
    pass
