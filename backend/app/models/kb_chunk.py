import uuid

from pgvector.sqlalchemy import Vector
from sqlalchemy import ForeignKey, Integer, String, Text
from sqlalchemy import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin

# Embedding dimensionality. Pinned to OpenAI text-embedding-3-small (1536).
# The vector column, the migration, and the embedding service all reference
# this single constant so they can never drift apart.
EMBEDDING_DIM = 1536


class KbChunk(Base, TimestampMixin):
    """One embedded passage of a KB document. The `app_id` is denormalized so
    the retrieval query enforces tenant scope with a plain equality filter (no
    join), and is the column the search system tool hard-filters on."""

    __tablename__ = "kb_chunks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    document_id: Mapped[str] = mapped_column(String(36), ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False, index=True)
    knowledge_base_id: Mapped[str] = mapped_column(String(36), ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False, index=True)
    app_id: Mapped[str] = mapped_column(String(36), ForeignKey("apps.id", ondelete="CASCADE"), nullable=False, index=True)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    token_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM), nullable=True)
    metadata_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # The contextualized string actually embedded. NULL when content was
    # embedded as-is; populated for pre-chunked docs that supplied their own
    # embed_text and for auto chunks that got a `title — heading breadcrumb`
    # prefix.
    embed_text: Mapped[str | None] = mapped_column(Text, nullable=True)
