"""create_form auto-attaches FormField rows from the source table

Forms created by the AI builder were coming out as blank pages because
`create_form` only wrote a `forms` row — no `form_fields` rows. The handler
now auto-attaches every non-system column on the source table (or accepts an
explicit `fields` list). This migration:
  • Refreshes tool code + description + system prompt so Claude knows.
  • Back-fills `form_fields` rows for any existing form that has zero fields
    so the previously created blank forms become usable without rebuilding.

Revision ID: 089
Revises: 088
Create Date: 2026-05-15
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "089"
down_revision = "088"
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

    # Back-fill: every form that has zero form_fields gets one form_field per
    # non-system column on its source table.
    empty_forms = conn.execute(
        sa.text(
            """
            SELECT f.id AS form_id, f.table_id
              FROM forms f
              LEFT JOIN form_fields ff ON ff.form_id = f.id
             GROUP BY f.id, f.table_id
            HAVING COUNT(ff.id) = 0
            """
        )
    ).fetchall()
    for row in empty_forms:
        cols = conn.execute(
            sa.text(
                """
                SELECT id, is_required
                  FROM fields
                 WHERE table_id = :tid AND COALESCE(is_system, FALSE) = FALSE
                 ORDER BY display_order, created_at
                """
            ),
            {"tid": row.table_id},
        ).fetchall()
        for idx, col in enumerate(cols):
            conn.execute(
                sa.text(
                    """
                    INSERT INTO form_fields (
                        id, form_id, field_id, display_order,
                        is_required, col_span, step_number,
                        created_at, updated_at
                    )
                    VALUES (
                        :id, :form_id, :field_id, :display_order,
                        :is_required, 2, 0, :now, :now
                    )
                    """
                ),
                {
                    "id": str(uuid.uuid4()),
                    "form_id": row.form_id,
                    "field_id": col.id,
                    "display_order": idx,
                    "is_required": bool(col.is_required),
                    "now": now,
                },
            )


def downgrade() -> None:
    pass
