"""refresh App Builder seeds: file/svg + attachment_storage + typed-formula prompt

Makes the system App Builder agent aware of:
  • field_type 'file' / 'svg' as real (TEXT-backed) attachment column types in
    create_table_with_fields + add_field, with an optional `attachment_storage`
    ('embedded' | 'blob') mode.
  • formula RULE output now being coerced to the destination column's type.

Updates the two affected tool rows (input_schema + description + read-only code)
and the agent's system_prompt in place. Tool ids are unchanged, so the existing
agent_tools links are left as-is.

Revision ID: 153
Revises: 152
Create Date: 2026-06-11
"""
from __future__ import annotations

import json
from datetime import datetime

import sqlalchemy as sa
from alembic import op

revision = "153"
down_revision = "152"
branch_labels = None
depends_on = None

_REFRESHED_TOOLS = {"ai_builder.create_table_with_fields", "ai_builder.add_field"}


def upgrade() -> None:
    from app.system_tools.builder_tool_seeds import (
        SYSTEM_APP_BUILDER_AGENT_ID,
        SYSTEM_APP_BUILDER_AGENT_SYSTEM_PROMPT,
        SYSTEM_TOOLS,
    )

    conn = op.get_bind()
    now = datetime.utcnow()

    for tool in SYSTEM_TOOLS:
        if tool["name"] not in _REFRESHED_TOOLS:
            continue
        conn.execute(
            sa.text(
                """
                UPDATE tools
                   SET description = :description,
                       code = :code,
                       input_schema = CAST(:input_schema AS json),
                       updated_at = :now
                 WHERE id = :id
                """
            ),
            {
                "id": tool["id"],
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
               SET system_prompt = :system_prompt,
                   updated_at = :now
             WHERE id = :id
            """
        ),
        {
            "id": SYSTEM_APP_BUILDER_AGENT_ID,
            "system_prompt": SYSTEM_APP_BUILDER_AGENT_SYSTEM_PROMPT,
            "now": now,
        },
    )


def downgrade() -> None:
    # Forward-only seed refresh; the prior text is recoverable from migration 121.
    pass
