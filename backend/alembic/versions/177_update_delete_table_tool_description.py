"""update ai_builder.delete_table tool description (PITAI-528)

Steers the AI away from delete_table when the user only wants to clear
records — the tool description now explicitly says to use delete_records
instead whenever the intent is to remove rows rather than the table itself.

Revision ID: 177
Revises: 176
Create Date: 2026-08-06
"""
from __future__ import annotations

from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "177"
down_revision = "176"
branch_labels = None
depends_on = None

TOOL_ID_DELETE_TABLE = "00000000-0000-4000-8001-000000000012"


def upgrade() -> None:
    from app.system_tools.builder_tool_seeds import SYSTEM_TOOLS

    conn = op.get_bind()
    now = datetime.utcnow()

    tool = next((t for t in SYSTEM_TOOLS if t["id"] == TOOL_ID_DELETE_TABLE), None)
    if tool is None:
        return

    conn.execute(
        sa.text(
            "UPDATE tools SET description = :description, updated_at = :now "
            "WHERE id = :id"
        ),
        {"id": TOOL_ID_DELETE_TABLE, "description": tool["description"], "now": now},
    )


def downgrade() -> None:
    pass
