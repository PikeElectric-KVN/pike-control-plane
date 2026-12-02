"""create rules + rule_bindings tables (rules engine foundation)

Phase A of the shared rules engine. A Rule is a SQL-based predicate
(0 rows = pass, >=1 rows = fail) authored once per app and bound to
forms, grid columns, or workflow steps via RuleBinding. The single
predicate fires identically wherever it's bound.

This migration creates the storage; the runners that consume the
bindings ship in later phases (B/C/D).

Revision ID: 113
Revises: 112
Create Date: 2026-05-27
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "113"
down_revision = "112"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "rules",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("app_id", sa.String(36), sa.ForeignKey("apps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("severity", sa.String(16), nullable=False, server_default="error"),
        sa.Column("predicate_sql", sa.Text(), nullable=False),
        sa.Column("error_message_template", sa.Text(), nullable=True),
        sa.Column("params_schema", sa.JSON(), nullable=True),
        sa.Column("table_id", sa.String(36), sa.ForeignKey("tables.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("app_id", "name", name="uq_rules_app_name"),
    )
    op.create_index("ix_rules_app_id", "rules", ["app_id"])
    op.create_index("ix_rules_table_id", "rules", ["table_id"])

    op.create_table(
        "rule_bindings",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("rule_id", sa.String(36), sa.ForeignKey("rules.id", ondelete="CASCADE"), nullable=False),
        sa.Column("scope", sa.String(32), nullable=False),
        sa.Column("scope_id", sa.String(36), nullable=False),
        sa.Column("params", sa.JSON(), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_rule_bindings_rule_id", "rule_bindings", ["rule_id"])
    op.create_index("ix_rule_bindings_scope_lookup", "rule_bindings", ["scope", "scope_id"])


def downgrade() -> None:
    op.drop_index("ix_rule_bindings_scope_lookup", table_name="rule_bindings")
    op.drop_index("ix_rule_bindings_rule_id", table_name="rule_bindings")
    op.drop_table("rule_bindings")
    op.drop_index("ix_rules_table_id", table_name="rules")
    op.drop_index("ix_rules_app_id", table_name="rules")
    op.drop_table("rules")
