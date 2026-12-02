"""schema changes for system agents and tools

Adds an `is_system` boolean and makes `app_id` nullable on both the `agents`
and `tools` tables, so platform-wide rows (`app_id IS NULL, is_system = true`)
can live alongside per-app rows. No data is seeded here — that's a follow-up
migration in PR 2.

Revision ID: 076
Revises: 075
Create Date: 2026-05-14
"""
from alembic import op
import sqlalchemy as sa

revision = "076"
down_revision = "075"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── agents ──
    op.alter_column("agents", "app_id", existing_type=sa.String(36), nullable=True)
    op.add_column(
        "agents",
        sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index(
        "ix_agents_is_system",
        "agents",
        ["is_system"],
        postgresql_where=sa.text("is_system = true"),
    )

    # ── tools ──
    op.alter_column("tools", "app_id", existing_type=sa.String(36), nullable=True)
    op.add_column(
        "tools",
        sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index(
        "ix_tools_is_system",
        "tools",
        ["is_system"],
        postgresql_where=sa.text("is_system = true"),
    )


def downgrade() -> None:
    # Hard requirement: no system rows can exist when downgrading, since
    # app_id will become NOT NULL again. Caller's responsibility to delete
    # them first; this migration won't try to do it for them.
    op.drop_index("ix_tools_is_system", table_name="tools")
    op.drop_column("tools", "is_system")
    op.alter_column("tools", "app_id", existing_type=sa.String(36), nullable=False)

    op.drop_index("ix_agents_is_system", table_name="agents")
    op.drop_column("agents", "is_system")
    op.alter_column("agents", "app_id", existing_type=sa.String(36), nullable=False)
