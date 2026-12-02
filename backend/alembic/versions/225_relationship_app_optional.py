"""Relationships: app_id optional, and kept when the app that drew them goes

A relationship belongs to the org's data model, like the tables it joins.
`table_relationships.app_id` only records which app drew it, so:

* it may be NULL — an org owner/admin draws relationships with no app (an org
  whose data model arrived before any app), and a promoted data model lands in
  an org that may have none;
* deleting that app no longer deletes the relationship (CASCADE → SET NULL),
  matching tables, which an app delete never touches.

Revision ID: 225
Revises: 224
Create Date: 2026-11-09
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "225"
down_revision = "224"
branch_labels = None
depends_on = None


def _drop_app_fk() -> None:
    conn = op.get_bind()
    names = conn.execute(sa.text(
        "SELECT con.conname FROM pg_constraint con "
        "JOIN pg_class rel ON rel.oid = con.conrelid "
        "JOIN pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = ANY(con.conkey) "
        "WHERE con.contype = 'f' AND rel.relname = 'table_relationships' AND att.attname = 'app_id'"
    )).scalars().all()
    for name in names:
        op.drop_constraint(name, "table_relationships", type_="foreignkey")


def upgrade() -> None:
    _drop_app_fk()
    op.alter_column("table_relationships", "app_id", existing_type=sa.String(36), nullable=True)
    op.create_foreign_key(
        "fk_table_relationships_app_id", "table_relationships", "apps",
        ["app_id"], ["id"], ondelete="SET NULL",
    )


def downgrade() -> None:
    _drop_app_fk()
    # No app to put back: rows drawn at org level can't survive NOT NULL.
    op.execute("DELETE FROM table_relationships WHERE app_id IS NULL")
    op.alter_column("table_relationships", "app_id", existing_type=sa.String(36), nullable=False)
    op.create_foreign_key(
        "fk_table_relationships_app_id", "table_relationships", "apps",
        ["app_id"], ["id"], ondelete="CASCADE",
    )
