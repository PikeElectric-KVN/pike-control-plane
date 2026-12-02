"""seed the system App Builder agent + its system tools

Idempotent: re-running this migration won't duplicate rows. If you re-run
after editing builder_tool_seeds.py, existing rows are updated in place to
match the new canonical content.

Revision ID: 077
Revises: 076
Create Date: 2026-05-14
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

# Source of truth for the seed data lives in the application package so it
# can be referenced from frontend constants too. We import lazily to avoid
# alembic import-cycle issues during autogenerate.
revision = "077"
down_revision = "076"
branch_labels = None
depends_on = None


def _now() -> datetime:
    return datetime.utcnow()


def upgrade() -> None:
    # Late import — keeps Alembic env.py from importing app code at config time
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

    # ── Upsert system tools (app_id = NULL, is_system = true) ─────────────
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

    # ── Upsert the App Builder system agent ───────────────────────────────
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

    # ── Attach every system tool to the App Builder agent ────────────────
    # Reset the attachment set so this migration also handles tool removals
    # cleanly on re-runs.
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
    from app.system_tools.builder_tool_seeds import (
        SYSTEM_APP_BUILDER_AGENT_ID,
        SYSTEM_TOOLS,
    )

    conn = op.get_bind()

    # Cascade from agent_tools is handled by FK ondelete=CASCADE
    conn.execute(
        sa.text("DELETE FROM agents WHERE id = :id"),
        {"id": SYSTEM_APP_BUILDER_AGENT_ID},
    )
    for tool in SYSTEM_TOOLS:
        conn.execute(
            sa.text("DELETE FROM tools WHERE id = :id"),
            {"id": tool["id"]},
        )
