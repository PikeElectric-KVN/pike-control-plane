"""schedule: require + auto-pick date_field / title_field / end_date_field

Schedule reports (the /schedules calendar surface) read `config.date_field`,
`config.title_field`, and optional `config.end_date_field`. The AI handler
wasn't setting any of these — empty schedules rendered as "Select date and
title field".

This revision:
  • Pushes the schedule-aware handler that auto-picks date/title columns
    from the source table when the agent didn't supply them.
  • Back-fills existing schedule Report rows: picks the first date-like
    column for date_field and a name-like / first text column for
    title_field so previously-empty schedules become viewable.

Revision ID: 095
Revises: 094
Create Date: 2026-05-15
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "095"
down_revision = "094"
branch_labels = None
depends_on = None


_PREFERRED_TITLE_FIELDS = (
    "name", "title", "subject", "summary", "label",
    "event_name", "task", "task_name",
)
_DATE_TYPES = {"date", "datetime", "timestamp"}
_TEXT_TYPES = {"text", "string", "email", "url", "phone"}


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

    # Back-fill existing empty schedules so they render something.
    rows = conn.execute(
        sa.text(
            """
            SELECT id, table_id, config
              FROM reports
             WHERE report_type = 'schedule'
            """
        )
    ).fetchall()
    for row in rows:
        if not row.table_id:
            continue
        cfg = dict(row.config or {})
        columns = conn.execute(
            sa.text(
                """
                SELECT name, field_type
                  FROM fields
                 WHERE table_id = :tid AND COALESCE(is_system, FALSE) = FALSE
                 ORDER BY display_order, created_at
                """
            ),
            {"tid": row.table_id},
        ).fetchall()
        col_names = [c.name for c in columns]
        col_set = set(col_names)

        changed = False
        if not cfg.get("date_field"):
            for c in columns:
                if (c.field_type or "").lower() in _DATE_TYPES:
                    cfg["date_field"] = c.name
                    changed = True
                    break
        df = cfg.get("date_field")

        if not cfg.get("title_field"):
            for p in _PREFERRED_TITLE_FIELDS:
                if p in col_set and p != df:
                    cfg["title_field"] = p
                    changed = True
                    break
            if not cfg.get("title_field"):
                for c in columns:
                    if c.name != df and (c.field_type or "").lower() in _TEXT_TYPES:
                        cfg["title_field"] = c.name
                        changed = True
                        break
            if not cfg.get("title_field"):
                for c in columns:
                    if c.name != df and (c.field_type or "").lower() not in _DATE_TYPES:
                        cfg["title_field"] = c.name
                        changed = True
                        break

        if not cfg.get("table_id"):
            cfg["table_id"] = row.table_id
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
