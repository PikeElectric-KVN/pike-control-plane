"""create knowledge base (pgvector) + relax app_integrations type constraint

Adds the per-app Knowledge Base / RAG schema:
  • enables the `vector` extension,
  • knowledge_bases / kb_documents / kb_chunks (chunk embeddings as vector(1536))
    + agent_knowledge_bases allow-list,
  • an HNSW cosine index on kb_chunks.embedding for ANN search,
  • relaxes the app_integrations CHECK constraint to allow the 'openai'
    embeddings integration type.

Revision ID: 138
Revises: 137
Create Date: 2026-06-01
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision = "138"
down_revision = "137"
branch_labels = None
depends_on = None

EMBEDDING_DIM = 1536


def upgrade() -> None:
    # 1. pgvector extension (image is pgvector/pgvector:pg16; Supabase/Railway support it).
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # 2. Allow the 'openai' embeddings integration type.
    op.drop_constraint("ck_app_integrations_type", "app_integrations", type_="check")
    op.create_check_constraint(
        "ck_app_integrations_type",
        "app_integrations",
        "integration_type IN ('sendgrid', 'anthropic', 'openai')",
    )

    # 3. knowledge_bases
    op.create_table(
        "knowledge_bases",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("app_id", sa.String(36), sa.ForeignKey("apps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("org_id", sa.String(36), sa.ForeignKey("orgs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("embedding_provider", sa.String(32), nullable=False, server_default="openai"),
        sa.Column("embedding_model", sa.String(100), nullable=False, server_default="text-embedding-3-small"),
        sa.Column("embedding_dim", sa.Integer(), nullable=False, server_default="1536"),
        sa.Column("chunk_size", sa.Integer(), nullable=False, server_default="1000"),
        sa.Column("chunk_overlap", sa.Integer(), nullable=False, server_default="150"),
        sa.Column("created_by_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_knowledge_bases_app_id", "knowledge_bases", ["app_id"])
    op.create_index("ix_knowledge_bases_org_id", "knowledge_bases", ["org_id"])

    # 4. kb_documents
    op.create_table(
        "kb_documents",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("knowledge_base_id", sa.String(36), sa.ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("app_id", sa.String(36), sa.ForeignKey("apps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("source_type", sa.String(16), nullable=False),
        sa.Column("source_filename", sa.String(512), nullable=True),
        sa.Column("mime_type", sa.String(128), nullable=True),
        sa.Column("raw_text", sa.Text(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("char_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("chunk_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_by_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_kb_documents_knowledge_base_id", "kb_documents", ["knowledge_base_id"])
    op.create_index("ix_kb_documents_app_id", "kb_documents", ["app_id"])
    op.create_index("ix_kb_documents_status", "kb_documents", ["status"])

    # 5. kb_chunks (the vector rows)
    op.create_table(
        "kb_chunks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("document_id", sa.String(36), sa.ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("knowledge_base_id", sa.String(36), sa.ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("app_id", sa.String(36), sa.ForeignKey("apps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=True),
        sa.Column("embedding", Vector(EMBEDDING_DIM), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_kb_chunks_document_id", "kb_chunks", ["document_id"])
    op.create_index("ix_kb_chunks_knowledge_base_id", "kb_chunks", ["knowledge_base_id"])
    op.create_index("ix_kb_chunks_app_id", "kb_chunks", ["app_id"])
    # ANN index for cosine similarity (OpenAI embeddings are normalized).
    op.execute(
        "CREATE INDEX ix_kb_chunks_embedding_hnsw ON kb_chunks "
        "USING hnsw (embedding vector_cosine_ops)"
    )

    # 6. agent_knowledge_bases allow-list
    op.create_table(
        "agent_knowledge_bases",
        sa.Column("agent_id", sa.String(36), sa.ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("knowledge_base_id", sa.String(36), sa.ForeignKey("knowledge_bases.id", ondelete="CASCADE"), primary_key=True),
    )


def downgrade() -> None:
    op.drop_table("agent_knowledge_bases")
    op.drop_index("ix_kb_chunks_embedding_hnsw", table_name="kb_chunks")
    op.drop_table("kb_chunks")
    op.drop_table("kb_documents")
    op.drop_table("knowledge_bases")
    op.drop_constraint("ck_app_integrations_type", "app_integrations", type_="check")
    op.create_check_constraint(
        "ck_app_integrations_type",
        "app_integrations",
        "integration_type IN ('sendgrid', 'anthropic')",
    )
    # Leave the `vector` extension installed — other features may use it.
