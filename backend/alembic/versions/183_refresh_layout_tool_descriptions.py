"""re-seed the system tool rows: update_dashboard_layout now documents its shape

`update_dashboard_layout` took an opaque `layout` object with no shape given
anywhere in its schema, so the model invented a plausible-but-wrong one
(`rows[].widgets[]` with `widget_type`/`source_name`) and the handler saved it
verbatim — the page rendered empty while the turn reported success. The handler
now normalises and validates; this migration ships the matching description so
the model writes the documented shape in the first place.

Tool descriptions live in the `tools` table, so a code change alone never
reaches an existing install. Content-only, no schema change, safe to re-run.

Revision ID: 183
Revises: 182
Create Date: 2026-09-19
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "183"
down_revision = "182"
branch_labels = None
depends_on = None


def upgrade() -> None:
    from app.system_tools.builder_tool_seeds import SYSTEM_TOOLS

    conn = op.get_bind()
    now = datetime.utcnow()

    # Upsert every tool rather than just the one that changed: the seeds are the
    # source of truth, and a targeted UPDATE drifts the moment another tool's
    # text changes.
    for tool in SYSTEM_TOOLS:
        params = {
            "id": tool["id"],
            "name": tool["name"],
            "description": tool["description"],
            "code": tool["code"],
            "input_schema": json.dumps(tool["input_schema"]),
            "now": now,
        }
        existing = conn.execute(
            sa.text("SELECT id FROM tools WHERE id = :id"), {"id": tool["id"]}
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
                params,
            )
        else:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO tools (
                        id, app_id, is_system, name, description, code,
                        input_schema, created_at, updated_at
                    )
                    VALUES (
                        :id, NULL, TRUE, :name, :description, :code,
                        CAST(:input_schema AS json), :now, :now
                    )
                    """
                ),
                params,
            )


def downgrade() -> None:
    # Content-only migration: the previous description text is not recoverable
    # from here, and re-running any later seed migration restores the current
    # text. Nothing to undo.
    pass
