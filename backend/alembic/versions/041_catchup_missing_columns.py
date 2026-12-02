"""catchup_missing_columns

Idempotent catch-up migration for databases whose schema was created via
Base.metadata.create_all (which misses columns added after initial table
creation) rather than running all Alembic migrations in order.

Revision ID: 041
Revises: 040
Create Date: 2026-04-17
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "041"
down_revision: Union[str, None] = "040"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Each entry: (table, column, DDL type string)
_ADD_IF_MISSING: list[tuple[str, str, str]] = [
    # 037 / 038 — super-admin flag
    ("users", "is_super_admin", "BOOLEAN NOT NULL DEFAULT false"),

    # 026 — workflow columns
    ("workflows", "description",      "TEXT"),
    ("workflows", "table_id",          "VARCHAR(36)"),
    ("workflows", "cron_expression",   "VARCHAR(100)"),

    # 028 — reports view_id
    ("reports", "view_id", "VARCHAR(36)"),

    # 029 — field system/pk flags
    ("fields", "is_system",      "BOOLEAN NOT NULL DEFAULT false"),
    ("fields", "is_primary_key", "BOOLEAN NOT NULL DEFAULT false"),

    # 030 — relationship columns
    ("table_relationships", "fk_column_name",      "VARCHAR(255)"),
    ("table_relationships", "junction_table_name", "VARCHAR(255)"),

    # 031 — dashboard description
    ("dashboards", "description", "TEXT"),

    # 017 — org members can create apps
    ("org_memberships", "can_create_apps", "BOOLEAN NOT NULL DEFAULT false"),

    # 019 / 020 — app icon
    ("apps", "icon",       "VARCHAR(100)"),
    ("apps", "icon_color", "VARCHAR(50)"),

    # 021 — table display name
    ("tables", "display_name", "VARCHAR(255)"),

    # 022 — field related_table_id
    ("fields", "related_table_id", "VARCHAR(36)"),

    # 023 — app config
    ("apps", "config", "JSON"),

    # 024 — published field flags on fields
    ("fields", "is_published", "BOOLEAN NOT NULL DEFAULT false"),

    # 025 — linked_form_id on fields
    ("fields", "linked_form_id", "VARCHAR(36)"),

    # designer canvas on apps
    ("apps", "designer_canvas", "JSON"),

    # form child sections / steps
    ("forms", "steps_config",   "JSON"),
    ("forms", "success_config", "JSON"),
    ("form_fields", "step_number",       "INTEGER NOT NULL DEFAULT 0"),
    ("form_fields", "validation_rules",  "JSON"),
    ("form_fields", "col_span",          "INTEGER NOT NULL DEFAULT 2"),
    ("form_fields", "field_type_override", "VARCHAR(50)"),
]


def upgrade() -> None:
    conn = op.get_bind()
    for table, column, col_type in _ADD_IF_MISSING:
        conn.execute(sa.text(
            f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {col_type}"
        ))

    # Seed super admins (idempotent UPDATE)
    for email in ("tleach@pike.com", "kuddaraju@pike.com"):
        conn.execute(sa.text(
            f"UPDATE users SET is_super_admin = true WHERE email = '{email}'"
        ))


def downgrade() -> None:
    pass  # intentionally irreversible catch-up
