"""refresh App Builder prompt + add_dashboard_widget: pages use data_grid, not table

The AI builder was adding raw `table` widgets to pages. The page "Table" widget
is removed — a table is exposed on a page via a DataGrid (create_data_grid →
widget_type='data_grid'). This migration pushes the updated builder_tool_seeds:
  • the App Builder agent system prompt (page-composition guidance now uses a
    data grid instead of a table widget), and
  • the add_dashboard_widget tool (description + input_schema: `table` dropped
    from the widget_type enum).
Also refreshes every system tool's embedded `code` blob (handlers changed).

Same upsert-all pattern as 109.

Revision ID: 130
Revises: 129
Create Date: 2026-06-01
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "130"
down_revision = "129"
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
