"""kanban: populate title_field / column_order / secondary_fields, not just column_field

The earlier kanban revision only required column_field. Real kanban boards
also need title_field (card title), column_order (swimlane sort), and
secondary_fields (extra info on each card) — without them cards are bare
and swimlanes appear in random order. This revision:
  • Pushes the refreshed handler code + tool description + prompt so the
    agent passes all four slots up-front.
  • Back-fills existing kanban Report rows: picks a sensible default
    title_field (prefers `name` / `title` / `subject`) and fills empty
    secondary_fields with up to 3 non-system, non-primary columns from
    the source table so previously-created bare boards become usable.

Revision ID: 092
Revises: 091
Create Date: 2026-05-15
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "092"
down_revision = "091"
branch_labels = None
depends_on = None


_PREFERRED_TITLE_FIELDS = (
    "name", "title", "subject", "summary", "label",
    "task", "task_name", "deal_name", "project_name",
)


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

    # Back-fill: every kanban report missing title_field or secondary_fields
    # gets sensible defaults so previously-bare boards become usable.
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
        if not row.table_id:
            continue
        cfg = dict(row.config or {})
        cf = (cfg.get("column_field") or cfg.get("group_by") or "").strip()
        if not cf:
            continue  # no swimlane → can't compute defaults sensibly

        # Pull non-system columns on the source table.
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
        if not cfg.get("title_field"):
            for p in _PREFERRED_TITLE_FIELDS:
                if p in col_set and p != cf:
                    cfg["title_field"] = p
                    changed = True
                    break
            if not cfg.get("title_field"):
                text_types = {"text", "string", "email", "url", "phone"}
                for c in columns:
                    if c.name != cf and (c.field_type or "").lower() in text_types:
                        cfg["title_field"] = c.name
                        changed = True
                        break
            if not cfg.get("title_field"):
                for n in col_names:
                    if n != cf:
                        cfg["title_field"] = n
                        changed = True
                        break

        tf = cfg.get("title_field")
        if not cfg.get("secondary_fields"):
            secondary: list[str] = []
            for c in columns:
                if len(secondary) >= 3:
                    break
                if c.name in (cf, tf):
                    continue
                if (c.field_type or "").lower() in ("relationship", "lookup"):
                    continue
                secondary.append(c.name)
            if secondary:
                cfg["secondary_fields"] = secondary
                changed = True

        if "column_order" not in cfg or not isinstance(cfg["column_order"], list):
            cfg["column_order"] = []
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
