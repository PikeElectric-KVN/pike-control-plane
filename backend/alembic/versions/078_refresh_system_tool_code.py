"""refresh system tool code blobs from real handler source

Migration 077 seeded each system tool with a short comment stub in `code`.
This migration updates the `code` column in place with the actual Python
source of the matching handler in [app/system_tools/builder_handlers.py],
so the tool builder UI shows readable read-only Python for each system tool.

Safe to re-run: each iteration overwrites the row's `code` with whatever the
current canonical source is.

Revision ID: 078
Revises: 077
Create Date: 2026-05-14
"""
from __future__ import annotations

from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "078"
down_revision = "077"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Late import so Alembic env.py doesn't pull in app deps at config time
    from app.system_tools.builder_tool_seeds import SYSTEM_TOOLS

    conn = op.get_bind()
    now = datetime.utcnow()
    for tool in SYSTEM_TOOLS:
        conn.execute(
            sa.text("""
                UPDATE tools
                   SET code = :code,
                       updated_at = :now
                 WHERE id = :id
            """),
            {"id": tool["id"], "code": tool["code"], "now": now},
        )


def downgrade() -> None:
    # Restore the comment-only stub that 077 originally wrote. We can't
    # reconstruct it exactly, but we can leave a clear marker.
    from app.system_tools.builder_tool_seeds import SYSTEM_TOOLS

    conn = op.get_bind()
    now = datetime.utcnow()
    for tool in SYSTEM_TOOLS:
        stub = (
            f"# System tool — dispatched in-process by tool name.\n"
            f"# (downgrade from 078 → original source restored on next 078 upgrade)\n"
        )
        conn.execute(
            sa.text("UPDATE tools SET code = :code, updated_at = :now WHERE id = :id"),
            {"id": tool["id"], "code": stub, "now": now},
        )
