"""Shared tables between orgs — offers, subscriptions, replica marker

A provider org shares one of its tables (chosen columns, a row filter) with
other orgs in this install. Each subscriber gets a READ-ONLY replica in its own
org schema, kept in sync by `share_sync_service`. The change log and triggers
live in the org schemas and are provisioned at runtime (like the tables
themselves), not here. See docs/shared-tables.md.

Revision ID: 227
Revises: 226
Create Date: 2026-11-09
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "227"
down_revision = "226"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "table_shares",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("provider_org_id", sa.String(36), sa.ForeignKey("orgs.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("table_id", sa.String(36), sa.ForeignKey("tables.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column("field_ids", sa.JSON, nullable=False, server_default="[]"),
        sa.Column("default_row_filter", sa.JSON, nullable=True),
        sa.Column("listed", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("created_by", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "table_share_subscriptions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("share_id", sa.String(36), sa.ForeignKey("table_shares.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("subscriber_org_id", sa.String(36), sa.ForeignKey("orgs.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("row_filter", sa.JSON, nullable=True),
        sa.Column("replica_table_id", sa.String(36), nullable=True),
        sa.Column("last_seq", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("needs_full_sync", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("last_synced_at", sa.DateTime, nullable=True),
        sa.Column("last_error", sa.Text, nullable=True),
        sa.Column("failing_since", sa.DateTime, nullable=True),
        sa.Column("row_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("lease_until", sa.DateTime, nullable=True),
        sa.Column("note", sa.Text, nullable=True),
        sa.Column("requested_by", sa.String(36), nullable=True),
        sa.Column("decided_by", sa.String(36), nullable=True),
        sa.Column("decision_note", sa.Text, nullable=True),
        sa.Column("decided_at", sa.DateTime, nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
    )
    # One live subscription per (share, subscriber org).
    op.create_index(
        "uq_share_subscriptions_open", "table_share_subscriptions", ["share_id", "subscriber_org_id"],
        unique=True, postgresql_where=sa.text("status IN ('pending', 'active')"),
    )
    op.add_column("tables", sa.Column(
        "share_subscription_id", sa.String(36),
        sa.ForeignKey("table_share_subscriptions.id", ondelete="SET NULL", name="fk_tables_share_subscription"),
        nullable=True,
    ))
    op.create_index("ix_tables_share_subscription_id", "tables", ["share_subscription_id"])


def downgrade() -> None:
    op.drop_index("ix_tables_share_subscription_id", table_name="tables")
    op.drop_constraint("fk_tables_share_subscription", "tables", type_="foreignkey")
    op.drop_column("tables", "share_subscription_id")
    op.drop_index("uq_share_subscriptions_open", table_name="table_share_subscriptions")
    op.drop_table("table_share_subscriptions")
    op.drop_table("table_shares")
