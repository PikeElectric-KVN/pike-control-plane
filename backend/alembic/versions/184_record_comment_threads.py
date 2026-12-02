"""record_comments: one level of replies, edit marker, parsed mentions

The comments pane was a flat list with no way to reply, no way to correct a
typo, and no record of who was addressed — so @-names were just text and
nothing downstream could act on them. Three columns cover all of it:

  parent_id  self-FK, CASCADE. One level only; the API refuses to set it on a
             comment that already has a parent, so a thread can't grow deeper.
  edited_at  NULL until the author edits, which is exactly the "edited" marker.
  mentions   JSONB list of user ids, parsed at write time.

Additive and nullable, so existing rows are valid as-is.

Revision ID: 184
Revises: 183
Create Date: 2026-09-20
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "184"
down_revision = "183"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("record_comments", sa.Column("parent_id", sa.String(36), nullable=True))
    op.add_column("record_comments", sa.Column("edited_at", sa.DateTime(), nullable=True))
    op.add_column("record_comments", sa.Column("mentions", postgresql.JSONB(), nullable=True))
    op.create_foreign_key(
        "fk_record_comments_parent_id",
        "record_comments", "record_comments",
        ["parent_id"], ["id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_record_comments_parent_id", "record_comments", ["parent_id"])


def downgrade() -> None:
    op.drop_index("ix_record_comments_parent_id", table_name="record_comments")
    op.drop_constraint("fk_record_comments_parent_id", "record_comments", type_="foreignkey")
    op.drop_column("record_comments", "mentions")
    op.drop_column("record_comments", "edited_at")
    op.drop_column("record_comments", "parent_id")
