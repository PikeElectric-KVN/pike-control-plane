"""refresh App Builder: support many_to_one + FK always on the many side

The AI builder placed relationship FKs on the wrong table (e.g. product_id on
Categories instead of category_id on Products) because:
  • create_relationship only allowed one_to_many (no many_to_one), forcing the
    natural "child belongs to parent" phrasing into a direction the model got
    backwards, and
  • the seed description / prompt example described the OLD convention (FK on
    from_table) which disagreed with the handler.

Fix: the handler now supports many_to_one and ALWAYS puts the FK on the many
side (referencing the one side, named {one_slug}_id); the tool description,
relationship_type enum, and agent prompt example are corrected. This migration
pushes those seed updates and refreshes system tool `code` blobs.

Same upsert-all pattern as 132.

Revision ID: 133
Revises: 132
Create Date: 2026-06-01
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "133"
down_revision = "132"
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
