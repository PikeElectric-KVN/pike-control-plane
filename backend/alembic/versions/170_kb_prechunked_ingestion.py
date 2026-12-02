"""kb pre-chunked ingestion: source attachment link, chunking mode, embed_text

Adds the columns that let a workflow script ingest documents it has already
chunked (e.g. with docling) without the backend re-chunking them:

- kb_documents.source_attachment_id — optional link to the original uploaded
  file's attachment row (no byte copy; SET NULL if the attachment ever goes).
- kb_documents.chunking — 'auto' (backend char-chunks raw_text, today's
  behavior) | 'external' (chunks were supplied pre-made; reindex must
  re-embed in place instead of re-chunking).
- kb_chunks.embed_text — the contextualized string that was actually embedded
  (docling chunker heading context), so re-embedding never loses context.
  NULL for char-chunked rows.

Revision ID: 170
Revises: 169
Create Date: 2026-07-20
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "170"
down_revision = "169"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent: guard every add on the live schema (matches 156) so a DB
    # stamped without the DDL, or a re-run, is a no-op instead of an error.
    bind = op.get_bind()
    insp = sa.inspect(bind)

    doc_cols = {c["name"] for c in insp.get_columns("kb_documents")}
    if "source_attachment_id" not in doc_cols:
        op.add_column(
            "kb_documents",
            sa.Column(
                "source_attachment_id",
                sa.String(36),
                sa.ForeignKey("attachments.id", ondelete="SET NULL"),
                nullable=True,
            ),
        )
    doc_indexes = {i["name"] for i in insp.get_indexes("kb_documents")}
    if "ix_kb_documents_source_attachment_id" not in doc_indexes:
        op.create_index(
            "ix_kb_documents_source_attachment_id",
            "kb_documents",
            ["source_attachment_id"],
        )
    if "chunking" not in doc_cols:
        op.add_column(
            "kb_documents",
            sa.Column(
                "chunking",
                sa.String(16),
                nullable=False,
                server_default="auto",
            ),
        )

    chunk_cols = {c["name"] for c in insp.get_columns("kb_chunks")}
    if "embed_text" not in chunk_cols:
        op.add_column("kb_chunks", sa.Column("embed_text", sa.Text(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    chunk_cols = {c["name"] for c in insp.get_columns("kb_chunks")}
    if "embed_text" in chunk_cols:
        op.drop_column("kb_chunks", "embed_text")

    doc_indexes = {i["name"] for i in insp.get_indexes("kb_documents")}
    if "ix_kb_documents_source_attachment_id" in doc_indexes:
        op.drop_index("ix_kb_documents_source_attachment_id", table_name="kb_documents")
    doc_cols = {c["name"] for c in insp.get_columns("kb_documents")}
    if "chunking" in doc_cols:
        op.drop_column("kb_documents", "chunking")
    if "source_attachment_id" in doc_cols:
        op.drop_column("kb_documents", "source_attachment_id")
