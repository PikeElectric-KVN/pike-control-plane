"""refresh create_report system tool + repair non-canonical report_type values

Migration 077-081 seeded create_report with an input-schema enum that included
chart sub-shapes (bar / line / pie / area / kpi) as top-level report_type
values. The frontend filters reports by canonical values only:
    table | summary | chart | map | kanban | schedule | timesheet
So any report Claude created with report_type='bar' (etc) was invisible — the
row existed but no page rendered it.

This migration:
  1. Re-upserts every system tool row (picks up the corrected create_report
     enum + description + handler source).
  2. **Repairs existing report rows** whose `report_type` matches a chart
     sub-shape by:
       • setting `report_type = 'chart'`
       • merging the original value into `config.chart_type`

Idempotent: re-running just rewrites identical values.

Revision ID: 082
Revises: 081
Create Date: 2026-05-14
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "082"
down_revision = "081"
branch_labels = None
depends_on = None


# Reports created with these report_type values are unrendered by the UI;
# fold them into report_type='chart' + config.chart_type=<value>.
_CHART_SUBTYPES = ("bar", "line", "pie", "area")
# 'kpi' was also in the old enum but isn't in the frontend canonical set;
# the closest existing mapping is 'summary' (single-card summary).
_KPI_REMAP = "summary"


def _now() -> datetime:
    return datetime.utcnow()


def upgrade() -> None:
    from app.system_tools.builder_tool_seeds import SYSTEM_TOOLS

    conn = op.get_bind()
    now = _now()

    # ── 1. Re-upsert every system tool (picks up corrected create_report) ─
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

    # ── 2. Repair existing reports with non-canonical report_type ────────
    # Chart sub-shapes (bar/line/pie/area) → report_type='chart' + config.chart_type
    for subtype in _CHART_SUBTYPES:
        rows = conn.execute(
            sa.text(
                "SELECT id, config FROM reports WHERE report_type = :rt"
            ),
            {"rt": subtype},
        ).fetchall()
        for row in rows:
            existing_config = row[1] or {}
            if isinstance(existing_config, str):
                try:
                    existing_config = json.loads(existing_config)
                except Exception:
                    existing_config = {}
            existing_config["chart_type"] = subtype
            conn.execute(
                sa.text(
                    """
                    UPDATE reports
                       SET report_type = 'chart',
                           config = CAST(:config AS json),
                           updated_at = :now
                     WHERE id = :id
                    """
                ),
                {
                    "id": row[0],
                    "config": json.dumps(existing_config),
                    "now": now,
                },
            )

    # KPI → summary (the closest canonical match the UI renders).
    conn.execute(
        sa.text(
            """
            UPDATE reports
               SET report_type = :new_rt,
                   updated_at = :now
             WHERE report_type = 'kpi'
            """
        ),
        {"new_rt": _KPI_REMAP, "now": now},
    )


def downgrade() -> None:
    # Schema changes only — leave repaired report rows alone; reverting would
    # re-break them with no recoverable original sub-shape stored elsewhere.
    pass
