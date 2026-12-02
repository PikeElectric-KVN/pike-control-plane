"""attach ai_builder.search_knowledge_base to the App Builder agent

Migration 139 seeded the KB search tool but intentionally left it unattached.
Per product request, attach it to the App Builder system agent so the builder
has the Knowledge Base search tool available (and consistent with the other
system tools). Idempotent.

Revision ID: 140
Revises: 139
Create Date: 2026-06-01
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "140"
down_revision = "139"
branch_labels = None
depends_on = None

AGENT_ID = "00000000-0000-4000-8000-000000000001"            # App Builder system agent
TOOL_ID = "00000000-0000-4000-8001-00000000003f"             # ai_builder.search_knowledge_base


def upgrade() -> None:
    conn = op.get_bind()
    exists = conn.execute(
        sa.text("SELECT 1 FROM agent_tools WHERE agent_id = :a AND tool_id = :t"),
        {"a": AGENT_ID, "t": TOOL_ID},
    ).fetchone()
    if not exists:
        # Compute sort_order in a separate statement. Inlining the subquery into
        # the INSERT reused the `:a` bind param in two positions, which asyncpg
        # compiles to a single `$1` with conflicting inferred types and rejects
        # ("AmbiguousParameterError: inconsistent types deduced for parameter $1"),
        # crashing `alembic upgrade head` on container boot. Binding each param
        # exactly once avoids the ambiguity (and is driver-agnostic).
        next_sort = conn.execute(
            sa.text("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM agent_tools WHERE agent_id = :a"),
            {"a": AGENT_ID},
        ).scalar() or 1
        conn.execute(
            sa.text(
                "INSERT INTO agent_tools (agent_id, tool_id, sort_order) VALUES (:a, :t, :s)"
            ),
            {"a": AGENT_ID, "t": TOOL_ID, "s": next_sort},
        )


def downgrade() -> None:
    op.get_bind().execute(
        sa.text("DELETE FROM agent_tools WHERE agent_id = :a AND tool_id = :t"),
        {"a": AGENT_ID, "t": TOOL_ID},
    )
