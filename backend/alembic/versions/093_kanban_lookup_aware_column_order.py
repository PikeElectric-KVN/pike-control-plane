"""kanban: dedupe column_order against lookup option values

When a kanban's column_field is a lookup-typed field, records store the
lookup option's `value` (not its `label`). The earlier handler accepted
human-readable labels in column_order; the frontend then ALSO auto-populated
column_order with the underlying option values, producing duplicate
swimlanes (one for each label + one for each value).

This revision:
  • Pushes the lookup-aware handler that maps labels → values and dedupes.
  • Back-fills existing kanban Report rows: where column_field is a lookup,
    collapses any labels in column_order onto their option values and
    de-duplicates. Boards that previously rendered "New / Qualified / new /
    qualified" now render "new / qualified".

Revision ID: 093
Revises: 092
Create Date: 2026-05-15
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "093"
down_revision = "092"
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

    # Back-fill: for every kanban report whose column_field is a lookup,
    # rewrite column_order to use the lookup option `value`s (collapsing
    # any labels onto values) and dedupe.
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
        cf = (cfg.get("column_field") or "").strip()
        if not cf or not row.table_id:
            continue
        col_field = conn.execute(
            sa.text(
                """
                SELECT field_type, formula
                  FROM fields
                 WHERE table_id = :tid AND name = :name
                 LIMIT 1
                """
            ),
            {"tid": row.table_id, "name": cf},
        ).fetchone()
        if not col_field or (col_field.field_type or "").lower() != "lookup":
            continue
        if not col_field.formula:
            continue
        lookup_row = conn.execute(
            sa.text("SELECT options FROM lookups WHERE id = :id"),
            {"id": col_field.formula},
        ).fetchone()
        if not lookup_row:
            continue
        options = lookup_row.options or []
        valid_values = {str(o.get("value")) for o in options if "value" in o}
        label_to_value = {
            str(o.get("label")): str(o.get("value"))
            for o in options
            if o.get("label") is not None and o.get("value") is not None
        }
        old_order = cfg.get("column_order") or []
        if not isinstance(old_order, list):
            continue
        remapped: list[str] = []
        for v in old_order:
            s = str(v)
            if s in valid_values:
                remapped.append(s)
            elif s in label_to_value:
                remapped.append(label_to_value[s])
            # silently drop entries that match nothing — preserves UX
            # and the frontend will discover any missing values from data
        seen: set[str] = set()
        deduped = [v for v in remapped if not (v in seen or seen.add(v))]
        if not deduped:
            # If we ended up empty after dedupe, seed from option order.
            deduped = [str(o["value"]) for o in options if "value" in o]
        if deduped != old_order:
            cfg["column_order"] = deduped
            conn.execute(
                sa.text(
                    "UPDATE reports SET config = CAST(:cfg AS json) WHERE id = :id"
                ),
                {"id": row.id, "cfg": json.dumps(cfg)},
            )


def downgrade() -> None:
    pass
