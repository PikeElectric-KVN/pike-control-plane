"""fk relation columns typed uuid (match the id they reference), refresh tools

The physical FK column created for a relationship is VARCHAR(36) and references
the parent `id` (typed uuid, also VARCHAR(36)). create_relationship registered
the FK Field as `text` (VARCHAR(4096)) — a metadata/physical mismatch and less
accurate. The handler now tags it `uuid`. This migration:
  • backfills existing physical-relation FK fields (field_type='text' with a
    related_table_id) to `uuid` — metadata only, the physical column is already
    VARCHAR(36), so no DDL/data change, and
  • refreshes the system tool code blobs (create_relationship changed).

Same upsert-all pattern as 133, plus the field backfill.

Revision ID: 134
Revises: 133
Create Date: 2026-06-01
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "134"
down_revision = "133"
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

    # Backfill existing physical-relation FK columns: text -> uuid. These are
    # VARCHAR(36) record-id columns carrying a related_table_id (the only
    # non-system `text` fields with related_table_id). Metadata only.
    conn.execute(
        sa.text(
            """
            UPDATE fields
               SET field_type = 'uuid', updated_at = :now
             WHERE field_type = 'text'
               AND related_table_id IS NOT NULL
               AND is_system = FALSE
            """
        ),
        {"now": now},
    )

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
