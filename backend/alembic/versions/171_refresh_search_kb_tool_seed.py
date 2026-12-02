"""refresh ai_builder.search_knowledge_base seed after metadata additions

Search results now include `chunk_index` and `metadata` (docling chunk meta
for externally-chunked documents). The handler change alone updates behavior,
but the seeded tool row's description/code/input_schema live in the DB —
editing builder_tool_seeds.py does nothing to existing databases, so this
migration re-upserts the row from the current seed (pattern of 169/139).

Safe to re-run: overwrites the row with the current canonical seed.

Revision ID: 171
Revises: 170
Create Date: 2026-07-20
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "171"
down_revision = "170"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Late import so Alembic env.py doesn't pull in app deps at config time
    from app.system_tools.builder_tool_seeds import SYSTEM_TOOLS, TOOL_ID_SEARCH_KNOWLEDGE_BASE

    tool = next(t for t in SYSTEM_TOOLS if t["id"] == TOOL_ID_SEARCH_KNOWLEDGE_BASE)
    conn = op.get_bind()
    now = datetime.utcnow()
    params = {
        "id": tool["id"],
        "name": tool["name"],
        "description": tool["description"],
        "code": tool["code"],
        "input_schema": json.dumps(tool["input_schema"]),
        "now": now,
    }
    existing = conn.execute(sa.text("SELECT id FROM tools WHERE id = :id"), {"id": tool["id"]}).fetchone()
    if existing:
        conn.execute(
            sa.text(
                "UPDATE tools SET name=:name, description=:description, code=:code, "
                "input_schema=CAST(:input_schema AS json), is_system=TRUE, app_id=NULL, "
                "updated_at=:now WHERE id=:id"
            ),
            params,
        )
    else:
        conn.execute(
            sa.text(
                "INSERT INTO tools (id, app_id, is_system, name, description, code, "
                "input_schema, runtime_id, created_at, updated_at) VALUES "
                "(:id, NULL, TRUE, :name, :description, :code, CAST(:input_schema AS json), "
                "NULL, :now, :now)"
            ),
            params,
        )


def downgrade() -> None:
    # The prior row described the pre-metadata result shape — nothing worth
    # restoring; the next 171 upgrade re-renders the canonical seed.
    pass
