"""mirror chart config into Charts-page schema so charts render with a source

The frontend has two chart-rendering surfaces, each reading a different
config schema:
  • ChartsPage / ChartBuilderPage read `config.table_id` + `config.x_field`
    + `config.y_field` + `config.y_aggregation` — when these are missing the
    card shows 'No source / not configured'.
  • ReportViewPage / DashboardViewPage read `report.table_id` (top-level) +
    `config.group_by` + `config.chart_type`.
The AI handler only wrote the dashboard-view shape, so charts looked fine on
dashboards but blank on the Charts page. This revision refreshes the handler
code stored in the tools table (and the system prompt) so the mirror is
in place.

Revision ID: 088
Revises: 087
Create Date: 2026-05-15
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "088"
down_revision = "087"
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

    # Repair existing chart reports created before the mirror: copy table_id
    # into config.table_id, and group_by into config.x_field, so the Charts
    # page stops showing "No source" on previously created rows.
    rows = conn.execute(
        sa.text(
            """
            SELECT id, table_id, config
              FROM reports
             WHERE report_type = 'chart'
            """
        )
    ).fetchall()
    for row in rows:
        cfg = dict(row.config or {})
        changed = False
        if row.table_id and not cfg.get("table_id"):
            cfg["table_id"] = row.table_id
            changed = True
        gb = cfg.get("group_by")
        if gb and not cfg.get("x_field"):
            cfg["x_field"] = gb
            changed = True
        if cfg.get("table_id") or gb:
            if not cfg.get("y_field"):
                cfg["y_field"] = "count"
                changed = True
            if not cfg.get("y_aggregation"):
                cfg["y_aggregation"] = "count"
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
