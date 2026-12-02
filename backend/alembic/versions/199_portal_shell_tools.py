"""seed ai_builder.configure_portal + the shell-page variant

The published portal's chrome is now author-controlled: navigation style
(sidebar / top tabs / none), which page it opens on, which header controls it
shows, and optionally a SHELL page — one custom page rendered as a band around
every other page. All of it lives in `apps.config["portal"]` and applies
without a republish, so nothing in the schema changes here.

What does change is what the App Builder agent can reach, and that lives in the
database:

  * a new `ai_builder.configure_portal` tool row, linked to the agent;
  * `create_custom_page` / `update_custom_page` gain a `variant` property
    ("shell" builds the portal's chrome instead of a page);
  * the agent's system prompt gains the "published portal" bullet that tells it
    when to reach for either.

Editing builder_tool_seeds.py alone never reaches an already-seeded database,
so — following 179 — this upserts EVERY row of SYSTEM_TOOLS, refreshes the
agent, and relinks agent_tools. Safe to re-run.

Revision ID: 199
Revises: 198
Create Date: 2026-09-26
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "199"
down_revision = "198"
branch_labels = None
depends_on = None

# Literal rather than imported: a migration describes the database at THIS
# revision and must not change meaning if the constant is later renamed.
CONFIGURE_PORTAL_TOOL_ID = "00000000-0000-4000-8001-000000000048"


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

    # Upsert every tool, not just the new one: the seeds are the source of
    # truth, and a targeted UPDATE drifts the moment another tool's text moves.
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

    # The "published portal" guidance lives in the agent's system_prompt column,
    # so the tool refresh above is not enough on its own.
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

    # Rebuild the attachment set so the new tool is linked and any removed tool
    # is unlinked, in one pass.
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
    # Drop only the tool this revision introduced. The other tools' refreshed
    # text is not stored anywhere to restore, and any app that already has
    # `config["portal"]` set is left alone — the portal reader defaults every
    # key, so those settings simply go back to being inert.
    conn = op.get_bind()
    conn.execute(
        sa.text("DELETE FROM agent_tools WHERE tool_id = :id"),
        {"id": CONFIGURE_PORTAL_TOOL_ID},
    )
    conn.execute(
        sa.text("DELETE FROM tools WHERE id = :id"),
        {"id": CONFIGURE_PORTAL_TOOL_ID},
    )
