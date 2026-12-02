"""refresh ai_builder.query_records code blob after handler fix

The query_records handler called RecordService.list_records() with
`page=1, page_size=limit`, but that method paginates via `offset`/`limit`,
so every invocation raised TypeError. The handler is fixed in
[app/system_tools/builder_handlers.py]; this migration re-renders the
tool row's informational `code` column from the corrected source so the
tool-builder UI shows the code that actually runs.

Safe to re-run: overwrites the row's `code` with the current canonical source.

Revision ID: 169
Revises: 168
Create Date: 2026-07-15
"""
from __future__ import annotations

from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "169"
down_revision = "168"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Late import so Alembic env.py doesn't pull in app deps at config time
    from app.system_tools.builder_tool_seeds import SYSTEM_TOOLS, TOOL_ID_QUERY_RECORDS

    tool = next(t for t in SYSTEM_TOOLS if t["id"] == TOOL_ID_QUERY_RECORDS)
    op.get_bind().execute(
        sa.text("UPDATE tools SET code = :code, updated_at = :now WHERE id = :id"),
        {"id": tool["id"], "code": tool["code"], "now": datetime.utcnow()},
    )


def downgrade() -> None:
    # The prior blob showed the broken page/page_size call — nothing worth
    # restoring. Leave a marker; the next 169 upgrade rewrites the real source.
    from app.system_tools.builder_tool_seeds import TOOL_ID_QUERY_RECORDS

    stub = (
        "# System tool — dispatched in-process by tool name.\n"
        "# (downgrade from 169 → source restored on next 169 upgrade)\n"
    )
    op.get_bind().execute(
        sa.text("UPDATE tools SET code = :code, updated_at = :now WHERE id = :id"),
        {"id": TOOL_ID_QUERY_RECORDS, "code": stub, "now": datetime.utcnow()},
    )
