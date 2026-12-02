"""create_memberships_invites

Revision ID: 012
Revises: 011
Create Date: 2024-01-01 00:00:12

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "012"
down_revision: Union[str, None] = "011"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "app_memberships",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("app_id", sa.String(36), sa.ForeignKey("apps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role_id", sa.String(36), sa.ForeignKey("roles.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("created_at", sa.DateTime, nullable=False),
        sa.Column("updated_at", sa.DateTime, nullable=False),
        sa.UniqueConstraint("app_id", "user_id", name="uq_app_membership"),
    )
    op.create_index("ix_app_memberships_app_id", "app_memberships", ["app_id"])
    op.create_index("ix_app_memberships_user_id", "app_memberships", ["user_id"])

    op.create_table(
        "app_invites",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("app_id", sa.String(36), sa.ForeignKey("apps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("invitee_email", sa.String(255), nullable=False),
        sa.Column("role_id", sa.String(36), sa.ForeignKey("roles.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("token", sa.String(255), unique=True, nullable=False),
        sa.Column("status", sa.String(50), nullable=False, default="pending"),
        sa.Column("expires_at", sa.DateTime, nullable=False),
        sa.Column("invited_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False),
        sa.Column("updated_at", sa.DateTime, nullable=False),
    )
    op.create_index("ix_app_invites_app_id", "app_invites", ["app_id"])
    op.create_index("ix_app_invites_token", "app_invites", ["token"])


def downgrade() -> None:
    op.drop_table("app_invites")
    op.drop_table("app_memberships")
