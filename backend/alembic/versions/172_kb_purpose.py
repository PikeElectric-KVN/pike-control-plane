"""knowledge_bases.purpose — designate special-purpose KBs (template bank)

Adds a nullable `purpose` column to knowledge_bases. The only value today is
'templates': the app's document-template bank consumed by the generate_document
workflow action. NULL = ordinary RAG knowledge base. A partial unique index
guarantees at most one templates bank per app (auto-create races resolve via
IntegrityError → re-select).

Revision ID: 172
Revises: 171
Create Date: 2026-07-28
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "172"
down_revision = "171"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent: guard every add on the live schema (matches 156/170) so a DB
    # stamped without the DDL, or a re-run, is a no-op instead of an error.
    bind = op.get_bind()
    insp = sa.inspect(bind)

    kb_cols = {c["name"] for c in insp.get_columns("knowledge_bases")}
    if "purpose" not in kb_cols:
        op.add_column(
            "knowledge_bases",
            sa.Column("purpose", sa.String(32), nullable=True),
        )
    kb_indexes = {i["name"] for i in insp.get_indexes("knowledge_bases")}
    if "uq_knowledge_bases_app_purpose" not in kb_indexes:
        op.create_index(
            "uq_knowledge_bases_app_purpose",
            "knowledge_bases",
            ["app_id"],
            unique=True,
            postgresql_where=sa.text("purpose = 'templates'"),
        )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    kb_indexes = {i["name"] for i in insp.get_indexes("knowledge_bases")}
    if "uq_knowledge_bases_app_purpose" in kb_indexes:
        op.drop_index("uq_knowledge_bases_app_purpose", table_name="knowledge_bases")
    kb_cols = {c["name"] for c in insp.get_columns("knowledge_bases")}
    if "purpose" in kb_cols:
        op.drop_column("knowledge_bases", "purpose")
