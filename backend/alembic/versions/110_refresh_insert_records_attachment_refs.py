"""refresh insert_records tool: @attachment refs + svg-column wrap

The insert_records system tool previously had no way for the agent to
attach a user-uploaded file (jpg / png / etc.) to a record's image / svg
column. Agents that tried hallucinated base64 or wrote a filename string
that the backend rejected once the svg-column validator went strict.

This revision re-upserts the insert_records tool row so deployed
instances pick up:
  - the new tool description teaching Claude the `@filename` convention
    (use `"image": "@inspection.jpg"` in record dicts to reference a
    user-attached file by name)
  - the updated handler code that calls `_resolve_attachment_refs(...)`
    on each row before passing to RecordService.create_record

Idempotent. No data migration — the change is purely the tool's
description + handler source.

Revision ID: 110
Revises: 109
Create Date: 2026-05-26
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "110"
down_revision = "109"
branch_labels = None
depends_on = None


def upgrade() -> None:
    from app.system_tools.builder_tool_seeds import (
        SYSTEM_TOOLS,
        TOOL_ID_INSERT_RECORDS,
    )

    target = next(
        (t for t in SYSTEM_TOOLS if t["id"] == TOOL_ID_INSERT_RECORDS),
        None,
    )
    if target is None:
        # Should never happen — seeds always include insert_records.
        return

    conn = op.get_bind()
    now = datetime.utcnow()
    existing = conn.execute(
        sa.text("SELECT id FROM tools WHERE id = :id"),
        {"id": target["id"]},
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
                "id": target["id"],
                "name": target["name"],
                "description": target["description"],
                "code": target["code"],
                "input_schema": json.dumps(target["input_schema"]),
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
                "id": target["id"],
                "name": target["name"],
                "description": target["description"],
                "code": target["code"],
                "input_schema": json.dumps(target["input_schema"]),
                "now": now,
            },
        )


def downgrade() -> None:
    # No-op — restoring the prior description would re-introduce the bug
    # this migration fixes. Leaving the upgraded row in place is safe.
    pass
