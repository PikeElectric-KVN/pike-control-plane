"""refresh App Builder: lookups must be bound to a column (grid/form)

The AI created lookup option-sets but never bound them, so columns stayed
plain text. A lookup is a render override (like relation/user) and is inert
until bound via DataGrid column_overrides (field_type_override='lookup' +
lookup_id) or update_form_field. This pushes the prompt + create_lookup
description making the bind step explicit, adds a runtime next_step nudge in
the create_lookup result, and refreshes system tool code blobs.

Same upsert-all pattern as 135.

Revision ID: 136
Revises: 135
Create Date: 2026-06-01
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "136"
down_revision = "135"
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


def downgrade() -> None:
    pass
