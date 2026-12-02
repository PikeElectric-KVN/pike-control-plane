"""dashboard layout: row.columns must match cell count, not col_span

The dashboard renderer in the frontend reads `row.columns` to lay out a
CSS grid of that many equal slots, and each cell takes one slot. The
cell's own `col_span` is overridden to 4 before render — so it never
controls width. The handler was setting `row.columns=4` on full-width
widgets, but with only 1 cell inside that 4-column grid the widget
rendered in the leftmost quarter of the row with 3/4 blank space.

This revision:
  • Pushes the new packing logic that sets `row.columns = cell_count`
    and packs siblings only when they share the same col_span hint.
  • Back-fills existing dashboards: for every row, fixes the `columns`
    field to match the actual cell count so previously-misrendered
    rows snap to the right width without re-creating them.

Revision ID: 099
Revises: 098
Create Date: 2026-05-15
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "099"
down_revision = "098"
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

    # Back-fill: set every existing row's `columns` to its actual cell count
    # so single-widget rows that were wrongly stored as columns=4 render
    # full-width.
    dashboards = conn.execute(
        sa.text("SELECT id, layout FROM dashboards WHERE layout IS NOT NULL")
    ).fetchall()
    for db_row in dashboards:
        layout = db_row.layout or {}
        if not isinstance(layout, dict):
            continue
        tabs = layout.get("tabs") or []
        changed = False
        for tab in tabs:
            for row in tab.get("rows") or []:
                cells = row.get("cells") or []
                cell_count = len(cells)
                if cell_count <= 0:
                    continue
                # Clamp to [1, 4] — the renderer only knows grid-cols-1..4.
                target_columns = min(4, max(1, cell_count))
                if row.get("columns") != target_columns:
                    row["columns"] = target_columns
                    changed = True
        if changed:
            conn.execute(
                sa.text(
                    "UPDATE dashboards SET layout = CAST(:layout AS json) WHERE id = :id"
                ),
                {"id": db_row.id, "layout": json.dumps(layout)},
            )


def downgrade() -> None:
    pass
