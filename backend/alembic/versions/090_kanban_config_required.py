"""require column_field on kanban reports + back-fill existing empty boards

The /kanbans page renders Report rows where report_type='kanban'. The kanban
view reads `config.table_id`, `config.column_field` (swimlanes),
`config.title_field` (card title), and `config.secondary_fields`. The AI
handler wasn't setting any of these, so kanban boards came out blank.

This revision:
  • Refreshes tool code + description + prompt so Claude calls
    create_report(report_type='kanban', config={column_field, title_field, ...})
    instead of create_saved_view (which is the table-page view selector,
    NOT the /kanbans surface).
  • Back-fills existing kanban Report rows: mirrors `report.table_id` into
    `config.table_id` so the Kanbans page at least shows the source table
    name on the card. column_field can't be inferred safely — the user (or
    next agent turn) will need to set it via update_report.

Revision ID: 090
Revises: 089
Create Date: 2026-05-15
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "090"
down_revision = "089"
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

    # Back-fill existing kanban reports: at minimum mirror table_id into
    # config.table_id so the Kanbans page card shows the source table.
    rows = conn.execute(
        sa.text(
            """
            SELECT id, table_id, config
              FROM reports
             WHERE report_type = 'kanban'
            """
        )
    ).fetchall()
    for row in rows:
        cfg = dict(row.config or {})
        changed = False
        if row.table_id and not cfg.get("table_id"):
            cfg["table_id"] = row.table_id
            changed = True
        # Promote chart-style group_by into kanban-style column_field if a
        # previous handler version saved it that way.
        if not cfg.get("column_field") and cfg.get("group_by"):
            cfg["column_field"] = cfg["group_by"]
            changed = True
        if "column_order" not in cfg:
            cfg["column_order"] = []
            changed = True
        if "secondary_fields" not in cfg:
            cfg["secondary_fields"] = []
            changed = True
        if changed:
            conn.execute(
                sa.text(
                    "UPDATE reports SET config = CAST(:cfg AS json) WHERE id = :id"
                ),
                {"id": row.id, "cfg": json.dumps(cfg)},
            )


def downgrade() -> None:
    pass
